"""Finds free, reusable footage. Never pulls from YouTube, films or TV.

Sources (all free):
  - Pixabay videos + photos (free key)      - Pexels videos (optional key)
  - NASA image library (public domain, no key)
  - Wikimedia Commons photos (public domain / CC0 / CC BY only, no key, credited)
"""
import hashlib
import html
import random
import re

import requests

from . import config
from .util import has_video_stream, run

UA = {"User-Agent": "daily-youtube-pipeline/1.0 (educational video bot; python-requests)"}

NICHE_FALLBACK = {
    "space": ["galaxy", "stars night sky", "nebula", "planet", "earth from space", "moon surface"],
    "nature": ["forest aerial", "ocean waves", "waterfall", "wildlife", "mountains clouds", "river"],
    "biocentrism": ["starry sky timelapse", "forest light rays", "abstract particles",
                    "human eye macro", "galaxy", "neurons"],
    "dinosaurs": ["dinosaur fossil", "dinosaur skeleton museum", "volcano", "fern forest",
                  "desert canyon", "crocodile"],
}


class Asset(dict):
    """{'path': Path, 'kind': 'video'|'image', 'credit': str}"""


def _download(url, dest):
    if dest.exists() and dest.stat().st_size > 10_000:
        return dest
    with requests.get(url, headers=UA, stream=True, timeout=120) as r:
        r.raise_for_status()
        with open(dest, "wb") as f:
            for chunk in r.iter_content(1 << 16):
                f.write(chunk)
    return dest


def _pexels_videos(query, orientation):
    if not config.PEXELS_API_KEY:
        return []
    r = requests.get("https://api.pexels.com/videos/search",
                     headers={"Authorization": config.PEXELS_API_KEY, **UA},
                     params={"query": query, "orientation": orientation, "per_page": 15,
                             "size": "medium"}, timeout=30)
    if r.status_code != 200:
        print(f"[footage] pexels {r.status_code} for '{query}'")
        return []
    out = []
    for v in r.json().get("videos", []):
        if v.get("duration", 0) < 3:
            continue
        files = [f for f in v.get("video_files", []) if f.get("width") and f.get("link")
                 and f.get("file_type") == "video/mp4"]
        # smallest file that is still at least ~1080 on the short side, else the largest
        files.sort(key=lambda f: f["width"] * f["height"])
        good = [f for f in files if min(f["width"], f["height"]) >= 1080] or files[-1:]
        if good:
            out.append({"id": f"pexels{v['id']}", "url": good[0]["link"], "kind": "video",
                        "credit": f"{v.get('user', {}).get('name', 'Pexels')} (Pexels)"})
    return out


def _pixabay_videos(query):
    if not config.PIXABAY_API_KEY:
        return []
    r = requests.get("https://pixabay.com/api/videos/",
                     params={"key": config.PIXABAY_API_KEY, "q": query, "per_page": 15,
                             "safesearch": "true"}, headers=UA, timeout=30)
    if r.status_code != 200:
        return []
    out = []
    for h in r.json().get("hits", []):
        vids = h.get("videos", {})
        f = vids.get("large") if vids.get("large", {}).get("url") else vids.get("medium")
        if f and f.get("url") and h.get("duration", 0) >= 3:
            out.append({"id": f"pixabay{h['id']}", "url": f["url"], "kind": "video",
                        "credit": f"{h.get('user', 'Pixabay')} (Pixabay)"})
    return out


