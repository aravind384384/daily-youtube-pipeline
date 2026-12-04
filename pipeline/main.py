"""Makes (and optionally uploads) today's videos.

    python -m pipeline.main                        # daily batch: 1 long + 2 clip Shorts + 3 new Shorts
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
    q = script.get("pinned_question") or ("Which part surprised you most?" if kind == "long" else "")
    question = f"\n\n{q} Tell us in the comments." if q else ""
    srcs = [x for x in script.get("sources", []) if isinstance(x, dict) and x.get("url")]
    sources = ("Sources:\n" + "\n".join(f"- {x.get('source') or x.get('claim', '')}: {x['url']}"
                                         for x in srcs[:6]) + "\n\n") if srcs else ""
    return (
        f"{script['description']}{question}\n\n{chap}{sources}{tags}\n\n"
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
        "pinned_comment": script.get("pinned_question", ""),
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
                    "topic": topic or "", "video_id": video_id, "file": final.name,
                    "hook": script.get("hook_type", ""), "links_to": script.get("links_to", "")})
    save_history(history)
    return final, video_id


def make_video(kind, niche, history, do_upload, script_file=None, topic=None,
               hook_type=None, extra_desc=""):
    """Write, voice, edit and upload one new video. Returns a context dict."""
    day = dt.date.today().isoformat()
    work = config.WORK / f"{day}-{kind}-{niche}-{random.randint(1000, 9999)}"
    work.mkdir(parents=True)
    config.OUT.mkdir(parents=True, exist_ok=True)

    if script_file:
        script = json.loads(open(script_file).read())
    else:
        topic = topic or script_gen.pick_topic(kind, niche, history)
        print(f"[{kind}] niche={niche} topic={topic.get('topic')} hook={hook_type or '-'}")
        print(f"[{kind}] original angle: {topic.get('original_angle', '')}")
        script = script_gen.write_script(kind, niche, topic, hook_type=hook_type)
    script = script_gen.validate(script)
    (work / "script.json").write_text(json.dumps(script, indent=1, ensure_ascii=False))
    print(f"[{kind}] title: {script['title']}")

    narration, audio_len, timeline, voice = tts.narrate(script["segments"], work / "audio")
    print(f"[{kind}] narration {audio_len:.1f}s, voice {voice}")
    tries = 0
    min_len = config.SHORT_MIN_SECONDS if kind == "short" else config.LONG_MIN_SECONDS
    while audio_len < min_len and tries < 2:
        tries += 1
        missing = min_len - audio_len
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
                                    work, history, do_upload, extra_desc=extra_desc,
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


def clip_candidates(timeline, count):
    """The passages the script marked as stand-alone moments ('clip' numbers),
    falling back to evenly spread windows of whole segments."""
    groups = {}
    for k, seg in enumerate(timeline):
        if seg.get("clip"):
            groups.setdefault(seg["clip"], []).append(k)
    found = []
    for ks in groups.values():
        i, j = min(ks), max(ks)
        # Too short once re-voiced? Take in the next segment(s) too.
        while timeline[j]["end"] - timeline[i]["start"] < 34 and j + 1 < len(timeline):
            j += 1
        dur = timeline[j]["end"] - timeline[i]["start"]
        if 25 <= dur <= 60 and all(j < f[0] or i > f[1] for f in found):
            found.append((i, j, dur))
    if len(found) < count:
        extra = pick_clip_windows(timeline, count, lo=32, hi=50)
        found += [w for w in extra if all(w[1] < f[0] or w[0] > f[1] for f in found)]
    if len(found) <= count:
        return sorted(found)[:count]
    step = len(found) / count    # spread across the video
    return sorted(sorted(found)[int(k * step)] for k in range(count))


def rewrite_clip(long_script, texts):
    """Turn a passage of the long video into a stand-alone Short script."""
    prompt = f"""This passage comes from a longer YouTube video titled "{long_script['title']}".
