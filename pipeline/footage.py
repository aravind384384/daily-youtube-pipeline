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
import time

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
    "animals": ["wildlife", "animal close up", "savanna animals", "coral reef fish", "forest animal"],
    "insects": ["insect macro", "beetle", "butterfly", "ant colony", "bee flower"],
    "earth": ["volcano eruption", "mountains aerial", "ocean waves", "storm clouds",
              "desert dunes", "canyon"],
    "birds": ["bird flying", "bird close up", "flock of birds", "bird nest", "parrot"],
}


class Asset(dict):
    """{'path': Path, 'kind': 'video'|'image', 'credit': str}"""


_last_wiki = [0.0]


def _download(url, dest):
    if dest.exists() and dest.stat().st_size > 10_000:
        return dest
    polite = "wikimedia.org" in url
    for attempt in range(4):
        if polite:  # Wikimedia asks bots to go slowly
            wait = 1.5 - (time.time() - _last_wiki[0])
            if wait > 0:
                time.sleep(wait)
            _last_wiki[0] = time.time()
        with requests.get(url, headers=UA, stream=True, timeout=120) as r:
            if r.status_code == 429 and attempt < 3:
                time.sleep(5 * (attempt + 1))
                continue
            r.raise_for_status()
            with open(dest, "wb") as f:
                for chunk in r.iter_content(1 << 16):
                    f.write(chunk)
        return dest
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
                        "text": v.get("url", "").rstrip("/").rsplit("/", 1)[-1].replace("-", " "),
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
                        "text": h.get("tags", ""),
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
                    "kind": "image", "credit": "NASA (public domain)",
                    "text": " ".join([str(data.get("title", ""))] + [str(k) for k in data.get("keywords", [])])})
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
             "credit": f"{h.get('user', 'Pixabay')} (Pixabay)", "text": h.get("tags", "")}
            for h in r.json().get("hits", []) if h.get("largeImageURL")]


# Only licenses that allow reuse in a video with a credit line. CC BY-SA is skipped
# because share-alike could require licensing the whole video the same way.
OK_LICENSES = re.compile(r"^(public domain|pd\b|cc0|cc by [0-9.]+$)", re.I)


def _wikimedia_images(query):
    try:
        r = requests.get("https://commons.wikimedia.org/w/api.php", headers=UA, timeout=30, params={
            "action": "query", "format": "json", "generator": "search",
            "gsrsearch": f"filetype:bitmap {query}", "gsrnamespace": 6, "gsrlimit": 25,
            "prop": "imageinfo", "iiprop": "url|size|extmetadata|mime", "iiurlwidth": 1280,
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
                    "credit": f"{artist} / Wikimedia Commons ({lic})",
                    "text": str(pg.get("title", "")) + " " + re.sub(
                        r"<[^>]+>", " ", (meta.get("ImageDescription") or {}).get("value", ""))[:300]})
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


STOP = set("""a an the of in on at to and or with for from by is are was were be this that
these those it its into over under near up down very big small huge giant view close closeup
shot footage video image photo picture background slow motion 4k hd""".split())


def _words(text):
    out = set()
    for w in re.findall(r"[a-z0-9]+", text.lower()):
        if w in STOP or len(w) < 3:
            continue
        out.add(w[:-1] if w.endswith("s") and len(w) > 4 else w)
    return out


# Stock results with these tags are fantasy/cartoon/AI art, which look fake and
# rarely match a factual narration.
REJECT_TAGS = ("ai generated", "ai-generated", "fantasy", "cartoon", "anime", "illustration",
               "monster", "toy", "kids", "children", "drawing", "clipart", "clip art",
               "3d render", "sprite", "video game", "meme")


def _rank(query, cands):
    """Keep only results whose tags/title match the query well, best first.
    1-2 word queries must match every word; longer ones all but one."""
    q = _words(query)
    if not q:
        return cands
    need = len(q) if len(q) <= 2 else len(q) - 1
    scored = []
    for c in cands:
        text = c.get("text", "").lower()
        if any(t in text for t in REJECT_TAGS):
            continue
        hits = len(q & _words(text))
        if hits >= need:
            scored.append((hits + random.random() * 0.5, c))
    scored.sort(key=lambda x: -x[0])
    return [c for _, c in scored]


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

    def _search(self, query, prefer_images):
        """All candidates for one query, most relevant first. Irrelevant results
        (no shared keyword with the query) are thrown away."""
        key = (query, prefer_images)
        if key in self._search_cache:
            return self._search_cache[key]
        videos, images = [], []
        for name, fn in (("pexels", lambda: _pexels_videos(query, self.orientation)),
                         ("pixabay", lambda: _pixabay_videos(query))):
            try:
                videos += fn()
            except Exception as e:  # noqa: BLE001
                print(f"[footage] {name} search error '{query}': {e}")
        if self.niche == "space" or prefer_images or len(videos) < 4:
            images += _nasa_images(query)[:12]
        if prefer_images or len(videos) < 4:
            images += _wikimedia_images(query)[:10]
            try:
                images += _pixabay_images(query)[:8]
            except Exception as e:  # noqa: BLE001
                print(f"[footage] pixabay images error: {e}")
        videos = _rank(query, videos)
        images = _rank(query, images)
        if prefer_images:
            # Named things (Saturn, T. rex, Hubble...) look right in real photos.
            cands = images + videos
        else:
            # Mostly video, with a matching still roughly every third shot.
            cands = []
            while videos or images:
                for _ in range(2):
                    if videos:
                        cands.append(videos.pop(0))
                if images:
                    cands.append(images.pop(0))
        self._search_cache[key] = cands
        return cands

    def get(self, queries, specific=False):
        """Best unused clip for a segment. `queries` go from most specific to most
        general. Returns None if nothing relevant exists (the caller then keeps
        showing the previous clip instead of cutting to something unrelated)."""
        if isinstance(queries, str):
            queries = [queries]
        for i, q in enumerate([q for q in queries if q]):
            for c in self._search(q, prefer_images=specific and i == 0):
                if c["id"] in self.used:
                    continue
                self.used.add(c["id"])
                asset = self._fetch(c)
                if asset:
                    print(f"[footage] '{q}' -> {c['kind']}: {c.get('text', '')[:70]}")
                    return asset
        return None

    def fallback(self):
        """Only used if the very first shot of a video finds nothing at all."""
        pool = NICHE_FALLBACK.get(self.niche, [self.niche])
        for q in random.sample(pool, k=min(3, len(pool))):
            a = self.get([q])
            if a:
                return a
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

    def fallback(self):
        return self.get("x")

    def get(self, query, specific=False):
        src = self.SOURCES[self.i % len(self.SOURCES)]
        dest = self.cache / f"fake{self.i}.mp4"
        self.i += 1
        if not dest.exists():
            run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", src, "-t", "8",
                 "-pix_fmt", "yuv420p", "-c:v", "libx264", "-preset", "ultrafast", str(dest)])
        return Asset(path=dest, kind="video", credit="test")


def make_finder(kind, niche, cache_dir):
    return (FakeFinder if config.FAKE else FootageFinder)(kind, niche, cache_dir)