def _nasa_images(query):
    try:
        r = requests.get("https://images-api.nasa.gov/search",
                         params={"q": query, "media_type": "image"}, headers=UA, timeout=30)
        r.raise_for_status()
        items = r.json()["collection"]["items"][:25]
    except Exception as e:  # noqa: BLE001
        print(f"[footage] nasa search failed: {e}")
        return []
    out = []
    for it in items:
        data = (it.get("data") or [{}])[0]
        links = it.get("links") or []
        if not links:
            continue
        # NASA's own work is public domain, but some images in its library belong to
        # others (ESA, universities, photographers). Skip anything credited elsewhere.
        credit_text = " ".join(str(data.get(k, "")) for k in
                               ("photographer", "secondary_creator", "description", "title")).lower()
        if any(w in credit_text for w in ("©", "copyright", "courtesy of", "getty", "reuters",
                                           "associated press", "esa/", "(esa)", "jaxa", "eso/", "(eso)")):
            continue
        href = links[0].get("href", "")
        # thumbnails are '~thumb.jpg'; '~large.jpg' usually exists and is a good size
        big = href.replace("~thumb.jpg", "~large.jpg").replace("~medium.jpg", "~large.jpg")
        out.append({"id": f"nasa{data.get('nasa_id', href)}", "url": big, "fallback": href,
                    "manifest": it.get("href"),
                    "kind": "image", "credit": "NASA (public domain)"})
    return out


def _pixabay_images(query):
    if not config.PIXABAY_API_KEY:
        return []
    r = requests.get("https://pixabay.com/api/",
                     params={"key": config.PIXABAY_API_KEY, "q": query, "per_page": 20,
                             "image_type": "photo", "safesearch": "true", "min_width": 1600},
                     headers=UA, timeout=30)
    if r.status_code != 200:
        return []
    return [{"id": f"pixabayimg{h['id']}", "url": h.get("largeImageURL"), "kind": "image",
             "credit": f"{h.get('user', 'Pixabay')} (Pixabay)"}
            for h in r.json().get("hits", []) if h.get("largeImageURL")]


# Only licenses that allow reuse in a video with a credit line. CC BY-SA is skipped
# because share-alike could require licensing the whole video the same way.
OK_LICENSES = re.compile(r"^(public domain|pd\b|cc0|cc by [0-9.]+$)", re.I)


def _wikimedia_images(query):
    try:
        r = requests.get("https://commons.wikimedia.org/w/api.php", headers=UA, timeout=30, params={
            "action": "query", "format": "json", "generator": "search",
            "gsrsearch": f"filetype:bitmap {query}", "gsrnamespace": 6, "gsrlimit": 25,
            "prop": "imageinfo", "iiprop": "url|size|extmetadata|mime", "iiurlwidth": 2400,
        })
        r.raise_for_status()
        pages = (r.json().get("query") or {}).get("pages", {}).values()
    except Exception as e:  # noqa: BLE001
        print(f"[footage] wikimedia search failed: {e}")
        return []
    out = []
    for pg in pages:
        info = (pg.get("imageinfo") or [{}])[0]
        meta = info.get("extmetadata") or {}
        lic = (meta.get("LicenseShortName") or {}).get("value", "")
        if not OK_LICENSES.match(lic.strip()) or info.get("mime") not in ("image/jpeg", "image/png"):
            continue
        if min(info.get("width", 0), info.get("height", 0)) < 900:
            continue
        artist = re.sub(r"<[^>]+>", "", html.unescape((meta.get("Artist") or {}).get("value", ""))).strip()
        artist = " ".join(artist.split())[:60] or "Unknown"
        out.append({"id": f"wiki{pg.get('pageid')}", "url": info.get("thumburl") or info.get("url"),
                    "kind": "image",
                    "credit": f"{artist} / Wikimedia Commons ({lic})"})
    return out



def _nasa_best_urls(manifest_url):
    """NASA lists every size of an image in a small JSON file; pick big JPEGs."""
    try:
        r = requests.get(manifest_url.replace("http://", "https://"), headers=UA, timeout=30)
        r.raise_for_status()
        files = [u.replace("http://", "https://") for u in r.json() if isinstance(u, str)]
    except Exception as e:  # noqa: BLE001
        print(f"[footage] nasa manifest failed: {e}")
        return []
    ranked = []
    for size in ("~large.jpg", "~medium.jpg", "~orig.jpg"):
        ranked += [u for u in files if u.lower().endswith(size)]
    return ranked[:3]


