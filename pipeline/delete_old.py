"""Deletes the videos this pipeline uploaded (every video_id in data/history.json)
from YouTube. Videos on the channel that the pipeline did not upload are listed,
never touched. Deleting cannot be undone."""
import json
import sys

from googleapiclient.errors import HttpError

from . import upload
from .main import load_history, save_history


def channel_uploads(yt):
    ch = yt.channels().list(part="contentDetails", mine=True).execute()
    pl = ch["items"][0]["contentDetails"]["relatedPlaylists"]["uploads"]
    out, token = {}, None
    while True:
        r = yt.playlistItems().list(part="snippet", playlistId=pl, maxResults=50,
                                    pageToken=token).execute()
        for it in r.get("items", []):
            out[it["snippet"]["resourceId"]["videoId"]] = it["snippet"]["title"]
        token = r.get("nextPageToken")
        if not token:
            return out


def main():
    yt = upload._client()
    history = load_history()
    ours = {h["video_id"]: h for h in history if h.get("video_id") and not h.get("deleted")}
    on_channel = channel_uploads(yt)
    print(f"[delete] channel has {len(on_channel)} videos; pipeline uploaded {len(ours)}")
    others = {v: t for v, t in on_channel.items() if v not in ours}
    deleted = failed = 0
    for vid, h in ours.items():
        if vid not in on_channel:
            print(f"[delete] already gone: {vid} {h['title']}")
            h["deleted"] = True
            continue
        try:
            yt.videos().delete(id=vid).execute()
            h["deleted"] = True
            deleted += 1
            print(f"[delete] deleted {vid} {h['title']}")
        except HttpError as e:
            failed += 1
            print(f"[delete] FAILED {vid}: {e}")
            if e.resp.status == 403 and "quota" in str(e).lower():
                break
    save_history(history)
    print(f"[delete] deleted {deleted}, failed {failed}")
    print(f"[keep] {len(others)} video(s) not made by the pipeline, left alone:")
    for v, t in others.items():
        print(f"[keep] https://youtu.be/{v}  {t}")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
