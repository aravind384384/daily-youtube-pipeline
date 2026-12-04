"""Finish a day whose uploads were cut short: uploads videos from a run's saved files
that never reached YouTube, and adds thumbnails to the ones that did.

Used by the "Retry uploads" workflow, which first downloads that run's videos into out/."""
import datetime as dt
import json
import sys

from . import config, upload
from .main import FULL_LINK_PLACEHOLDER, load_history, save_history


def main():
    history = load_history()
    by_file = {h.get("file"): h for h in history}
    failed = 0
    # Long videos first, so the Shorts can link to them.
    videos = sorted(config.OUT.glob("*.mp4"), key=lambda v: ("-long-" not in v.name, v.name))
    long_links = {}
    for video in videos:
        meta_file, thumb = video.with_suffix(".json"), video.with_suffix(".jpg")
        thumb = thumb if thumb.exists() else None
        entry = by_file.get(video.name)
        try:
            if entry and entry.get("video_id"):
                if "-long-" in video.name:
                    long_links[video.name[:10]] = entry["video_id"]
                if thumb:
                    upload.set_thumbnail(entry["video_id"], thumb)
                    print(f"[retry] thumbnail added: https://youtu.be/{entry['video_id']}")
                continue
            if not meta_file.exists():
                print(f"[retry] no title/description saved for {video.name}; skipped")
                continue
            meta = json.loads(meta_file.read_text())
            if FULL_LINK_PLACEHOLDER in meta.get("description", ""):
                vid_long = long_links.get(video.name[:10])
                meta["description"] = meta["description"].replace(
                    "Watch the full video: " + FULL_LINK_PLACEHOLDER + "\n\n",
                    f"Watch the full video: https://youtu.be/{vid_long}\n\n" if vid_long else "")
            vid = upload.upload(video, meta, thumbnail=thumb)
            if not vid:
                failed += 1
                continue
            if "-long-" in video.name:
                long_links[video.name[:10]] = vid
            if entry:   # made in review mode: fill in the YouTube id
                entry["video_id"] = vid
            else:
                kind = video.stem.split("-")[3] if video.stem.count("-") >= 4 else "short"
                history.append({"date": video.name[:10] or dt.date.today().isoformat(),
                                "kind": kind, "niche": "", "title": meta["title"],
                                "topic": meta["title"], "video_id": vid, "file": video.name})
            save_history(history)
        except Exception as e:  # noqa: BLE001
            failed += 1
            print(f"[retry] {video.name} failed: {e}")
    print(f"[done] YouTube API units used: {upload.used_units}")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
