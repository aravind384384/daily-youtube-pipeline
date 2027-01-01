"""Schedules finished Shorts from cartoon/queue/ on YouTube at 7:30 PM India time, one
every second day, starting after the last video already scheduled on the channel. Each video is a .mp4 plus a .json (title, description, tags) with the same name.

Videos already scheduled are never moved. A title
that is already on the channel is never uploaded again. A .json without its .mp4 is only
planned, so pushing the .json files alone is a safe dry run."""
import datetime as dt
import hashlib
import json
import re
import sys

from . import config, upload
from .delete_old import channel_uploads
from .main import load_history, save_history

QUEUE = config.ROOT / "cartoon" / "queue"
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
SLOT = dt.time(19, 30)
EVERY = dt.timedelta(days=2)
LEAD = dt.timedelta(minutes=30)     # time YouTube needs to process a video


def norm(title):
    return re.sub(r"[^a-z0-9]+", "", title.lower())


def free_slots(taken, now):
    """Upcoming slots, soonest first, after the last of the taken ones (UTC datetimes)."""
    day = now.astimezone(IST).date()
    if taken:
        day = max(day, max(taken).astimezone(IST).date() + EVERY)
    while True:
        when = dt.datetime.combine(day, SLOT, IST).astimezone(dt.timezone.utc)
        if when >= now + LEAD:
            yield when
            day += EVERY
        else:
            day += dt.timedelta(days=1)


def scheduled_times(yt, ids):
    """{video id: publish time} of the channel's videos that are not public yet."""
    taken = {}
    for i in range(0, len(ids), 50):
        r = yt.videos().list(part="status", id=",".join(ids[i:i + 50])).execute()
        for v in r.get("items", []):
            at = v["status"].get("publishAt")
            if not at:
                print(f"[state] {v['status']['privacyStatus']} {v['id']}")
            else:
                print(f"[state] scheduled {v['id']} AI use: {v['status'].get('containsSyntheticMedia')}")
            if at:
                taken[v["id"]] = (dt.datetime.fromisoformat(at.replace("Z", "+00:00"))
                                  .replace(second=0, microsecond=0))
    return taken


def is_public(yt, video_id):
    items = yt.videos().list(part="status", id=video_id).execute().get("items", [])
    return bool(items) and items[0]["status"]["privacyStatus"] != "private"


def hold(yt, video_id):
    """Takes a scheduled video off the schedule; it stays on the channel as private."""
    v = yt.videos().list(part="status", id=video_id).execute()["items"][0]
    status = v["status"]
    if status["privacyStatus"] != "private":
        raise RuntimeError(f"{video_id} is not private any more, left alone")
    keep = ("privacyStatus", "license", "embeddable", "publicStatsViewable",
            "selfDeclaredMadeForKids", "containsSyntheticMedia")
    yt.videos().update(part="status", body={
        "id": video_id, "status": {k: status[k] for k in keep if k in status}}).execute()
    print(f"[queue]   taken off the schedule, still private: {video_id}")


def remove_unreleased(yt, video_id, history):
    """Deletes a scheduled video that a newer version replaces. Never touches a public one."""
    items = yt.videos().list(part="status", id=video_id).execute().get("items", [])
    if not items:
        print(f"[queue]   replaced video {video_id} is already gone")
    elif items[0]["status"]["privacyStatus"] != "private":
        raise RuntimeError(f"{video_id} is not private any more, left alone")
    else:
        yt.videos().delete(id=video_id).execute()
        print(f"[queue]   deleted the unreleased version it replaces: {video_id}")
    for h in history:
        if h.get("video_id") == video_id:
            h["deleted"] = True


