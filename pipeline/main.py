"""Makes (and optionally uploads) today's videos.

    python -m pipeline.main                        # daily: 1 long + 3 clips + 2 new Shorts
    python -m pipeline.main --kind both            # a Short and a long video
    python -m pipeline.main --kind short --no-upload
    python -m pipeline.main --kind short --niche space --script-file my_script.json
"""
import argparse
import datetime as dt
import json
import random
import re
import sys
import traceback

from . import config, footage, llm, render, script_gen, thumbnail, tts, upload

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


def chapters(timeline):
    """YouTube chapters ('0:00 Intro' ...) from the segments the script marked."""
    marks = [(s["start"], s.get("chapter")) for s in timeline if s.get("chapter")]
    if len(marks) < 3:
        return ""
    marks[0] = (0.0, marks[0][1])
    lines = [f"{int(t // 60)}:{int(t % 60):02d} {name}" for t, name in marks]
    return "Chapters:\n" + "\n".join(lines) + "\n\n"


def build_description(script, kind, niche, credits, voice, music_name, timeline=None):
    tags = " ".join(h if h.startswith("#") else f"#{h}" for h in script.get("hashtags", [])[:3])
    if kind == "short" and "#shorts" not in tags.lower():
        tags = "#Shorts " + tags
    credit_line = ", ".join(sorted(c for c in credits if c))[:600]
    chap = chapters(timeline or []) if kind == "long" else ""
    question = ("\n\nWhich fact surprised you most? Tell us in the comments."
                if kind == "long" else "")
    return (
        f"{script['description']}{question}\n\n{chap}{tags}\n\n"
        f"---\nFootage and images: {credit_line or 'Pixabay / NASA / Wikimedia Commons'}. "
        "Used under the Pixabay and Pexels licenses, Creative Commons (CC BY / CC0) or "
        "public domain (NASA).\n"
        "Narration uses an AI voice. Script researched with AI assistance and fact-checked; "
        "if you spot an error, tell us in the comments and we'll correct it.\n"
        + ("Music: original generated ambient track.\n" if music_name == "generated ambient pad" else "")
    )


def render_and_publish(kind, niche, script, narration, audio_len, timeline, voice, work,
                       history, do_upload, extra_desc="", topic=None, label=None):
    """Footage + edit + (optional) upload for a narration that already exists."""
    label = label or kind
    total = audio_len + 0.8
    finder = footage.make_finder(kind, niche, config.WORK / "cache")
    visuals = render.build_visuals(timeline, total, kind, finder, work)
    headline = (script.get("headline") or script.get("title", "")) if kind == "short" else None
    subs = render.write_captions(timeline, kind, work / "subs.ass", headline=headline)
    srt = render.write_srt(timeline, work / "captions.srt")
    music, music_name = (render.make_music(total, work) if config.MUSIC else (None, ""))
    day = dt.date.today().isoformat()
    final = config.OUT / f"{day}-{label}-{slug(script['title'])}.mp4"
    render.finalize(visuals, narration, subs, music, total, final)
    print(f"[{label}] rendered {final.name} ({total:.0f}s)")

    thumb = None
    if kind == "long":
        thumb = thumbnail.make(visuals, min(20.0, total / 3), script["thumbnail_text"],
                               final.with_suffix(".jpg"))
    meta = {
        "title": script["title"][:100] if kind == "long" else script["title"][:90],
        "description": (extra_desc + build_description(script, kind, niche, finder.credits,
                                                       voice, music_name, timeline)),
        "tags": script.get("tags", []),
    }
    final.with_suffix(".json").write_text(json.dumps(meta, indent=1, ensure_ascii=False))
    # Keep every script in the repo so any video can be checked later.
    scripts = config.DATA / "scripts"
    scripts.mkdir(parents=True, exist_ok=True)
    (scripts / (final.stem + ".json")).write_text(json.dumps(
        {"meta": meta, "segments": [{"start": round(s["start"], 2), "text": s["text"],
                                     "visuals": s.get("visuals", [])} for s in timeline]},
        indent=1, ensure_ascii=False))

    video_id = None
    if do_upload:
        if not upload.ready():
            print("[upload] YouTube secrets missing; video saved but not uploaded.")
        else:
            video_id = upload.upload(final, meta, thumbnail=thumb, srt=srt if kind == "long" else None)
    history.append({"date": day, "kind": label, "niche": niche, "title": script["title"],
                    "topic": topic or "", "video_id": video_id, "file": final.name})
    save_history(history)
    return final, video_id


