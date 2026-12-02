"""Free neural narration with edge-tts, plus word timings for captions."""
import asyncio
import json
import random
import time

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


def _estimate_words(text, dur):
    """Fallback timings spread evenly by word length."""
    toks = text.split()
    total = sum(len(t) + 2 for t in toks) or 1
    t, out = 0.0, []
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


def narrate(segments, workdir):
    """Returns (audio_path, total_duration, [segment timing dicts], voice)."""
    voice = random.choice(config.VOICES)
    workdir.mkdir(parents=True, exist_ok=True)
    parts, timeline, t = [], [], 0.0
    for i, seg in enumerate(segments):
        mp3 = workdir / f"seg{i:03d}.mp3"
        words = []
        if config.FAKE:
            _fake_audio(seg["text"], mp3)
        else:
            for attempt in range(4):
                try:
                    words = asyncio.run(_speak(seg["text"], voice, mp3))
                    if mp3.stat().st_size > 1000:
                        break
                except Exception as e:  # noqa: BLE001
                    print(f"[tts] retry {attempt + 1}: {str(e)[:120]}")
                    time.sleep(3 * (attempt + 1))
            else:
                raise RuntimeError("edge-tts failed repeatedly")
        dur = probe_duration(mp3)
        if not words:
            words = _estimate_words(seg["text"], dur)
        timeline.append({
            "start": t, "end": t + dur, "text": seg["text"], "visual": seg.get("visual", ""),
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
        w = p.with_suffix(".wav")
        run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(p), "-ar", "24000", "-ac", "1", str(w)])
        wavs += [w, silence]
    listfile.write_text("".join(f"file '{w.name}'\n" for w in wavs))
    out = workdir / "narration.wav"
    run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0",
         "-i", str(listfile), "-c", "copy", str(out)])
    (workdir / "timeline.json").write_text(json.dumps(timeline, indent=1))
    return out, probe_duration(out), timeline, voice
