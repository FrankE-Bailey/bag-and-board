"""Cover images, fetched once into data/covers/ and served from there.

An issue's cover comes from its ComicVine URL (any size segment, and the dead cbsistatic host, rewritten to the
size wanted on comicvine.gamespot.com), or, when the catalogue has no URL, from the first page of your own file. A
series' cover is its ComicVine URL, then the cover of its first issue. Failures are
remembered for RETRY_AFTER seconds so a scrolling gallery doesn't refetch them, and two requests for one cover make
one fetch. When a few fetches in a row fail on the network, fetching stops for DOWN_FOR seconds, so a ComicVine
outage can't tie up every server thread. A cover fetched from a URL is cached under a hash of that image's path, so
a new URL (ComicVine's real cover replacing its placeholder) is fetched afresh."""
import datetime
import hashlib
import logging
import os
import re
import tempfile
import threading
import time
import urllib.request

import library

log = logging.getLogger("covers")

SIZES = {"small": "scale_small", "large": "scale_large"}  # 416x640 for grids and cards, 832x1280 for the lightbox
RETRY_AFTER = 600
TIMEOUT = 15  # seconds for a whole fetch, not only for each read
DOWN_AFTER = 3  # network failures in a row before fetching pauses
DOWN_FOR = 60
MAX_BYTES = 20 << 20
USER_AGENT = "bag-and-board/1.0"
_CV = re.compile(r"^https?://(?:comicvine\d*\.cbsistatic\.com|comicvine\.gamespot\.com/a|static\.comicvine\.com)"
                 r"/uploads/[^/]+/(.+)$")
_SAFE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_SIGS = ((b"\xff\xd8\xff", "jpg"), (b"\x89PNG\r\n\x1a\n", "png"), (b"GIF8", "gif"))
TYPES = {"jpg": "image/jpeg", "png": "image/png", "gif": "image/gif", "webp": "image/webp"}


def cv_url(url: str, size: str) -> str:
    """A ComicVine image URL at another size (scale_small, scale_large, original...); other URLs unchanged."""
    m = _CV.match(url or "")
    return "https://comicvine.gamespot.com/a/uploads/%s/%s" % (size, m.group(1)) if m else url


def image_ext(data):
    """The file extension for image bytes, or None if they aren't an image."""
    if not data:
        return None
    for sig, ext in _SIGS:
        if data.startswith(sig):
            return ext
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


def _read_all(r, deadline, clock):
    """Read a response to the end, up to MAX_BYTES, or raise TimeoutError once the clock passes deadline."""
    parts, n = [], 0
    while n < MAX_BYTES:
        if clock() > deadline:
            raise TimeoutError("cover fetch took longer than %d s" % TIMEOUT)
        b = r.read(min(65536, MAX_BYTES - n))
        if not b:
            break
        parts.append(b)
        n += len(b)
    return b"".join(parts)


def _fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        return _read_all(r, time.monotonic() + TIMEOUT, time.monotonic)


def _image_key(url):
    """A short name for the image a URL shows: the same for any host or size of one ComicVine image."""
    m = _CV.match(url)
    return hashlib.sha1((m.group(1) if m else url).encode("utf-8")).hexdigest()[:10]


class _HostDown(Exception):
    """Fetching is paused: the cover isn't remembered as failed, so it's tried again once the pause ends."""


