"""Turns narration + footage into a finished MP4 with ffmpeg."""
import random
import re

from . import config
from .util import probe_duration, run

FPS = 30
ENC = ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "18", "-pix_fmt", "yuv420p",
       "-r", str(FPS), "-an"]


# ---------------------------------------------------------------- shots
def _shot_from_video(src, dur, w, h, out):
    length = probe_duration(src)
    vf = (f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},"
          f"fps={FPS},setsar=1")
    if length > dur + 0.6:
        start = random.uniform(0, max(0.0, min(length - dur - 0.3, length * 0.6)))
        inp = ["-ss", f"{start:.2f}", "-t", f"{dur:.3f}", "-i", str(src)]
    else:
        inp = ["-stream_loop", "-1", "-t", f"{dur:.3f}", "-i", str(src)]
    run(["ffmpeg", "-y", "-loglevel", "error", *inp, "-vf", vf, *ENC, "-t", f"{dur:.3f}", str(out)])


def _shot_from_image(src, dur, w, h, out, workdir):
    # Pre-scale once (2x) so the slow zoom ("Ken Burns") is smooth and fast.
    big = workdir / (src.stem + f"_{w}x{h}.png")
    if not big.exists():
        run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(src), "-vf",
             f"scale={w * 2}:{h * 2}:force_original_aspect_ratio=increase,crop={w * 2}:{h * 2}",
             "-frames:v", "1", str(big)])
    n = max(1, int(dur * FPS))
    zoom_in = random.random() < 0.6
    z = f"1+0.15*on/{n}" if zoom_in else f"1.15-0.15*on/{n}"
    px = random.choice(["iw/2-(iw/zoom/2)", f"(iw-iw/zoom)*on/{n}", f"(iw-iw/zoom)*(1-on/{n})"])
    py = "ih/2-(ih/zoom/2)"
    vf = f"zoompan=z='{z}':x='{px}':y='{py}':d=1:s={w}x{h}:fps={FPS},setsar=1"
    run(["ffmpeg", "-y", "-loglevel", "error", "-loop", "1", "-framerate", str(FPS),
         "-t", f"{dur:.3f}", "-i", str(big), "-vf", vf, *ENC, "-t", f"{dur:.3f}", str(out)])


def _shot_blank(dur, w, h, out):
    run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i",
         f"color=c=0x0b1020:s={w}x{h}:r={FPS}:d={dur:.3f}", *ENC, str(out)])


def build_visuals(timeline, total, kind, finder, workdir):
    fmt = config.FORMATS[kind]
    w, h = fmt["w"], fmt["h"]
    shots_dir = workdir / "shots"
    shots_dir.mkdir(parents=True, exist_ok=True)
    shots, last_asset, idx = [], None, 0
    for i, seg in enumerate(timeline):
        seg_end = timeline[i + 1]["start"] if i + 1 < len(timeline) else total
        t = seg["start"] if i else 0.0
        while seg_end - t > 0.05:
            d = random.uniform(*fmt["shot"])
            if seg_end - t - d < fmt["shot"][0] * 0.6:  # don't leave a tiny sliver
                d = seg_end - t
            asset = finder.get(seg.get("visuals", []), seg.get("specific", False))
            if asset is None:
                # nothing relevant left: keep showing the previous clip rather than
                # cutting to something unrelated
                asset = last_asset or finder.fallback()
            out = shots_dir / f"shot{idx:04d}.mp4"
            try:
                if asset is None:
                    _shot_blank(d, w, h, out)
                elif asset["kind"] == "video":
                    _shot_from_video(asset["path"], d, w, h, out)
                else:
                    _shot_from_image(asset["path"], d, w, h, out, shots_dir)
            except RuntimeError as e:
                print(f"[render] shot failed, using blank: {str(e)[:200]}")
                _shot_blank(d, w, h, out)
            if asset is not None:
                last_asset = asset
            shots.append(out)
            idx += 1
            t += d
    lst = workdir / "shots.txt"
    lst.write_text("".join(f"file 'shots/{s.name}'\n" for s in shots))
    video = workdir / "visuals.mp4"
    run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(lst),
         "-c", "copy", str(video)])
    return video


# ---------------------------------------------------------------- captions
def _ts(t):
    t = max(0.0, t)
    hh, rem = divmod(t, 3600)
    mm, ss = divmod(rem, 60)
    return f"{int(hh)}:{int(mm):02d}:{ss:05.2f}"


def _clean(word):
    return word.replace("\\", "").replace("{", "(").replace("}", ")")


def _chunks(words, max_words):
    chunk = []
    for wd in words:
        chunk.append(wd)
        if len(chunk) >= max_words or re.search(r"[.,!?;:]$", wd["word"]):
            yield chunk
            chunk = []
    if chunk:
        yield chunk