def make_video(kind, niche, history, do_upload, script_file=None):
    """Write, voice, edit and upload one new video. Returns a context dict."""
    day = dt.date.today().isoformat()
    work = config.WORK / f"{day}-{kind}-{niche}-{random.randint(1000, 9999)}"
    work.mkdir(parents=True)
    config.OUT.mkdir(parents=True, exist_ok=True)

    topic = None
    if script_file:
        script = json.loads(open(script_file).read())
    else:
        topic = script_gen.pick_topic(kind, niche, history)
        print(f"[{kind}] niche={niche} topic={topic.get('topic')}")
        script = script_gen.write_script(kind, niche, topic)
    script = script_gen.validate(script)
    (work / "script.json").write_text(json.dumps(script, indent=1, ensure_ascii=False))
    print(f"[{kind}] title: {script['title']}")

    narration, audio_len, timeline, voice = tts.narrate(script["segments"], work / "audio")
    print(f"[{kind}] narration {audio_len:.1f}s, voice {voice}")
    tries = 0
    while kind == "short" and audio_len < config.SHORT_MIN_SECONDS and tries < 2:
        tries += 1
        missing = config.SHORT_MIN_SECONDS - audio_len
        print(f"[{kind}] too short ({audio_len:.0f}s), adding about {missing + 5:.0f}s of script")
        script = script_gen.validate(script_gen.extend(script, niche, int((missing + 6) * 2.7)))
        (work / "script.json").write_text(json.dumps(script, indent=1, ensure_ascii=False))
        narration, audio_len, timeline, voice = tts.narrate(script["segments"], work / "audio",
                                                           voice=voice)
        print(f"[{kind}] narration now {audio_len:.1f}s")
    if kind == "short" and audio_len < config.SHORT_MIN_SECONDS:
        raise RuntimeError(f"Short still only {audio_len:.0f}s after lengthening; not publishing it")
    if kind == "short" and audio_len > 178:
        raise RuntimeError("Short is longer than 3 minutes; script too long")
    final, vid = render_and_publish(kind, niche, script, narration, audio_len, timeline, voice,
                                    work, history, do_upload,
                                    topic=(topic or {}).get("topic"))
    return {"script": script, "narration": narration, "timeline": timeline, "voice": voice,
            "niche": niche, "video_id": vid, "work": work}


# ---------------------------------------------------------------- clips from the long video
def pick_clip_windows(timeline, count, lo=None, hi=59.0):
    """Choose non-overlapping runs of whole sentences-groups lasting lo..hi seconds,
    spread across the video (skipping the very end, which is usually the outro)."""
    lo = lo or config.SHORT_MIN_SECONDS
    n = len(timeline)
    windows = []
    for i in range(n):
        for j in range(i, n):
            dur = timeline[j]["end"] - timeline[i]["start"]
            if dur > hi:
                break
            if dur >= lo:
                windows.append((i, j, dur))
    usable = [w for w in windows if w[1] < n - 1] or windows
    chosen = []
    for k in range(count):
        target = (k + 0.5) / count * n   # aim for beginning, middle, later parts
        for w in sorted(usable, key=lambda w: abs((w[0] + w[1]) / 2 - target)):
            if all(w[1] < c[0] or w[0] > c[1] for c in chosen):
                chosen.append(w)
                break
    return sorted(chosen)


