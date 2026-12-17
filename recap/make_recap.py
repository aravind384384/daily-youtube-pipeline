"""Movie recap Short maker.

Turns movie clips (supplied by the channel owner) plus a written plan into a vertical
YouTube Short: AI voice (Kokoro) explaining the scene over the clips, word-by-word
subtitles, short moments with the movie's own sound, and a beat-cut character edit
at the end.

    python -m recap.make_recap PLAN.json --clips CLIPS_DIR --out OUT.mp4

PLAN.json (see recap/example_plan.json):
{
  "movie": "Movie Name (2010)",
  "hook": "He has 10 seconds to escape",          # big text at the top, first 3 s
  "voice": "am_michael",                          # Kokoro voice (optional)
  "parts": [
    {"say": "Narration sentence(s).", "clip": "a.mp4", "from": 12.5},
    {"clip": "a.mp4", "from": 40, "to": 43.5},    # no "say": movie's own sound plays
    ...
  ],
  "edit": {                                       # character edit at the end (optional)
    "name": "CHARACTER NAME",
    "music": "edit-music.mp3",                    # optional; a beat is generated if absent
    "bpm": 100,
    "shots": [{"clip": "a.mp4", "at": 51.0}, ...] # one short cut per beat
  }
}
"""
import argparse
import json
import math
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from pipeline import tts  # noqa: E402
from pipeline.util import probe_duration, run  # noqa: E402

W, H, FPS = 1080, 1920, 30
FG_W = 1188              # movie frame is slightly zoomed (10%) and cropped to the width
FG_Y = 520               # top of a 16:9 movie frame on the vertical canvas
FG_MAX_H = 1100          # tallest the movie frame may be (keeps captions clear)
FG_TOP_MIN = 170
CAPTION_Y = 1380         # captions sit under the movie frame
ORIGINAL_UNDER_VOICE = 0.12   # movie sound level while the AI voice talks
ENC_V = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
         "-r", str(FPS)]
ENC_A = ["-c:a", "aac", "-b:a", "192k", "-ar", "44100", "-ac", "2"]
DEFAULT_VOICE = "am_michael"


def has_audio(path):
    out = run(["ffprobe", "-v", "error", "-select_streams", "a:0",
               "-show_entries", "stream=codec_type", "-of", "csv=p=0", str(path)])
    return "audio" in out


def frame_size(path):
    out = run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
               "stream=width,height", "-of", "csv=p=0", str(path)]).strip().split(",")
    return int(out[0]), int(out[1])


def vertical_filter(src, zoom_punch=False, flash=False):
    """Movie frame centred on a blurred copy of itself, sized for a 9:16 Short."""
    sw, sh = frame_size(src)
    # Wide frames are zoomed 10% and cropped to the width; tall frames (already
    # vertical edits) are fitted into a box that leaves room for captions below.
    fg_w = FG_W
    if FG_W * sh / sw > FG_MAX_H:
        fg_w = int(FG_MAX_H * sw / sh / 2) * 2
    fg_h = int(round(fg_w * sh / sw / 2)) * 2
    crop_w = min(W, fg_w)
    if zoom_punch:
        # quick push-in at the start of each edit shot
        fg = (f"scale=w='trunc({fg_w}*(1+0.3*max(0,1-t/0.22))/2)*2':h=-2:eval=frame,"
              f"crop={crop_w}:{fg_h}")
    else:
        fg = f"scale={fg_w}:-2,crop={crop_w}:{fg_h}"
    f = (f"[0:v]fps={FPS},setsar=1,split[a][b];"
         f"[a]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},"
         f"boxblur=24:3,eq=brightness=-0.18:saturation=0.8[bg];"
         f"[b]{fg}[fg];"
         f"[bg][fg]overlay=(W-w)/2:{max(FG_TOP_MIN, FG_Y + (int(W * 9 / 16) - fg_h) // 2)},format=yuv420p")
    if flash:
        f += ",fade=t=in:st=0:d=0.12:color=white"
    return f + "[v]"


