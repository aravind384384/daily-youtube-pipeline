"""All settings in one place. Most can be changed with environment variables
(GitHub repo secrets / variables) without touching code."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORK = ROOT / "work"            # temporary files for one run (not committed)
OUT = ROOT / "out"              # finished videos (uploaded as GitHub artifacts)
DATA = ROOT / "data"            # history.json lives here (committed)
MUSIC_DIR = ROOT / "assets" / "music"


def env(name, default=""):
    v = os.environ.get(name, "")
    return v.strip() if v and v.strip() else default


# ---- API keys (set as GitHub repo secrets) ----
GEMINI_API_KEY = env("GEMINI_API_KEY")
GROQ_API_KEY = env("GROQ_API_KEY")
PEXELS_API_KEY = env("PEXELS_API_KEY")
PIXABAY_API_KEY = env("PIXABAY_API_KEY")
YT_CLIENT_ID = env("YT_CLIENT_ID")
YT_CLIENT_SECRET = env("YT_CLIENT_SECRET")
YT_REFRESH_TOKEN = env("YT_REFRESH_TOKEN")

# ---- models (free tiers; change if a provider renames them) ----
GEMINI_MODEL = env("GEMINI_MODEL", "gemini-3.5-flash")  # auto-switches if retired
GROQ_MODEL = env("GROQ_MODEL", "llama-3.3-70b-versatile")

# ---- voice (Microsoft Edge neural voices via edge-tts, free) ----
VOICES = [v.strip() for v in env(
    "TTS_VOICES",
    "en-US-AndrewMultilingualNeural,en-US-BrianMultilingualNeural,"
    "en-US-AvaMultilingualNeural,en-GB-RyanNeural,en-US-EmmaMultilingualNeural",
).split(",") if v.strip()]
TTS_RATE = env("TTS_RATE", "+4%")
TTS_ENGINE = env("TTS_ENGINE", "kokoro").lower()        # kokoro (default) | edge
KOKORO_VOICES = [v.strip() for v in env(
    "KOKORO_VOICES", "af_heart,af_bella,am_michael,am_fenrir,bm_george,bf_emma",
).split(",") if v.strip()]
TTS_SPEED = float(env("TTS_SPEED", "1.0"))

# ---- channel ----
TOPICS_FILE = ROOT / "topics.txt"


def _read_topics_file():
    """topics.txt: 'niches: a, b' line plus 'niche: idea' lines (see the file)."""
    niches, ideas = [], []
    try:
        lines = TOPICS_FILE.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        lines = []
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if ":" in line:
            head, rest = line.split(":", 1)
            head, rest = head.strip().lower(), rest.strip()
            if head == "niches":
                niches = [n.strip().lower() for n in rest.split(",") if n.strip()]
                continue
            if rest and len(head) <= 40:
                ideas.append((head, rest))
                continue
        ideas.append(("any", line))
    return niches, ideas


_file_niches, TOPIC_IDEAS = _read_topics_file()
NICHES = [n.strip().lower() for n in env("NICHES", "").split(",") if n.strip()] \
    or _file_niches or ["space", "nature", "biocentrism", "dinosaurs"]
# An idea whose "subject:" isn't one of the niches is treated as a general idea.
TOPIC_IDEAS = [(n, i) if n in NICHES or n == "any" else ("any", f"{n}: {i}")
               for n, i in TOPIC_IDEAS]

# ---- daily batch: 1 long video, 2 Shorts re-edited from it, 3 related new Shorts ----
CLIPS_PER_LONG = int(env("CLIPS_PER_LONG", "2"))
NEW_SHORTS = int(env("NEW_SHORTS", "3"))
# YouTube gives 10,000 API units a day; one upload costs 1,600, a thumbnail 50.
SHORT_MIN_SECONDS = float(env("SHORT_MIN_SECONDS", "45"))
LONG_MIN_SECONDS = float(env("LONG_MIN_SECONDS", "360"))   # 6 minutes
DAILY_QUOTA = int(env("YT_DAILY_QUOTA", "10000"))
UPLOAD_PRIVACY = env("UPLOAD_PRIVACY", "public")         # public | unlisted | private
# Videos are uploaded right after they are made, but go public at these times (UTC),
# one per slot, so they reach US + UK evenings and India nights instead of all at once.
# 14:30 UTC = 8 PM India / 2:30 PM UK / 9:30 AM New York. Set to "off" to publish at once.
PUBLISH_TIMES = env("PUBLISH_TIMES", "14:30,16:00,17:30,19:00,21:00,23:00")
CATEGORY_ID = env("YT_CATEGORY_ID", "28")                # 28 = Science & Technology
DECLARE_SYNTHETIC = env("DECLARE_SYNTHETIC_MEDIA", "false").lower() == "true"
MUSIC = env("BACKGROUND_MUSIC", "on").lower() != "off"

# ---- formats ----
FORMATS = {
    # Short: 50-60 s. Long: 6-8 min. One new shot every 2-3 s (Short) / 3-5 s (long).
    "short": dict(w=1080, h=1920, words=(130, 150), shot=(2.0, 3.0),
                  segments=(6, 9), caption="big"),
    "long": dict(w=1920, h=1080, words=(1100, 1350), shot=(3.0, 5.0),
                 segments=(20, 30), caption="bottom"),
}

FAKE = env("PIPELINE_FAKE", "0") == "1"   # offline test mode: no network needed
