"""Free LLM access: Google Gemini (free tier) first, Groq (free tier) as backup."""
import json
import re
import time

import requests

from . import config


class LLMError(RuntimeError):
    pass


_gemini_model = None


def _pick_gemini_model():
    """Ask Google which models this key can use and pick the newest 'flash' one,
    so the pipeline keeps working when Google retires old model names."""
    r = requests.get("https://generativelanguage.googleapis.com/v1beta/models",
                     params={"key": config.GEMINI_API_KEY, "pageSize": 1000}, timeout=60)
    r.raise_for_status()
    names = [m["name"].split("/", 1)[1] for m in r.json().get("models", [])
             if "generateContent" in m.get("supportedGenerationMethods", [])]

    def version(n):
        m = re.match(r"gemini-(\d+(?:\.\d+)?)-", n)
        return float(m.group(1)) if m else 0.0

    bad = ("image", "tts", "audio", "live", "embedding", "preview", "exp", "thinking")
    stable = [n for n in names if n.startswith("gemini-") and not any(b in n for b in bad)]
    for pattern in (r"^gemini-[\d.]+-flash$", r"^gemini-[\d.]+-flash-lite$", r"flash", r"."):
        found = sorted((n for n in stable if re.search(pattern, n)), key=version, reverse=True)
        if found:
            return found[0]
    raise LLMError(f"No usable Gemini model found among: {names[:20]}")


def _gemini(prompt, want_json):
    global _gemini_model
    if _gemini_model is None:
        _gemini_model = config.GEMINI_MODEL
    try:
        return _gemini_call(prompt, want_json, _gemini_model)
    except LLMError as e:
        if "404" not in str(e)[:12]:
            raise
        new = _pick_gemini_model()
        print(f"[llm] model {_gemini_model} unavailable, switching to {new}")
        _gemini_model = new
        return _gemini_call(prompt, want_json, _gemini_model)


def _gemini_call(prompt, want_json, model):
    url = (f"https://generativelanguage.googleapis.com/v1beta/models/"
           f"{model}:generateContent")
    body = {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.9, "maxOutputTokens": 32768},
    }
    if want_json:
        body["generationConfig"]["responseMimeType"] = "application/json"
    r = requests.post(url, params={"key": config.GEMINI_API_KEY}, json=body, timeout=180)
    if r.status_code != 200:
        raise LLMError(f"Gemini {r.status_code}: {r.text[:300]}")
    data = r.json()
    try:
        return "".join(p.get("text", "") for p in data["candidates"][0]["content"]["parts"])
    except (KeyError, IndexError):
        raise LLMError(f"Gemini returned no text: {str(data)[:300]}")


def _groq(prompt, want_json):
    body = {
        "model": config.GROQ_MODEL,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.9,
        "max_tokens": 8000,
    }
    if want_json:
        body["response_format"] = {"type": "json_object"}
    r = requests.post("https://api.groq.com/openai/v1/chat/completions",
                      headers={"Authorization": f"Bearer {config.GROQ_API_KEY}"},
                      json=body, timeout=180)
    if r.status_code != 200:
        raise LLMError(f"Groq {r.status_code}: {r.text[:300]}")
    return r.json()["choices"][0]["message"]["content"]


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
                return _parse_json(out) if want_json else out
            except Exception as e:  # noqa: BLE001
                last = e
                print(f"[llm] {name} failed (attempt {attempt + 1}): {e}")
        time.sleep(10 * (attempt + 1))
    raise LLMError(f"All LLM providers failed: {last}")