def clip_part(src, start, dur, out, audio_mode, voice=None, zoom_punch=False, flash=False):
    """Render one part: a piece of a movie clip, laid out vertically, with sound.

    audio_mode: "original" (movie sound), "voice" (AI voice + quiet movie sound),
                "mute" (silence, used for the edit before music is laid on)."""
    clip_len = probe_duration(src)
    start = max(0.0, min(start, max(0.0, clip_len - 0.5)))
    loop = start + dur > clip_len + 0.05
    inp = (["-stream_loop", "-1"] if loop else []) + ["-ss", f"{start:.3f}", "-t", f"{dur:.3f}",
                                                      "-i", str(src)]
    src_audio = has_audio(src)
    fc = vertical_filter(src, zoom_punch, flash)
    extra_in = []
    if audio_mode == "voice":
        extra_in = ["-i", str(voice)]
        if src_audio:
            fc += (f";[0:a]aresample=44100,volume={ORIGINAL_UNDER_VOICE},apad[o];"
                   f"[1:a]aresample=44100,apad[n];[n][o]amix=inputs=2:normalize=0[am]")
        else:
            fc += ";[1:a]aresample=44100,apad[am]"
    elif audio_mode == "original" and src_audio:
        fc += ";[0:a]aresample=44100,apad,afade=t=in:d=0.08[am]"
    else:
        extra_in = ["-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo"]
        fc += ";[1:a]anull[am]"
    run(["ffmpeg", "-y", "-loglevel", "error", *inp, *extra_in, "-filter_complex", fc,
         "-map", "[v]", "-map", "[am]", "-t", f"{dur:.3f}", *ENC_V, *ENC_A, str(out)])


# ---------------------------------------------------------------- music for the edit
def make_beat(dur, bpm, out):
    """An original, generated beat (kick + bass + hat), so no music licence is needed."""
    b = 60.0 / bpm
    kick = f"0.9*sin(2*PI*(45+90*exp(-mod(t,{b})*30))*mod(t,{b}))*exp(-mod(t,{b})*9)"
    bass_notes = [55.0, 55.0, 65.41, 49.0]
    bar = 4 * b
    bass = ("0.25*sin(2*PI*if(lt(mod(t,{bar}),{q}),{n0},if(lt(mod(t,{bar}),{h}),{n1},"
            "if(lt(mod(t,{bar}),{tq}),{n2},{n3})))*t)*(0.6+0.4*exp(-mod(t,{b})*4))").format(
        bar=bar, q=b, h=2 * b, tq=3 * b, b=b, n0=bass_notes[0], n1=bass_notes[1],
        n2=bass_notes[2], n3=bass_notes[3])
    hat = f"0.06*(random(0)*2-1)*exp(-mod(t+{b / 2},{b})*60)"
    expr = f"({kick})+({bass})+({hat})"
    run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i",
         f"aevalsrc='{expr}|{expr}':s=44100:d={dur:.3f}",
         "-af", f"lowpass=f=6000,afade=t=out:st={max(0, dur - 1.2):.2f}:d=1.2,volume=0.9",
         str(out)])


# ---------------------------------------------------------------- subtitles
def _ts(t):
    t = max(0.0, t)
    hh, rem = divmod(t, 3600)
    mm, ss = divmod(rem, 60)
    return f"{int(hh)}:{int(mm):02d}:{ss:05.2f}"


def _clean(s):
    return s.replace("\\", "").replace("{", "(").replace("}", ")")