def write_captions(timeline, kind, path, headline=None):
    """Burned-in captions. For Shorts, `headline` is shown big at the top for the
    first seconds so a scrolling viewer instantly knows why to stay."""
    fmt = config.FORMATS[kind]
    w, h = fmt["w"], fmt["h"]
    if fmt["caption"] == "big":
        style = ("Style: Main,DejaVu Sans,86,&H00FFFFFF,&H00FFFFFF,&H00000000,&H64000000,"
                 "-1,0,0,0,100,100,0,0,1,7,3,2,60,60,620,1")
        max_words = 3
    else:
        style = ("Style: Main,DejaVu Sans,52,&H00FFFFFF,&H00FFFFFF,&H00000000,&H78000000,"
                 "-1,0,0,0,100,100,0,0,1,3,2,2,120,120,60,1")
        max_words = 8
    lines = [
        "[Script Info]", "ScriptType: v4.00+", f"PlayResX: {w}", f"PlayResY: {h}",
        "WrapStyle: 0", "ScaledBorderAndShadow: yes", "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, "
        "BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, "
        "BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        style,
        # Top headline: black text on a yellow box.
        "Style: Hook,DejaVu Sans,74,&H00000000,&H00000000,&H0000E5FF,&H0000E5FF,"
        "-1,0,0,0,100,100,0,0,3,18,0,8,90,90,190,1",
        "", "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    if headline and fmt["caption"] == "big":
        text = _clean(re.sub(r"#\w+", "", headline)).strip().upper()
        if text:
            lines.append("Dialogue: 1,0:00:00.00,0:00:03.20,Hook,,0,0,0,,"
                         "{\\fad(0,250)\\fscx90\\fscy90\\t(0,150,\\fscx100\\fscy100)}" + text)
    for seg in timeline:
        chunks = list(_chunks(seg["words"], max_words))
        for ci, ch in enumerate(chunks):
            end_chunk = chunks[ci + 1][0]["start"] if ci + 1 < len(chunks) else ch[-1]["end"] + 0.2
            if fmt["caption"] == "big":
                # one event per word, highlighting the word being spoken
                for wi, wd in enumerate(ch):
                    start = wd["start"]
                    end = ch[wi + 1]["start"] if wi + 1 < len(ch) else end_chunk
                    parts = []
                    for wj, other in enumerate(ch):
                        txt = _clean(other["word"]).upper()
                        parts.append("{\\c&H00E5FF&}" + txt + "{\\c&HFFFFFF&}" if wj == wi else txt)
                    pop = "{\\fscx108\\fscy108\\t(0,90,\\fscx100\\fscy100)}" if wi == 0 else ""
                    lines.append(f"Dialogue: 0,{_ts(start)},{_ts(end)},Main,,0,0,0,,{pop}{' '.join(parts)}")
            else:
                txt = " ".join(_clean(x["word"]) for x in ch)
                lines.append(f"Dialogue: 0,{_ts(ch[0]['start'])},{_ts(end_chunk)},Main,,0,0,0,,{txt}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def write_srt(timeline, path):
    out, n = [], 1

    def srt_ts(t):
        ms = int(round(t * 1000))
        hh, ms = divmod(ms, 3600000)
        mm, ms = divmod(ms, 60000)
        ss, ms = divmod(ms, 1000)
        return f"{hh:02d}:{mm:02d}:{ss:02d},{ms:03d}"

    for seg in timeline:
        for ch in _chunks(seg["words"], 10):
            out.append(f"{n}\n{srt_ts(ch[0]['start'])} --> {srt_ts(ch[-1]['end'])}\n"
                       + " ".join(w["word"] for w in ch) + "\n")
            n += 1
    path.write_text("\n".join(out), encoding="utf-8")
    return path


# ---------------------------------------------------------------- music
CHORDS = [
    [110.0, 130.81, 164.81, 220.0],      # A minor
    [98.0, 123.47, 146.83, 196.0],       # G major
    [87.31, 110.0, 130.81, 174.61],      # F major
    [73.42, 110.0, 146.83, 174.61],      # D minor-ish
]


def make_music(duration, workdir):
    files = [p for p in config.MUSIC_DIR.glob("*") if p.suffix.lower() in (".mp3", ".wav", ".m4a", ".ogg")]
    out = workdir / "music.wav"
    if files:
        src = random.choice(files)
        run(["ffmpeg", "-y", "-loglevel", "error", "-stream_loop", "-1", "-i", str(src),
             "-t", f"{duration:.2f}", "-ac", "2", "-ar", "44100", str(out)])
        return out, src.name
    # Soft generated ambient pad: slowly breathing sine chord with echo. 100% original.
    chord = random.choice(CHORDS)
    terms = []
    for i, f in enumerate(chord):
        lfo = 0.05 + 0.03 * i
        terms.append(f"0.18*sin(2*PI*{f}*t)*(0.55+0.45*sin(2*PI*{lfo:.3f}*t+{i}))")
    expr = "+".join(terms)
    run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i",
         f"aevalsrc='{expr}':s=44100:d={duration:.2f}",
         "-af", "lowpass=f=900,aecho=0.8:0.7:120|260:0.35|0.25,volume=0.6",
         "-ac", "2", str(out)])
    return out, "generated ambient pad"


# ---------------------------------------------------------------- final
def finalize(visuals, narration, subs, music, total, out):
    fade_out = max(0.0, total - 0.8)
    inputs = ["-i", str(visuals.resolve()), "-i", str(narration.resolve())]
    afilter = "[1:a]aresample=44100,apad[voice]"
    if music:
        inputs += ["-i", str(music.resolve())]
        afilter += (f";[2:a]volume=0.11,afade=t=in:d=1.5,afade=t=out:st={fade_out:.2f}:d=0.8[bg]"
                    ";[voice][bg]amix=inputs=2:duration=first:normalize=0[mix]")
    else:
        afilter += ";[voice]anull[mix]"
    afilter += ";[mix]loudnorm=I=-14:TP=-1.5:LRA=11[a]"
    vfilter = f"[0:v]ass={subs.name},fade=t=in:d=0.4,fade=t=out:st={fade_out:.2f}:d=0.8[v]"
    run(["ffmpeg", "-y", "-loglevel", "error", *inputs,
         "-filter_complex", vfilter + ";" + afilter,
         "-map", "[v]", "-map", "[a]", "-t", f"{total:.2f}",
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-pix_fmt", "yuv420p",
         "-r", str(FPS), "-c:a", "aac", "-b:a", "192k", "-ar", "44100",
         "-movflags", "+faststart", str(out.resolve())], cwd=subs.parent)
    return out