It will become its own YouTube Short (40-58 seconds, 110-145 words in total).
Re-edit it so it stands alone:
- "hook": a NEW 1-2 line opening (max 20 words) so it makes sense with no context.
- "texts": the passage's {len(texts)} parts, in order, with any line that depends on
  earlier parts of the long video trimmed or rewritten. Keep facts exactly as they are.
- "end_line": one curiosity line pointing to the full video on this channel, e.g.
  "The full story of how it got there is in our full video." Never ask to subscribe.
- "title": honest, max 50 characters, key subject in the first 3 words, no ALL CAPS.
- "headline": 3-6 true, punchy words shown on screen in the first 2 seconds.
- "description": 1-2 sentences, and 3 relevant "hashtags".
Never use: {", ".join(script_gen.BANNED_PHRASES)}.
Return JSON: {{"hook": "...", "texts": ["..."], "end_line": "...", "title": "...", "headline": "...", "description": "...", "hashtags": ["#a"]}}

{json.dumps(texts, ensure_ascii=False, indent=1)}"""
    r = llm.ask(prompt)
    if not isinstance(r.get("texts"), list) or len(r["texts"]) != len(texts):
        r["texts"] = texts
    return r


def make_clips(ctx, count, history, do_upload):
    """2 Shorts re-edited from the long video: new hook, stand-alone lines, closing
    line pointing to the full video. Re-voiced with the same voice."""
    timeline = ctx["timeline"]
    windows = clip_candidates(timeline, count)
    if not windows:
        print("[clips] no suitable moments found")
        return 0
    link = full_video_link(ctx)
    made = 0
    for n, (i, j, dur) in enumerate(windows, 1):
        label = f"clip{n}"
        try:
            src = timeline[i:j + 1]
            r = rewrite_clip(ctx["script"], [x["text"] for x in src])
            segs = [{"text": r.get("hook") or "", "visuals": src[0]["visuals"],
                     "specific": src[0].get("specific", False)}]
            segs += [{"text": t, "visuals": x["visuals"], "specific": x.get("specific", False),
                      "pause_after": x.get("pause_after", 0)} for t, x in zip(r["texts"], src)]
            segs.append({"text": r.get("end_line") or "The full story is in our full video.",
                         "visuals": src[-1]["visuals"], "specific": src[-1].get("specific", False)})
            script = script_gen.remove_banned(script_gen.validate({
                "title": r.get("title") or ctx["script"]["title"][:50],
                "headline": r.get("headline") or "",
                "description": r.get("description") or ctx["script"].get("description", ""),
                "hashtags": r.get("hashtags") or ctx["script"].get("hashtags", []),
                "tags": ctx["script"].get("tags", []),
                "sources": ctx["script"].get("sources", []),
                "pinned_question": ctx["script"].get("pinned_question", ""),
                "segments": segs}))
            script["hook_type"], script["links_to"] = "clip: new hook", "long video"
            work = ctx["work"] / label
            narration, audio_len, sub, voice = tts.narrate(script["segments"], work / "audio",
                                                          voice=ctx["voice"])
            if audio_len < config.SHORT_MIN_SECONDS - 5 or audio_len > 90:
                raise RuntimeError(f"re-edited clip is {audio_len:.0f}s, outside 40-90s")
            print(f"[{label}] {audio_len:.0f}s re-edited from the long video: {script['title']}")
            render_and_publish("short", ctx["niche"], script, narration, audio_len, sub, voice,
                               work, history, do_upload, extra_desc=link, label=label)
            made += 1
        except Exception:  # noqa: BLE001
            print(f"[{label}] FAILED")
            traceback.print_exc()
    return made


FULL_LINK_PLACEHOLDER = "{FULL_VIDEO_LINK}"


def full_video_link(ctx):
    if not ctx:
        return ""
    if ctx.get("video_id"):
        return f"Watch the full video: https://youtu.be/{ctx['video_id']}\n\n"
    # Not uploaded yet (review mode): filled in by the "Retry uploads" workflow.
    return f"Watch the full video: {FULL_LINK_PLACEHOLDER}\n\n"


def write_batch_summary(day, history):
    """data/batches/<day>.md: one table to check that no two videos feel alike,
    plus the questions to pin and sources to check (open it on GitHub)."""
    rows = [h for h in history if h.get("date") == day]
    if not rows:
        return
    lines = [f"# Batch {day}", "", "| Video | Type | Hook style | Title | Links to | YouTube |",
             "|---|---|---|---|---|---|"]
    for h in rows:
        vid = f"https://youtu.be/{h['video_id']}" if h.get("video_id") else "not uploaded"
        kind = "Long-form" if h["kind"] == "long" else ("Clip Short" if h["kind"].startswith("clip")
                                                         else "Original Short")
        lines.append(f"| {h['kind']} | {kind} | {h.get('hook', '')} | {h['title']} | "
                     f"{h.get('links_to', '')} | {vid} |")
    for f in sorted(config.OUT.glob(f"{day}-*.json")):
        try:
            meta = json.loads(f.read_text())
        except (OSError, json.JSONDecodeError):
            continue
        lines += ["", f"## {meta['title']}", "", f"Question to pin: {meta.get('pinned_comment', '')}",
                  "", meta.get("description", "").split("---")[0].strip()]
    out = config.DATA / "batches" / f"{day}.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines[:4 + len(rows)]))


def run_ffmpeg_cut(src, start, dur, out):
    from .util import run
    run(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{start:.3f}", "-t", f"{dur:.3f}",
         "-i", str(src), "-ac", "1", "-ar", "24000", str(out)])


def daily_batch(niche_arg, history, do_upload):
    """1 long video, 2 Shorts re-edited from it, 3 new related Shorts that each use a
    different hook type and point to the long video. Returns the number of failures."""
    failures = 0
    niche = niche_arg if niche_arg != "auto" else choose_niche("long", history)
    ctx = None
    try:
        ctx = make_video("long", niche, history, do_upload)
    except Exception:  # noqa: BLE001
        failures += 1
        print("[long] FAILED")
        traceback.print_exc()
    if ctx and config.CLIPS_PER_LONG > 0:
        failures += config.CLIPS_PER_LONG - make_clips(ctx, config.CLIPS_PER_LONG, history, do_upload)

    hooks = random.sample(list(script_gen.HOOK_TYPES), k=min(config.NEW_SHORTS, 5))
    topics = (script_gen.related_topics(ctx["script"], niche, history, config.NEW_SHORTS)
              if ctx else [])
    link = full_video_link(ctx)
    for k in range(config.NEW_SHORTS):
        hook = hooks[k % len(hooks)]
        topic = topics[k] if k < len(topics) else None
        n = niche if topic else (niche_arg if niche_arg != "auto"
                                 else choose_niche("short", history, [niche]))
        try:
            make_video("short", n, history, do_upload, topic=topic, hook_type=hook,
                       extra_desc=link if topic else "")
            if topic:
                history[-1]["links_to"] = "long video"
                save_history(history)
        except Exception:  # noqa: BLE001
            failures += 1
            print(f"[short {k + 1}] FAILED")
            traceback.print_exc()
    return failures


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
    day = dt.date.today().isoformat()
    failures, taken = 0, []
    if args.kind == "daily" and not args.script_file:
        failures = daily_batch(args.niche, history, do_upload)
    else:
        plan = ["long", "short"] if args.kind == "both" else [args.kind]
        for kind in plan:
            niche = args.niche if args.niche != "auto" else choose_niche(kind, history, taken)
            taken.append(niche)
            try:
                make_video(kind, niche, history, do_upload, args.script_file)
            except Exception:  # noqa: BLE001
                failures += 1
                print(f"[{kind}] FAILED")
                traceback.print_exc()
    write_batch_summary(day, history)
    print(f"[done] YouTube API units used: {upload.used_units} of {config.DAILY_QUOTA}")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
