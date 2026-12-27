"""Easynews as a source: its global search over HTTPS, and plain HTTPS downloads that resume.

The login goes in one Authorization header built here; it is never put in a URL, a log line, an error or the
activity pane."""
import base64
import http.client
import json
import logging
import os
import queue
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

import activity
from sources import Batch, Hit, Progress, SourceError, folder_key

log = logging.getLogger(__name__)

SEARCH_URL = "https://members.easynews.com/2.0/search/solr-search/advanced"
DOWNLOAD_BASE = "https://members.easynews.com"
GAP = 3.0  # seconds between requests
PER_PAGE = 250
PAGES = 2
TIMEOUT = 30
UNREACHABLE_PAUSE = 300  # after Easynews fails to answer, searches skip it this long instead of waiting out timeouts
RETRIES = 5  # tries per download before it fails
CHUNK = 1 << 20
EXTENSIONS = (".cbr", ".cbz", ".cb7", ".pdf")
_UNSAFE = re.compile(r'[\\/:*?"<>|\x00-\x1f]')
_RESERVED = {"CON", "PRN", "AUX", "NUL"} | {"COM%d" % n for n in range(1, 10)} | {"LPT%d" % n for n in range(1, 10)}


def safe_name(name: str) -> str:
    """A file name that stays one file name on Windows: separators and :*?"<>| become _, no leading dots,
    no trailing dots or spaces, never a reserved device name."""
    out = _UNSAFE.sub("_", name or "").lstrip(".").rstrip(". ")
    stem = out.split(".", 1)[0].strip().upper()
    if not out or stem in _RESERVED:
        out = "_" + out
    return out


def _urllib_http(url, headers):
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            return r.status, dict(r.headers), r.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers or {}), b""