class FootageFinder:
    def __init__(self, kind, niche, cache_dir):
        self.kind = kind
        self.niche = niche
        self.orientation = "portrait" if kind == "short" else "landscape"
        self.cache = cache_dir
        self.cache.mkdir(parents=True, exist_ok=True)
        self.used = set()
        self.credits = set()
        self._search_cache = {}

    def _candidates(self, query):
        if query in self._search_cache:
            return self._search_cache[query]
        videos, images = [], []
        for name, fn in (("pexels", lambda: _pexels_videos(query, self.orientation)),
                         ("pixabay", lambda: _pixabay_videos(query))):
            try:
                videos += fn()
            except Exception as e:  # noqa: BLE001
                print(f"[footage] {name} search error '{query}': {e}")
        if self.niche == "space":
            images += _nasa_images(query)[:10]
        if len(videos) < 4:
            # Not enough moving footage: fill with photos (shown with a slow zoom).
            try:
                images += _pixabay_images(query)[:8]
            except Exception as e:  # noqa: BLE001
                print(f"[footage] pixabay images error: {e}")
            images += _wikimedia_images(query)[:8]
            if not images and self.niche != "space":
                images += _nasa_images(query)[:6]
        random.shuffle(videos)
        random.shuffle(images)
        # Mostly video, with a still photo roughly every third shot when available.
        cands = []
        while videos or images:
            for _ in range(2):
                if videos:
                    cands.append(videos.pop())
            if images:
                cands.append(images.pop())
        self._search_cache[query] = cands
        return cands

    def get(self, query):
        """Return one unused downloaded Asset for this query (or a niche fallback)."""
        queries = [q for q in [query, " ".join(query.split()[:2])] if q]
        queries += random.sample(NICHE_FALLBACK.get(self.niche, ["nature"]),
                                 k=min(3, len(NICHE_FALLBACK.get(self.niche, ["nature"]))))
        for q in queries:
            for c in self._candidates(q):
                if c["id"] in self.used:
                    continue
                self.used.add(c["id"])
                asset = self._fetch(c)
                if asset:
                    return asset
        return None

    def _fetch(self, c):
        ext = ".mp4" if c["kind"] == "video" else ".jpg"
        name = hashlib.md5(c["id"].encode()).hexdigest()[:16] + ext
        dest = self.cache / name
        urls = [c["url"], c.get("fallback")]
        if c.get("manifest"):
            urls = _nasa_best_urls(c["manifest"]) + urls
        for url in urls:
            if not url:
                continue
            try:
                _download(url, dest)
                if c["kind"] == "video" and not has_video_stream(dest):
                    dest.unlink(missing_ok=True)
                    continue
                self.credits.add(c["credit"])
                return Asset(path=dest, kind=c["kind"], credit=c["credit"])
            except Exception as e:  # noqa: BLE001
                print(f"[footage] download failed {url[:80]}: {e}")
                dest.unlink(missing_ok=True)
        return None


class FakeFinder:
    """Offline test footage generated by ffmpeg."""
    SOURCES = ["mandelbrot=s=640x640", "life=s=320x320:mold=10:r=30:ratio=0.1:death_color=#000022:life_color=#66ccff",
               "cellauto=s=640x360:rule=110", "gradients=s=640x640:speed=0.02",
               "testsrc2=s=640x360"]

    def __init__(self, kind, niche, cache_dir):
        self.cache = cache_dir
        self.cache.mkdir(parents=True, exist_ok=True)
        self.i = 0
        self.credits = {"Generated test footage"}

    def get(self, query):
        src = self.SOURCES[self.i % len(self.SOURCES)]
        dest = self.cache / f"fake{self.i}.mp4"
        self.i += 1
        if not dest.exists():
            run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", src, "-t", "8",
                 "-pix_fmt", "yuv420p", "-c:v", "libx264", "-preset", "ultrafast", str(dest)])
        return Asset(path=dest, kind="video", credit="test")


def make_finder(kind, niche, cache_dir):
    return (FakeFinder if config.FAKE else FootageFinder)(kind, niche, cache_dir)