class Covers:
    def __init__(self, cat, cache_dir, fetch=None, read_file=library.cover_image,
                 clock=time.time):
        self.cat = cat
        self.dir = cache_dir
        self.fetch = fetch or _fetch
        self.read_file = read_file
        self.clock = clock
        self._lock = threading.Lock()
        self._locks = {}
        self._failed = {}
        self._fails = 0  # network failures in a row
        self._down_until = 0.0

    # ---------- answers ----------

    def issue(self, comic_id, issue_id, annual, size):
        """The cached cover file of an issue at size "small" or "large", fetched if need be, or None."""
        if size not in SIZES or not (_SAFE.match(str(comic_id)) and _SAFE.match(str(issue_id))):
            return None
        a = 1 if annual in (1, True, "1", "true") else 0
        name = "%s-%d" % (issue_id, a)
        return self._once((size, comic_id, name), lambda: self._issue(comic_id, issue_id, a, size, name))

    def series(self, comic_id):
        if not _SAFE.match(str(comic_id)):
            return None
        return self._once(("series", comic_id), lambda: self._series(comic_id))

    def file(self, key, path, size):
        """The cover of one library file (a variant's own cover), read from the file once and cached, or None."""
        if size not in SIZES or not key or not path:
            return None
        name = hashlib.sha1(str(key).encode("utf-8")).hexdigest()[:20]
        folder = os.path.join(self.dir, "file-key")
        return self._once(("file-key", name), lambda: self._cached(folder, name) or
                          self._store(folder, name, self.read_file(path)))

    # ---------- the work ----------

    def _issue(self, cid, iid, a, size, name):
        url = self.cat.issue_cover_url(cid, iid, a)
        if url:
            folder = os.path.join(self.dir, size, cid)
            key = "%s-%s" % (name, _image_key(url))
            hit = self._cached(folder, key) or self._adopt(folder, name, key)
            return hit or self._store(folder, key, self._get(cv_url(url, SIZES[size])))
        folder = os.path.join(self.dir, "file", cid)
        hit = self._cached(folder, name)
        if hit:
            return hit
        best = self._best_file(cid, iid, a)
        if best:
            return self._store(folder, name, self.read_file(best))
        return None

    def _series(self, cid):
        folder = os.path.join(self.dir, "series")
        url = self.cat.series_cover_url(cid)
        if url:
            key = "%s-%s" % (cid, _image_key(url))
            got = self._cached(folder, key) or self._adopt(folder, cid, key) or \
                self._store(folder, key, self._get(cv_url(url, SIZES["small"])))
            if got:
                return got
        first = next(iter(self._issues(cid)), None)
        if first is None:
            return None
        return self.issue(cid, first["issue_id"], first["annual"], "small")

    def _issues(self, cid):
        return self.cat.gallery(cid, datetime.date.today().isoformat(), True)

    def _best_file(self, cid, iid, a):
        for i in self._issues(cid):
            if i["issue_id"] == iid and (1 if i["annual"] else 0) == a and i.get("best"):
                return i["best"]["path"]
        return None

    def _get(self, url):
        with self._lock:
            if self.clock() < self._down_until:
                raise _HostDown()
        try:
            data = self.fetch(url)
        except Exception as e:  # network trouble of any kind: the page shows a placeholder
            with self._lock:
                self._fails += 1
                if self._fails >= DOWN_AFTER and self.clock() >= self._down_until:
                    self._down_until = self.clock() + DOWN_FOR
                    log.warning("cover fetches failing (%s); pausing them for %d s", e, DOWN_FOR)
            log.info("cover fetch failed: %s (%s)", url, e)
            return None
        with self._lock:
            self._fails = 0
        return data

    # ---------- the cache ----------

    def _once(self, key, work):
        """Run work for key unless it failed lately; callers for the same key wait for the first one's answer."""
        with self._lock:
            lock = self._locks.setdefault(key, threading.Lock())
        with lock:
            t = self._failed.get(key)
            if t is not None and self.clock() - t < RETRY_AFTER:
                return None
            try:
                got = work()
            except _HostDown:
                return None
            if got is None:
                self._failed[key] = self.clock()
            else:
                self._failed.pop(key, None)
            return got

    @staticmethod
    def _cached(folder, name):
        for ext in TYPES:
            p = os.path.join(folder, "%s.%s" % (name, ext))
            if os.path.isfile(p):
                return p
        return None

    @classmethod
    def _adopt(cls, folder, old, new):
        """A cover cached before names carried the image's hash (phase 3's first run): rename it rather than refetch."""
        hit = cls._cached(folder, old)
        if hit is None:
            return None
        final = os.path.join(folder, new + os.path.splitext(hit)[1])
        try:
            os.replace(hit, final)
        except OSError:
            return None
        return final

    @staticmethod
    def _store(folder, name, data):
        ext = image_ext(data)
        if ext is None:
            return None
        os.makedirs(folder, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=folder, prefix=".part-")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
            final = os.path.join(folder, "%s.%s" % (name, ext))
            os.replace(tmp, final)
            return final
        except OSError:
            try:
                os.remove(tmp)
            except OSError:
                pass
            return None
