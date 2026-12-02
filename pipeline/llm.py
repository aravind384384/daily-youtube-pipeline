"""Free LLM access: Google Gemini (free tier) first, Groq (free tier) as backup."""
import json
import re
import time

import requests

from . import config


class LLMError(RuntimeError):
    pass


_gemini_models = None


def _gemini_model_list():
    """Ask Google which models this key can use, newest 'flash' first, so the
    pipeline keeps working when Google retires a model or one is overloaded."""
    r = requests.get("https://generativelanguage.googleapis.com/v1beta/models",
                     params={"key": config.GEMINI_API_KEY, "pageSize": 1000}, timeout=60)
    r.raise_for_status()
    names = [m["name"].split("/", 1)[1] for m in r.json().get("models", [])
             if "generateContent" in m.get("supportedGenerationMethods", [])]

    def version(n):
        m = re.match(r"gemini-(\d+(?:\.\d+)?)-", n)
        return float(m.group(1)) if m else 0.0

    bad = ("image", "tts", "audio", "live", "embedding", "preview", "exp", "thinking", "nano")
    stable = [n for n in names if n.startswith("gemini-") and not any(b in n for b in bad)]
    def newest(pattern):
        return sorted((n for n in stable if re.search(pattern, n)), key=version, reverse=True)

    flash, lite = newest(r"^gemini-[\d.]+-flash$"), newest(r"^gemini-[\d.]+-flash-lite$")
    # Alternate full and "lite" models: when the big ones are overloaded, lite often isn't.
    ordered = []
    for pair in zip(flash + [None] * 3, lite + [None] * 3):
        ordered += [n for n in pair if n and n not in ordered]
    return ordered[:4]


def _gemini(prompt, want_json):
    """Try the configured model, then other available models if it is retired (404),
    overloaded (503) or over the free quota (429)."""
    global _gemini_models
    if _gemini_models is None:
        _gemini_models = [config.GEMINI_MODEL]
        try:
            _gemini_models += [m for m in _gemini_model_list() if m != config.GEMINI_MODEL]
        except Exception as e:  # noqa: BLE001
            print(f"[llm] could not list Gemini models: {e}")
    last = None
    for model in list(_gemini_models):
        try:
            return _gemini_call(prompt, want_json, model)
        except LLMError as e:
            last = e
            code = str(e)[7:10]
            if code == "404" and model in _gemini_models:
                _gemini_models.remove(model)  # retired: never try it again this run
            if code in ("404", "429", "500", "503"):
                print(f"[llm] {model} gave {code}, trying next model")
                continue
            raise
    raise last or LLMError("no Gemini model available")


def _gemini_call(prompt, want_json, model):
    url = (f"https://generativelanguage.googleapis.com/v1beta/models/"
           f"{model}:generateContent")
    body = {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.9, "maxOutputTokens": 32768},
    }
    if want_json:
        body["generationConfig"]["responseMimeType"] = "application/json"
    r = requests.post(url, params={"key": config.GEMINI_API_KEY}, json=body, timeout=100)
    if r.status_code != 200:
        raise LLMError(f"Gemini {r.status_code}: {r.text[:300]}")
    data = r.json()
    try:
        return "".join(p.get("text", "") for p in data["candidates"][0]["content"]["parts"])
    except (KeyError, IndexError):
        raise LLMError(f"Gemini returned no text: {str(data)[:300]}")


_groq_models = None


def _groq_model_list():
    """Configured model first, then other large chat models Groq currently offers."""
    r = requests.get("https://api.groq.com/openai/v1/models",
                     headers={"Authorization": f"Bearer {config.GROQ_API_KEY}"}, timeout=60)
    r.raise_for_status()
    ids = [m["id"] for m in r.json().get("data", []) if m.get("active", True)]
    bad = ("whisper", "tts", "guard", "embed", "vision", "audio", "playai", "orpheus")
    ids = [i for i in ids if not any(b in i.lower() for b in bad)]

    def size(i):
        m = re.search(r"(\d+)b", i.lower())
        return int(m.group(1)) if m else 0

    return sorted(ids, key=size, reverse=True)[:5]


def _groq_call(prompt, want_json, model):
    body = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.9,
        "max_tokens": 8000,
    }
    if want_json:
        body["response_format"] = {"type": "json_object"}
    r = requests.post("https://api.groq.com/openai/v1/chat/completions",
                      headers={"Authorization": f"Bearer {config.GROQ_API_KEY}"},
                      json=body, timeout=100)
    if r.status_code != 200:
        raise LLMError(f"Groq {r.status_code}: {r.text[:300]}")
    return r.json()["choices"][0]["message"]["content"]


def _groq(prompt, want_json):
    """Backup writer. Tries other Groq models if one is retired, busy or over quota."""
    global _groq_models
    if _groq_models is None:
        _groq_models = [config.GROQ_MODEL]
        try:
            _groq_models += [m for m in _groq_model_list() if m != config.GROQ_MODEL]
        except Exception as e:  # noqa: BLE001
            print(f"[llm] could not list Groq models: {e}")
    last = None
    for model in list(_groq_models):
        try:
            return _groq_call(prompt, want_json, model)
        except LLMError as e:
            last = e
            text = str(e)
            if "decommission" in text or "model_not_found" in text or text[5:8] == "404":
                if model in _groq_models:
                    _groq_models.remove(model)
            if text[5:8] in ("400", "404", "413", "429", "500", "503"):
                print(f"[llm] groq {model} gave {text[5:8]}, trying next model")
                continue
            raise
    raise last or LLMError("no Groq model available")


def _parse_json(text):
    text = text.strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", text, re.S)
        if m:
            return json.loads(m.group(0))
        raise


def ask(prompt, want_json=True, retries=3):
    providers = []
    if config.GEMINI_API_KEY:
        providers.append(("gemini", _gemini))
    if config.GROQ_API_KEY:
        providers.append(("groq", _groq))
    if not providers:
        raise LLMError("No LLM key set. Add GEMINI_API_KEY (or GROQ_API_KEY) as a repo secret.")
    last = None
    for attempt in range(retries):
        for name, fn in providers:
            try:
                out = fn(prompt, want_json)
                if not want_json:
                    return out
                data = _parse_json(out)
                # some models wrap the answer in a list: [{...}]
                if isinstance(data, list) and data and isinstance(data[0], dict):
                    data = data[0]
                if want_json and not isinstance(data, dict):
                    raise LLMError(f"expected a JSON object, got {type(data).__name__}")
                return data
            except Exception as e:  # noqa: BLE001
                last = e
                print(f"[llm] {name} failed (attempt {attempt + 1}): {e}")
        time.sleep(30 * (attempt + 1))
    raise LLMError(f"All LLM providers failed: {last}")