def main():
    yt = upload._client()
    on_channel = channel_uploads(yt)
    history = load_history()
    live = {norm(t) for t in on_channel.values()}
    live |= {norm(h["title"]) for h in history if h.get("video_id") and not h.get("deleted")}
    taken = scheduled_times(yt, list(on_channel))
    print(f"[queue] channel has {len(on_channel)} videos, {len(taken)} scheduled")
    for vid, at in sorted(taken.items(), key=lambda x: x[1]):
        print(f"[queue]   {at.astimezone(IST):%a %d %b %I:%M %p} IST {vid} {on_channel[vid]}")
    for vid, t in sorted(on_channel.items(), key=lambda x: x[1]):
        print(f"[channel] {vid} {t}")
    if (QUEUE / "PAUSE").exists():   # look only: print the state, change nothing
        for h in history:
            if h.get("publish_at") and not h.get("deleted"):
                state = "public" if is_public(yt, h["video_id"]) else "private"
                print(f"[queue]   {state} {h['video_id']} {h['title']}")
        print("[queue] paused, nothing uploaded")
        return
    now = dt.datetime.now(dt.timezone.utc)
    # GitHub takes files up to 100 MB: a bigger video is queued as name.mp4.part00, part01...
    for first in sorted(QUEUE.glob("*.mp4.part00")):
        whole = first.with_suffix("")
        with whole.open("wb") as out:
            for part in sorted(QUEUE.glob(whole.name + ".part*")):
                out.write(part.read_bytes())
    metas = {f: json.loads(f.read_text(encoding="utf-8")) for f in sorted(QUEUE.glob("*.json"))}
    for meta in metas.values():
        # "hold_original": do not let the old version go public while its new one waits
        if meta.get("hold_original") and meta.get("replaces") in taken:
            hold(yt, meta["replaces"])
            del taken[meta["replaces"]]
    slots = free_slots(set(taken.values()), now)
    failed = 0
    for meta_file, meta in metas.items():
        video = meta_file.with_suffix(".mp4")
        if norm(meta["title"]) in live:
            print(f"[queue] already on the channel, skipped: {meta['title']}")
            continue
        if meta.get("replaces") and is_public(yt, meta["replaces"]):
            print(f"[queue] the older version is already public, skipped: {meta['title']}")
            continue
        # A video that "replaces" a scheduled one takes over its slot, so a run that
        # stops halfway still leaves two different videos a day.
        when = taken.get(meta.get("replaces"))
        if not when or when < now + LEAD:
            when = next(slots)
        if meta.get("publish_at"):      # a date the owner picked for this video
            when = dt.datetime.fromisoformat(meta["publish_at"]).astimezone(dt.timezone.utc)
            if when < now + LEAD:
                print(f"[queue] its date has passed, skipped: {meta['title']}")
                failed += 1
                continue
            if meta.get("kind", "short") == "short" and when in taken.values():
                print(f"[queue] its slot is already taken, skipped: {meta['title']}")
                failed += 1
                continue
        print(f"[queue] {when.astimezone(IST):%a %d %b %I:%M %p} IST: {meta['title']}")
        if not video.exists():
            print("[queue]   no .mp4 yet, planned only")
            continue
        want = meta.get("sha256")
        if want and hashlib.sha256(video.read_bytes()).hexdigest() != want:
            print("[queue]   the file does not match its checksum, skipped")
            failed += 1
            continue
        thumb, srt = meta_file.with_suffix(".jpg"), meta_file.with_suffix(".srt")
        try:
            vid = upload.upload(video, meta, publish_at=when,
                                thumbnail=thumb if thumb.exists() else None,
                                srt=srt if srt.exists() else None)
        except Exception as e:  # noqa: BLE001
            vid = None
            print(f"[queue]   FAILED: {e}")
            if "uploadLimitExceeded" in str(e):
                print("[queue] YouTube's upload limit is reached; the rest stay in the queue")
                failed += 1
                break
        if not vid:
            failed += 1
            continue
        live.add(norm(meta["title"]))
        history.append({"date": when.astimezone(IST).date().isoformat(), "kind": meta.get("kind", "short"),
                        "niche": "", "title": meta["title"], "topic": meta["title"],
                        "video_id": vid, "file": video.name,
                        "publish_at": when.isoformat()})
        save_history(history)
        if meta.get("replaces"):
            try:
                remove_unreleased(yt, meta["replaces"], history)
                save_history(history)
            except Exception as e:  # noqa: BLE001
                failed += 1
                print(f"[queue]   could not remove {meta['replaces']}: {e}")
        for f in QUEUE.glob(meta_file.stem + ".*"):
            f.unlink()
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
