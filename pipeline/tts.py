"""Free narration with word timings for captions.

Default engine: Kokoro (open-source, Apache-2.0 licensed model, commercial use allowed),
run locally on the GitHub machine, so there is no character limit and no account.
Optional engine: edge-tts (set TTS_ENGINE=edge).
"""
import asyncio
import json
import random
import re
import time
import urllib.request

from . import config
from .util import probe_duration, run

GAP = 0.28  # seconds of silence between segments


async def _speak(text, voice, path):
    import edge_tts
    comm = edge_tts.Communicate(text, voice, rate=config.TTS_RATE, boundary="WordBoundary")
    words = []
    with open(path, "wb") as f:
        async for chunk in comm.stream():
            if chunk["type"] == "audio":
                f.write(chunk["data"])
            elif chunk["type"] == "WordBoundary":
                words.append({
                    "start": chunk["offset"] / 1e7,
                    "end": (chunk["offset"] + chunk["duration"]) / 1e7,
                    "word": chunk["text"],
                })
    return words


KOKORO_URL = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/"
_kokoro = None


def _kokoro_model():
    global _kokoro
    if _kokoro is None:
        from kokoro_onnx import Kokoro
        d = config.ROOT / "models"
        d.mkdir(exist_ok=True)
        for name in ("kokoro-v1.0.onnx", "voices-v1.0.bin"):
            f = d / name
            if not f.exists() or f.stat().st_size < 1_000_000:
                print(f"[tts] downloading {name}")
                urllib.request.urlretrieve(KOKORO_URL + name, f)
        _kokoro = Kokoro(str(d / "kokoro-v1.0.onnx"), str(d / "voices-v1.0.bin"))
    return _kokoro


def _sentences(text):
    parts = re.split(r"(?<=[.!?])\s+", text.strip())
    return [p for p in parts if p.strip()]


def _kokoro_speak(text, voice, path):
    """Speak sentence by sentence so caption timing stays close to the voice."""
    import numpy as np
    import soundfile as sf
    k = _kokoro_model()
    pause = 0.12
    chunks, words, t, sr = [], [], 0.0, 24000
    for sent in _sentences(text):
        samples, sr = k.create(sent, voice=voice, speed=config.TTS_SPEED, lang=voice_lang(voice))
        samples = np.asarray(samples, dtype="float32")
        dur = len(samples) / sr
        words += [{**w, "start": w["start"] + t, "end": w["end"] + t}
                  for w in _estimate_words(sent, dur, lead=0.08)]
        chunks += [samples, np.zeros(int(pause * sr), dtype="float32")]
        t += dur + pause
    sf.write(str(path), np.concatenate(chunks[:-1]) if chunks else np.zeros(sr), sr)
    return words


def voice_lang(voice):
    return "en-gb" if voice.startswith("b") else "en-us"


def _estimate_words(text, dur, lead=0.0):
    """Fallback timings spread evenly by word length."""
    toks = text.split()
    total = sum(len(t) + 2 for t in toks) or 1
    t, out = lead, []
    dur = max(0.1, dur - lead * 2)
    for tok in toks:
        d = dur * (len(tok) + 2) / total
        out.append({"start": t, "end": t + d * 0.95, "word": tok})
        t += d
    return out


def _fake_audio(text, path):
    dur = max(1.5, len(text.split()) / 2.6)
    run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i",
         f"sine=frequency=220:duration={dur:.2f}", "-af", "volume=0.05",
         "-ar", "24000", str(path)])


def narrate(segments, workdir, voice=None):
    """Returns (audio_path, total_duration, [segment timing dicts], voice)."""
    engine = config.TTS_ENGINE
    voice = voice or random.choice(config.KOKORO_VOICES if engine == "kokoro" else config.VOICES)
    workdir.mkdir(parents=True, exist_ok=True)
    parts, timeline, t = [], [], 0.0
    for i, seg in enumerate(segments):
        mp3 = workdir / f"seg{i:03d}.{'wav' if engine == 'kokoro' else 'mp3'}"
        words = []
        if config.FAKE:
            _fake_audio(seg["text"], mp3)
        else:
            for attempt in range(4):
                try:
                    if engine == "kokoro":
                        words = _kokoro_speak(seg["text"], voice, mp3)
                    else:
                        words = asyncio.run(_speak(seg["text"], voice, mp3))
                    if mp3.stat().st_size > 1000:
                        break
                except Exception as e:  # noqa: BLE001
                    print(f"[tts] retry {attempt + 1}: {str(e)[:120]}")
                    time.sleep(3 * (attempt + 1))
            else:
                raise RuntimeError(f"{engine} voice failed repeatedly")
        dur = probe_duration(mp3)
        if not words:
            words = _estimate_words(seg["text"], dur)
        timeline.append({
            "start": t, "end": t + dur, "text": seg["text"], "visuals": seg.get("visuals", []),
            "specific": seg.get("specific", False),
            "words": [{**w, "start": w["start"] + t, "end": w["end"] + t} for w in words],
        })
        parts.append(mp3)
        t += dur + GAP

    # Join all parts with short pauses into one wav.
    listfile = workdir / "audio_list.txt"
    silence = workdir / "gap.wav"
    run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i",
         "anullsrc=r=24000:cl=mono", "-t", str(GAP), str(silence)])
    wavs = []
    for p in parts:
        w = p.with_name(p.stem + "_n.wav")
        run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(p), "-ar", "24000", "-ac", "1", str(w)])
        wavs += [w, silence]
    listfile.write_text("".join(f"file '{w.name}'\n" for w in wavs))
    out = workdir / "narration.wav"
    run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0",
         "-i", str(listfile), "-c", "copy", str(out)])
    (workdir / "timeline.json").write_text(json.dumps(timeline, indent=1))
    return out, probe_duration(out), timeline, voice