def write_ass(path, words, hook, title, name_at):
    lines = [
        "[Script Info]", "ScriptType: v4.00+", f"PlayResX: {W}", f"PlayResY: {H}",
        "WrapStyle: 0", "ScaledBorderAndShadow: yes", "", "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, "
        "BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, "
        "BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        "Style: Cap,DejaVu Sans,80,&H00FFFFFF,&H00FFFFFF,&H00000000,&H64000000,"
        f"-1,0,0,0,100,100,0,0,1,7,3,8,60,60,{CAPTION_Y},1",
        "Style: Hook,DejaVu Sans,70,&H00000000,&H00000000,&H0000E5FF,&H0000E5FF,"
        "-1,0,0,0,100,100,0,0,3,18,0,8,80,80,230,1",
        "Style: Title,DejaVu Sans,46,&H00FFFFFF,&H00FFFFFF,&H00000000,&H64000000,"
        "-1,0,0,0,100,100,2,0,1,4,2,8,80,80,80,1",
        "Style: Name,DejaVu Sans,120,&H00FFFFFF,&H00FFFFFF,&H00000000,&H64000000,"
        f"-1,0,0,0,100,100,8,0,1,8,4,8,60,60,{CAPTION_Y},1",
        "", "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    end_all = (words[-1]["end"] + 1) if words else 3.0
    if title:
        lines.append(f"Dialogue: 0,0:00:00.00,{_ts(max(end_all, name_at or 0) + 30)},Title,,0,0,0,,"
                     + _clean(title).upper())
    if hook:
        lines.append("Dialogue: 1,0:00:00.00,0:00:03.20,Hook,,0,0,0,,"
                     "{\\fad(0,250)\\fscx90\\fscy90\\t(0,150,\\fscx100\\fscy100)}"
                     + _clean(hook).upper())
    # 3 words on screen at a time, the spoken word highlighted in yellow
    chunks, cur = [], []
    for w in words:
        cur.append(w)
        if len(cur) >= 3 or re.search(r"[.,!?;:]$", w["word"]) or w.get("last"):
            chunks.append(cur)
            cur = []
    if cur:
        chunks.append(cur)
    for ci, ch in enumerate(chunks):
        nxt = chunks[ci + 1][0]["start"] if ci + 1 < len(chunks) else ch[-1]["end"] + 0.25
        end_chunk = min(nxt, ch[-1]["end"] + 0.35)
        for wi, wd in enumerate(ch):
            st = wd["start"]
            en = ch[wi + 1]["start"] if wi + 1 < len(ch) else end_chunk
            txt = " ".join(("{\\c&H00E5FF&}" + _clean(o["word"]).upper() + "{\\c&HFFFFFF&}")
                           if j == wi else _clean(o["word"]).upper() for j, o in enumerate(ch))
            pop = "{\\fscx108\\fscy108\\t(0,90,\\fscx100\\fscy100)}" if wi == 0 else ""
            lines.append(f"Dialogue: 0,{_ts(st)},{_ts(en)},Cap,,0,0,0,,{pop}{txt}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


# ---------------------------------------------------------------- main
def build(plan, clips_dir, out, work):
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    voice = plan.get("voice") or DEFAULT_VOICE

    def clip_path(name):
        p = clips_dir / name
        if not p.exists():
            raise SystemExit(f"Clip not found: {p}")
        return p

    segs, words, t = [], [], 0.0
    for i, part in enumerate(plan["parts"]):
        src = clip_path(part["clip"])
        seg = work / f"part{i:03d}.mp4"
        if part.get("say"):
            wav = work / f"voice{i:03d}.wav"
            ws = tts._kokoro_speak(part["say"], voice, wav)
            dur = probe_duration(wav) + float(part.get("pause", 0.25))
            if part.get("to"):
                dur = max(dur, float(part["to"]) - float(part.get("from", 0)))
            clip_part(src, float(part.get("from", 0)), dur, seg, "voice", voice=wav)
            for j, w in enumerate(ws):
                words.append({**w, "start": w["start"] + t, "end": w["end"] + t,
                              "last": j == len(ws) - 1})
        else:
            dur = float(part["to"]) - float(part["from"])
            clip_part(src, float(part["from"]), dur, seg, "original")
        print(f"[recap] part {i + 1}/{len(plan['parts'])}: {dur:.1f}s")
        segs.append(seg)
        t += dur

    name_at = None
    edit = plan.get("edit")
    if edit and edit.get("shots"):
        bpm = float(edit.get("bpm", 100))
        beat = 60.0 / bpm
        per = int(edit.get("beats_per_shot", 1))
        name_at = t
        eparts = []
        for k, shot in enumerate(edit["shots"]):
            seg = work / f"edit{k:03d}.mp4"
            d = beat * float(shot.get("beats", per))
            clip_part(clip_path(shot["clip"]), float(shot["at"]), d, seg, "mute",
                      zoom_punch=True, flash=(k % 2 == 0))
            eparts.append(seg)
        lst = work / "edit.txt"
        lst.write_text("".join(f"file '{p.name}'\n" for p in eparts))
        edit_silent = work / "edit_silent.mp4"
        run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(lst),
             "-c", "copy", str(edit_silent)])
        edur = probe_duration(edit_silent)
        music = work / "edit_music.wav"
        if edit.get("music"):
            run(["ffmpeg", "-y", "-loglevel", "error", "-ss", str(edit.get("music_from", 0)),
                 "-i", str(clip_path(edit["music"])), "-t", f"{edur:.3f}", "-af",
                 f"afade=t=in:d=0.3,afade=t=out:st={max(0, edur - 1.2):.2f}:d=1.2",
                 "-ar", "44100", "-ac", "2", str(music)])
        else:
            make_beat(edur, bpm, music)
        edit_seg = work / "edit.mp4"
        run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(edit_silent), "-i", str(music),
             "-map", "0:v", "-map", "1:a", "-c:v", "copy", *ENC_A, "-shortest", str(edit_seg)])
        segs.append(edit_seg)
        t += edur
        print(f"[recap] character edit: {len(eparts)} cuts, {edur:.1f}s")

    lst = work / "all.txt"
    lst.write_text("".join(f"file '{p.name}'\n" for p in segs))
    joined = work / "joined.mp4"
    run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(lst),
         "-c", "copy", str(joined)])
    total = probe_duration(joined)

    ass = work / "subs.ass"
    write_ass(ass, words, plan.get("hook"), plan.get("movie"), name_at)
    vf = "ass=subs.ass"
    if name_at is not None and edit.get("name"):
        # character name slams in during the edit
        name = _clean(edit["name"]).upper().replace("'", "\u2019").replace(":", "\\:")
        nt = name_at + min(1.0, (total - name_at) / 3)
        vf += (f",drawtext=fontfile=/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf:"
               f"text='{name}':fontsize={min(118, int(1450 / max(1, len(name))))}:fontcolor=white:borderw=8:bordercolor=black:"
               f"x=(w-text_w)/2:y={CAPTION_Y}:enable='gte(t,{nt:.2f})':"
               f"alpha='min(1,(t-{nt:.2f})*6)'")
    out.parent.mkdir(parents=True, exist_ok=True)
    run(["ffmpeg", "-y", "-loglevel", "error", "-i", "joined.mp4", "-vf", vf,
         "-af", "loudnorm=I=-14:TP=-1.5:LRA=11", *ENC_V, *ENC_A,
         "-movflags", "+faststart", str(out.resolve())], cwd=work)
    print(f"[recap] done: {out} ({total:.1f}s)")
    if total < 45:
        print("[recap] NOTE: under 45 seconds; add a part or two.")
    if total > 60:
        print("[recap] NOTE: over 60 seconds; Shorts must be 3 minutes or less, "
              "but 45-60 s keeps people watching.")
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("plan")
    ap.add_argument("--clips", required=True, help="folder with the movie clips")
    ap.add_argument("--out", required=True)
    ap.add_argument("--work", default=str(ROOT / "work" / "recap"))
    a = ap.parse_args()
    plan = json.loads(Path(a.plan).read_text(encoding="utf-8"))
    build(plan, Path(a.clips), Path(a.out), Path(a.work))


if __name__ == "__main__":
    main()
