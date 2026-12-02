"""Makes (and optionally uploads) today's videos.

    python -m pipeline.main --kind both            # a Short and a long video
    python -m pipeline.main --kind short --no-upload
    python -m pipeline.main --kind short --niche space --script-file my_script.json
"""
import argparse
import datetime as dt
import json
import random
import re
import shutil
import sys
import traceback

from . import config, footage, render, script_gen, thumbnail, tts, upload

HISTORY = config.DATA / "history.json"


def load_history():
    try:
        return json.loads(HISTORY.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return []


def save_history(h):
    HISTORY.parent.mkdir(parents=True, exist_ok=True)
    HISTORY.write_text(json.dumps(h, indent=1, ensure_ascii=False))


def choose_niche(kind, history, taken=()):
    """Rotate niches so the channel stays varied: pick the least recently used."""
    last_used = {n: "" for n in config.NICHES}
    for h in history:
        if h.get("kind") == kind and h.get("niche") in last_used:
            last_used[h["niche"]] = h.get("date", "")
    options = [n for n in config.NICHES if n not in taken] or config.NICHES
    options.sort(key=lambda n: (last_used.get(n, ""), random.random()))
    return options[0]


def slug(s):
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")[:50] or "video"


def build_description(script, kind, niche, credits, voice, music_name):
    tags = " ".join(h if h.startswith("#") else f"#{h}" for h in script.get("hashtags", [])[:5])
    if kind == "short" and "#shorts" not in tags.lower():
        tags = "#Shorts " + tags
    credit_line = ", ".join(sorted(c for c in credits if c))[:600]
    return (
        f"{script['description']}\n\n{tags}\n\n"
        f"---\nFootage and images: {credit_line or 'Pixabay / NASA / Wikimedia Commons'}. "
        "Used under the Pixabay and Pexels licenses, Creative Commons (CC BY / CC0) or "
        "public domain (NASA).\n"
        "Narration uses an AI voice. Script researched with AI assistance and fact-checked; "
        "if you spot an error, tell us in the comments and we'll correct it.\n"
        + ("Music: original generated ambient track.\n" if music_name == "generated ambient pad" else "")
    )


def make_video(kind, niche, history, do_upload, script_file=None):
    day = dt.date.today().isoformat()
    work = config.WORK / f"{day}-{kind}"
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    config.OUT.mkdir(parents=True, exist_ok=True)

    # 1. topic + script
    if script_file:
        script = json.loads(open(script_file).read())
    else:
        topic = script_gen.pick_topic(kind, niche, history)
        print(f"[{kind}] niche={niche} topic={topic.get('topic')}")
        script = script_gen.write_script(kind, niche, topic)
    script = script_gen.validate(script)
    (work / "script.json").write_text(json.dumps(script, indent=1, ensure_ascii=False))
    print(f"[{kind}] title: {script['title']}")

    # 2. voice
    narration, audio_len, timeline, voice = tts.narrate(script["segments"], work / "audio")
    total = audio_len + 0.8
    print(f"[{kind}] narration {audio_len:.1f}s, voice {voice}")
    if kind == "short" and total > 179:
        raise RuntimeError("Short is longer than 3 minutes; script too long")

    # 3. footage + edit
    finder = footage.make_finder(kind, niche, config.WORK / "cache")
    visuals = render.build_visuals(timeline, total, kind, finder, work)
    subs = render.write_captions(timeline, kind, work / "subs.ass")
    srt = render.write_srt(timeline, work / "captions.srt")
    music, music_name = (render.make_music(total, work) if config.MUSIC else (None, ""))
    final = config.OUT / f"{day}-{kind}-{slug(script['title'])}.mp4"
    render.finalize(visuals, narration, subs, music, total, final)
    print(f"[{kind}] rendered {final}")

    thumb = None
    if kind == "long":
        thumb = thumbnail.make(visuals, min(20.0, total / 3), script["thumbnail_text"],
                               final.with_suffix(".jpg"))

    meta = {
        "title": script["title"] if kind == "long" else script["title"][:90],
        "description": build_description(script, kind, niche, finder.credits, voice, music_name),
        "tags": script.get("tags", []),
    }
    final.with_suffix(".json").write_text(json.dumps(meta, indent=1, ensure_ascii=False))

    video_id = None
    if do_upload:
        if not upload.ready():
            print("[upload] YouTube secrets missing; video saved but not uploaded.")
        else:
            video_id = upload.upload(final, meta, thumbnail=thumb, srt=srt if kind == "long" else None)

    history.append({"date": day, "kind": kind, "niche": niche, "title": script["title"],
                    "video_id": video_id, "file": final.name})
    save_history(history)
    return final


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--kind", choices=["short", "long", "both"], default="both")
    ap.add_argument("--niche", default="auto")
    ap.add_argument("--no-upload", action="store_true")
    ap.add_argument("--script-file")
    args = ap.parse_args()

    history = load_history()
    kinds = ["short", "long"] if args.kind == "both" else [args.kind]
    failures, taken = 0, []
    for kind in kinds:
        niche = args.niche if args.niche != "auto" else choose_niche(kind, history, taken)
        taken.append(niche)
        try:
            make_video(kind, niche, history, not args.no_upload, args.script_file)
        except Exception:  # noqa: BLE001
            failures += 1
            print(f"[{kind}] FAILED")
            traceback.print_exc()
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
