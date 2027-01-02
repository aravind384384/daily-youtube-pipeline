"""Prints the channel's totals and the numbers of each public video. Changes nothing."""
from . import upload
from .delete_old import channel_uploads


def main():
    yt = upload._client()
    s = yt.channels().list(part="statistics", mine=True).execute()["items"][0]["statistics"]
    print(f"[stats] channel {s}")
    ids = list(channel_uploads(yt))
    rows = []
    for i in range(0, len(ids), 50):
        r = yt.videos().list(part="status,snippet,statistics,contentDetails",
                             id=",".join(ids[i:i + 50])).execute()
        rows += [v for v in r.get("items", []) if v["status"]["privacyStatus"] == "public"]
    for v in sorted(rows, key=lambda v: v["snippet"]["publishedAt"]):
        n = v["statistics"]
        print(f"[stats] {v['snippet']['publishedAt']} | views {n.get('viewCount')} | likes "
              f"{n.get('likeCount')} | comments {n.get('commentCount')} | "
              f"{v['contentDetails']['duration']} | {v['id']} | {v['snippet']['title']}")


if __name__ == "__main__":
    main()
