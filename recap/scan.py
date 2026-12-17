"""Contact sheets for movie clips: one frame every N seconds with its timestamp,
so whoever writes the plan can pick exact moments.

    python -m recap.scan CLIPS_DIR OUT_DIR [--every 2]
"""
import argparse
import subprocess
from pathlib import Path

VIDEO = {".mp4", ".mkv", ".mov", ".webm", ".avi", ".m4v"}
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("clips")
    ap.add_argument("out")
    ap.add_argument("--every", type=float, default=2.0)
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    for clip in sorted(Path(a.clips).iterdir()):
        if clip.suffix.lower() not in VIDEO:
            continue
        dur = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                                    "-of", "csv=p=0", str(clip)], capture_output=True,
                                   text=True).stdout.strip() or 0)
        n = max(1, int(dur / a.every))
        cols = 5
        rows = min(8, (n + cols - 1) // cols)
        vf = (f"fps=1/{a.every},scale=384:-2,drawtext=fontfile={FONT}:"
              f"text='%{{pts\\:hms}}':x=6:y=6:fontsize=22:fontcolor=yellow:box=1:boxcolor=black@0.6,"
              f"tile={cols}x{rows}:padding=4")
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(clip), "-vf", vf,
                        "-q:v", "4", str(out / f"{clip.stem}_%02d.jpg")], check=True)
        print(f"{clip.name}: {dur:.1f}s")


if __name__ == "__main__":
    main()