class EasynewsSource:
    name = "easynews"

    def __init__(self, user, password, staging_parallel=2, http=None, sleep=time.sleep, clock=time.monotonic,
                 feed=None):
        self.configured = bool(user and password)
        # built once; never logged
        self._auth = "Basic " + base64.b64encode(("%s:%s" % (user or "", password or "")).encode()).decode()
        self.http = http or _urllib_http
        self.sleep, self.clock = sleep, clock
        self.feed = feed or activity.FEED
        self.parallel = max(1, int(staging_parallel or 1))
        self.next_allowed = None
        self.last = "ok"  # what the last answer said: ok | auth failed | unreachable
        self.down_until = None
        self.lock = threading.Lock()
        self.jobs = queue.Queue()
        self.state = {}  # folder_key(target_dir) -> Progress
        self.workers = []

    # --- search ------------------------------------------------------------
    def _wait(self, cancelled):
        while self.next_allowed is not None and not cancelled():
            left = self.next_allowed - self.clock()
            if left <= 0:
                break
            self.sleep(min(left, 1.0))
        self.next_allowed = self.clock() + GAP

    def _get(self, url):
        try:
            return self._get_once(url)
        except SourceError as e:
            if e.kind == "unreachable":
                self.down_until = self.clock() + UNREACHABLE_PAUSE
            raise

    def _get_once(self, url):
        try:
            status, _, body = self.http(url, {"Authorization": self._auth, "Accept": "application/json"})
        except Exception as e:  # noqa: BLE001 - urllib/socket errors; their text never holds the login
            self.last = "unreachable"
            raise SourceError("unreachable", "Easynews didn't answer (%s)" % type(e).__name__) from None
        if status in (401, 403):
            self.last = "auth failed"
            raise SourceError("auth", "Easynews refused the login — check the username and password in Settings")
        if status != 200:
            self.last = "unreachable"
            raise SourceError("unreachable", "Easynews answered HTTP %d" % status)
        try:
            out = json.loads(body.decode("utf-8", "replace"))
            if not isinstance(out, dict):
                raise ValueError
        except ValueError:
            self.last = "unreachable"
            raise SourceError("unreachable", "Easynews sent something that isn't a search answer") from None
        self.last, self.down_until = "ok", None
        return out

    def _hits(self, reply):
        farm, port = str(reply.get("dlFarm") or ""), str(reply.get("dlPort") or "")
        sid = str(reply.get("sid") or "")
        out = []
        for n, d in enumerate(reply.get("data") or []):
            if not isinstance(d, dict) or d.get("passwd") or d.get("virus"):
                continue
            h, ext, name = str(d.get("0") or ""), str(d.get("2") or "").lower(), str(d.get("10") or "")
            if not re.fullmatch(r"[0-9A-Za-z]+", h) or not name or ext not in EXTENSIONS:
                continue
            try:
                size = int(d.get("rawSize") or 0)
            except (TypeError, ValueError):
                size = 0
            fname = safe_name(name + ext)
            # the site's own link shape: /dl/farm/port/hash.ext/name, signed with the search's sid and the item's sig
            link = "%s/dl/%s/%s/%s%s/%s" % (DOWNLOAD_BASE, urllib.parse.quote(farm, safe=""),
                                            urllib.parse.quote(port, safe=""), h, ext, urllib.parse.quote(fname))
            if sid and d.get("sig"):
                link += "?" + urllib.parse.urlencode({"sid": "%s:%d" % (sid, n), "sig": str(d["sig"])})
            out.append(Hit("easynews", h, fname, size, key=h, link=link))
        return out

    def search(self, pattern, limit, cancelled):
        if not self.configured:
            raise SourceError("auth", "Easynews has no username or password — add them in Settings")
        if self.down_until is not None and self.clock() < self.down_until:
            raise SourceError("unreachable", "Easynews didn't answer a moment ago — skipped for %d more min"
                              % max(1, round((self.down_until - self.clock()) / 60)))
        hits, seen = [], 0
        for page in range(1, PAGES + 1):
            self._wait(cancelled)
            if cancelled():
                return None
            q = urllib.parse.urlencode({"gps": pattern, "fex": "cbr,cbz,cb7,pdf", "pby": PER_PAGE, "pno": page,
                                        "s1": "dsize", "s1d": "-", "spamf": 1, "st": "adv", "sb": 1})
            t0 = self.clock()
            reply = self._get(SEARCH_URL + "?" + q)
            items = reply.get("data") or []
            log.info("Easynews search page %d: %d results in %.1f s", page, len(items), self.clock() - t0)
            seen += len(items)
            hits += self._hits(reply)
            if len(items) < PER_PAGE or seen >= limit:
                break
        return Batch(None, hits)

    def release(self, handle):
        pass

    def status(self):
        return "not configured" if not self.configured else self.last

    # --- downloads -----------------------------------------------------------
    def download(self, hit, target_dir):
        """Queue the hit for download into target_dir; returns at once. At most `parallel` run together."""
        key = folder_key(target_dir)
        with self.lock:
            self.state[key] = Progress("queued", 0.0)
            while len(self.workers) < self.parallel:
                t = threading.Thread(target=self._work, daemon=True, name="easynews-dl-%d" % len(self.workers))
                self.workers.append(t)
                t.start()
        self.jobs.put((hit, target_dir.rstrip("\\/") or target_dir, key))

    def progress(self):
        with self.lock:
            return dict(self.state)

    def busy(self):
        with self.lock:
            return any(p.state in ("queued", "downloading") for p in self.state.values())

    def _set(self, key, state, progress, error=None):
        with self.lock:
            self.state[key] = Progress(state, progress, error)

    def _work(self):
        while True:
            hit, folder, key = self.jobs.get()
            try:
                self._fetch(hit, folder, key)
            except Exception as e:  # noqa: BLE001 - keep the worker alive
                log.exception("Easynews download crashed")
                self._set(key, "failed", 0.0, "Download failed: %s" % type(e).__name__)

    def _fetch(self, hit, folder, key):
        name = safe_name(hit.name)
        final = os.path.abspath(os.path.join(folder, name))
        if os.path.commonpath([final, os.path.abspath(folder)]) != os.path.abspath(folder):
            return self._set(key, "failed", 0.0, "Unsafe file name: %s" % name)
        if os.path.exists(final):
            return self._set(key, "failed", 0.0, "%s is already in the staging folder" % name)
        part = final + ".part"
        why = "no answer"
        for attempt in range(RETRIES):
            if attempt:
                self.sleep(min(2 ** attempt, 30))
            try:
                done = self._attempt(hit, part, key)
            except SourceError as e:
                if e.kind == "auth":
                    return self._set(key, "failed", 0.0, str(e))
                why = str(e)
                continue
            except (OSError, http.client.HTTPException) as e:
                why = "connection lost (%s)" % type(e).__name__
                continue
            if done:
                if os.path.exists(final):
                    return self._set(key, "failed", 0.0, "%s is already in the staging folder" % name)
                os.replace(part, final)
                self.feed.add("download", "Easynews: downloaded %s" % name)
                return self._set(key, "finished", 1.0)
            why = "the download ended early"
        self._set(key, "failed", self.progress().get(key, Progress("failed", 0.0)).progress,
                  "Gave up after %d tries: %s" % (RETRIES, why))

    def _attempt(self, hit, part, key):
        """One request: True once the .part holds the whole file, False if the stream ended short."""
        have = os.path.getsize(part) if os.path.exists(part) else 0
        headers = {"Authorization": self._auth}
        if have:
            headers["Range"] = "bytes=%d-" % have
        req = urllib.request.Request(hit.link, headers=headers)
        try:
            r = urllib.request.urlopen(req, timeout=TIMEOUT)
        except urllib.error.HTTPError as e:
            if e.code in (401, 403):
                raise SourceError("auth", "Easynews refused the login — check the username and password in Settings") from None
            if e.code == 416 and have:  # asked past the end: start over rather than guess the .part is whole
                os.remove(part)
            raise SourceError("other", "Easynews answered HTTP %d" % e.code) from None
        with r:
            if have and r.status != 206:  # the range was ignored: the body is the whole file
                have = 0
            length = r.headers.get("Content-Length")
            total = have + int(length) if length and length.isdigit() else None
            self._set(key, "downloading", have / total if total else 0.0)
            with open(part, "ab" if have else "wb") as f:
                while True:
                    chunk = r.read(CHUNK)
                    if not chunk:
                        break
                    f.write(chunk)
                    have += len(chunk)
                    self._set(key, "downloading", min(have / total, 0.99) if total else 0.0)
        return total is None or have >= total
