"""Finds free, reusable footage: Pexels videos, Pixabay videos (optional),
NASA public-domain images. Never pulls from YouTube, films or TV."""
import hashlib
import random

import requests

from . import config
from .util import has_video_stream, run

UA = {"User-Agent": "daily-youtube-pipeline/1.0"}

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
        href = links[0].get("href", "")
        # thumbnails are '~thumb.jpg'; '~large.jpg' usually exists and is a good size
        big = href.replace("~thumb.jpg", "~large.jpg").replace("~medium.jpg", "~large.jpg")
        out.append({"id": f"nasa{data.get('nasa_id', href)}", "url": big, "fallback": href,
                    "kind": "image", "credit": "NASA (public domain)"})
    return out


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
        cands = []
        try:
            cands += _pexels_videos(query, self.orientation)
            cands += _pixabay_videos(query)
        except Exception as e:  # noqa: BLE001
            print(f"[footage] search error '{query}': {e}")
        if self.niche == "space" or not cands:
            nasa = _nasa_images(query)
            # For space, mix real NASA imagery with video; elsewhere it's a fallback.
            cands += nasa[:8] if cands else nasa
        random.shuffle(cands)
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
        for url in [c["url"], c.get("fallback")]:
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
