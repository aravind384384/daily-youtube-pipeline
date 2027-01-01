"""Uploads to YouTube with the official YouTube Data API (free quota: 10,000 units/day;
one upload costs about 1,600, so 2 videos a day fits easily)."""
import datetime as dt

from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

from . import config

SCOPES = ["https://www.googleapis.com/auth/youtube.upload",
          "https://www.googleapis.com/auth/youtube.force-ssl"]


# Rough count of API units used in this run, so we never go over the daily limit.
used_units = 0
COST_UPLOAD, COST_THUMB, COST_CAPTIONS = 1600, 50, 400


def can_upload():
    return used_units + COST_UPLOAD <= config.DAILY_QUOTA


_used_slots = set()


def next_publish_time(now=None):
    """The next free publish slot (UTC) at least 20 minutes away, or None = publish now."""
    if config.PUBLISH_TIMES.lower() in ("off", "none", "no", "") or config.UPLOAD_PRIVACY != "public":
        return None
    now = now or dt.datetime.now(dt.timezone.utc)
    slots = []
    for t in config.PUBLISH_TIMES.split(","):
        try:
            hh, mm = (int(x) for x in t.strip().split(":"))
        except ValueError:
            continue
        for day in (0, 1):   # a slot after midnight UTC belongs to the next day
            when = (now + dt.timedelta(days=day)).replace(hour=hh, minute=mm, second=0,
                                                          microsecond=0)
            if when - now >= dt.timedelta(minutes=20) and when - now <= dt.timedelta(hours=14):
                slots.append(when)
                break
    for when in sorted(slots):
        if when not in _used_slots:
            _used_slots.add(when)
            return when
    if _used_slots:   # more videos than slots: space the rest 75 minutes apart
        when = max(_used_slots) + dt.timedelta(minutes=75)
        _used_slots.add(when)
        return when
    return None


def ready():
    return all([config.YT_CLIENT_ID, config.YT_CLIENT_SECRET, config.YT_REFRESH_TOKEN])


def _client():
    creds = Credentials(
        token=None,
        refresh_token=config.YT_REFRESH_TOKEN,
        client_id=config.YT_CLIENT_ID,
        client_secret=config.YT_CLIENT_SECRET,
        token_uri="https://oauth2.googleapis.com/token",
    )
    return build("youtube", "v3", credentials=creds, cache_discovery=False)


def upload(video_path, meta, thumbnail=None, srt=None, publish_at=None):
    global used_units
    if not can_upload():
        print(f"[upload] skipped {video_path.name}: daily YouTube quota would be exceeded")
        return None
    yt = _client()
    used_units += COST_UPLOAD
    when = publish_at or next_publish_time()
    body = {
        "snippet": {
            "title": meta["title"][:100],
            "description": meta["description"][:4900],
            "tags": meta.get("tags", [])[:15],
            "categoryId": config.CATEGORY_ID,
            "defaultLanguage": "en",
            "defaultAudioLanguage": "en",
        },
        "status": {
            "privacyStatus": config.UPLOAD_PRIVACY,
            "selfDeclaredMadeForKids": False,
            "containsSyntheticMedia": meta.get("ai_use", config.DECLARE_SYNTHETIC),
        },
    }
    if when:
        # YouTube's way of scheduling: upload as private with a publish time.
        body["status"]["privacyStatus"] = "private"
        body["status"]["publishAt"] = when.strftime("%Y-%m-%dT%H:%M:%S.000Z")
        print(f"[upload] scheduled to go public at {when:%Y-%m-%d %H:%M} UTC")
    media = MediaFileUpload(str(video_path), mimetype="video/mp4", chunksize=8 * 1024 * 1024,
                            resumable=True)
    req = yt.videos().insert(part="snippet,status", body=body, media_body=media)
    resp = None
    while resp is None:
        status, resp = req.next_chunk()
        if status:
            print(f"[upload] {int(status.progress() * 100)}%")
    vid = resp["id"]
    print(f"[upload] done: https://youtu.be/{vid}")

    if thumbnail and used_units + COST_THUMB <= config.DAILY_QUOTA:
        used_units += COST_THUMB
        try:
            yt.thumbnails().set(videoId=vid, media_body=MediaFileUpload(str(thumbnail))).execute()
        except Exception as e:  # noqa: BLE001
            print(f"[upload] thumbnail skipped (verify your channel's phone number to enable): {e}")
    # Captions cost 400 units; only upload them if that still leaves room for the
    # remaining uploads of the day (YouTube also makes automatic captions).
    if srt and used_units + COST_CAPTIONS + COST_UPLOAD * 5 <= config.DAILY_QUOTA:
        used_units += COST_CAPTIONS
        try:
            yt.captions().insert(
                part="snippet",
                body={"snippet": {"videoId": vid, "language": "en", "name": "English",
                                  "isDraft": False}},
                media_body=MediaFileUpload(str(srt), mimetype="application/octet-stream"),
            ).execute()
        except Exception as e:  # noqa: BLE001
            print(f"[upload] captions skipped: {e}")
    return vid


def set_thumbnail(video_id, thumbnail):
    """Add a thumbnail to a video that is already on YouTube (50 units)."""
    global used_units
    used_units += COST_THUMB
    _client().thumbnails().set(videoId=video_id,
                               media_body=MediaFileUpload(str(thumbnail))).execute()