def clip_metadata(long_script, texts):
    prompt = f"""These are {len(texts)} excerpts from a longer YouTube video titled
"{long_script['title']}". Each excerpt will be posted as its own YouTube Short.
For each one write:
- "title": a catchy but 100% honest Short title, max 50 characters. Put the key subject
  (animal, planet, place) in the first 3 words and create curiosity, e.g. "This Moon Has
  Geysers Taller Than Everest". No ALL CAPS words, no fake claims, at most one ? or !.
- "headline": 3-6 punchy words shown on screen during the first 3 seconds so a scrolling
  viewer instantly knows why to stay (e.g. "A MOON THAT SNOWS UPWARD"). Must be true.
- "description": 1-2 sentences, and 3 relevant hashtags.
Return JSON: {{"clips": [{{"title": "...", "headline": "...", "description": "...", "hashtags": ["#a","#b","#c"]}}]}}

{json.dumps(texts, ensure_ascii=False, indent=1)}"""
    try:
        clips = llm.ask(prompt).get("clips", [])
    except Exception as e:  # noqa: BLE001
        print(f"[clips] title writing failed, using simple titles: {e}")
        clips = []
    out = []
    for k, t in enumerate(texts):
        c = clips[k] if k < len(clips) and isinstance(clips[k], dict) else {}
        out.append({
            "title": str(c.get("title") or f"{long_script['title'][:60]} (part {k + 1})"),
            "headline": str(c.get("headline") or "")[:45],
            "description": str(c.get("description") or long_script.get("description", "")),
            "hashtags": c.get("hashtags") or long_script.get("hashtags", []),
            "tags": long_script.get("tags", []),
            "thumbnail_text": "",
        })
    return out


def make_clips(ctx, count, history, do_upload):
    timeline = ctx["timeline"]
    windows = pick_clip_windows(timeline, count)
    if not windows:
        print("[clips] no suitable moments found")
        return 0
    texts = [" ".join(timeline[k]["text"] for k in range(i, j + 1)) for i, j, _ in windows]
    metas = clip_metadata(ctx["script"], texts)
    link = (f"Watch the full video: https://youtu.be/{ctx['video_id']}\n\n"
            if ctx.get("video_id") else "")
    made = 0
    for n, ((i, j, dur), meta) in enumerate(zip(windows, metas), 1):
        label = f"clip{n}"
        try:
            work = ctx["work"] / label
            work.mkdir(parents=True, exist_ok=True)
            start, end = timeline[i]["start"], timeline[j]["end"]
            audio = work / "narration.wav"
            run_ffmpeg_cut(ctx["narration"], start, end - start, audio)
            sub = []
            for seg in timeline[i:j + 1]:
                sub.append({**seg, "start": seg["start"] - start, "end": seg["end"] - start,
                            "words": [{**w, "start": w["start"] - start, "end": w["end"] - start}
                                      for w in seg["words"]]})
            print(f"[{label}] {dur:.0f}s from the long video: {meta['title']}")
            render_and_publish("short", ctx["niche"], meta, audio, end - start, sub, ctx["voice"],
                               work, history, do_upload, extra_desc=link, label=label)
            made += 1
        except Exception:  # noqa: BLE001
            print(f"[{label}] FAILED")
            traceback.print_exc()
    return made


def run_ffmpeg_cut(src, start, dur, out):
    from .util import run
    run(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{start:.3f}", "-t", f"{dur:.3f}",
         "-i", str(src), "-ac", "1", "-ar", "24000", str(out)])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--kind", choices=["daily", "short", "long", "both"], default="daily",
                    help="daily = 1 long + its best moments as Shorts + new Shorts")
    ap.add_argument("--niche", default="auto")
    ap.add_argument("--no-upload", action="store_true")
    ap.add_argument("--script-file")
    args = ap.parse_args()
    do_upload = not args.no_upload

    history = load_history()
    if args.kind == "daily":
        plan = ["long"] + ["short"] * config.NEW_SHORTS
    elif args.kind == "both":
        plan = ["long", "short"]
    else:
        plan = [args.kind]

    failures, taken = 0, []
    for kind in plan:
        niche = args.niche if args.niche != "auto" else choose_niche(kind, history, taken)
        taken.append(niche)
        try:
            ctx = make_video(kind, niche, history, do_upload, args.script_file)
            if kind == "long" and args.kind == "daily" and config.CLIPS_PER_LONG > 0:
                make_clips(ctx, config.CLIPS_PER_LONG, history, do_upload)
        except Exception:  # noqa: BLE001
            failures += 1
            print(f"[{kind}] FAILED")
            traceback.print_exc()
    print(f"[done] YouTube API units used: {upload.used_units} of {config.DAILY_QUOTA}")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
