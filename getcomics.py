"""GetComics (getcomics.org) as a source: its WordPress search, each post's download sections, and direct HTTPS
downloads from its own servers, with Pixeldrain as the last mirror.

GetComics needs no login. Its "/dls/" links are tokens for one file, so they are never logged or shown; the activity
pane names the file. A post whose title holds a range ("#1 - 6") is a pack: one download holding several issues."""
import html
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
import matcher
from easynews import safe_name
from sources import Batch, Hit, Progress, SourceError, folder_key

log = logging.getLogger(__name__)

BASE = "https://getcomics.org"
PIXELDRAIN = "https://pixeldrain.com"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
GAP = 2.0  # seconds between any two requests to GetComics
SEARCH_GAP = 10.0  # seconds between two search pages (Mylar used 15)
MAX_POSTS = 4  # post pages read per search
POST_TTL = 1800  # seconds a read post page is reused
TIMEOUT = 30
UNREACHABLE_PAUSE = 300
RETRIES = 4  # tries per link before the next link
CHUNK = 1 << 20
_MB = 1 << 20
_UNITS = {"KB": 1 << 10, "MB": _MB, "GB": 1 << 30}
_TRADE_WORDS = {"vol", "v", "tpb", "book", "volume"}
_SEED_WORDS = {"digital", "empire"}
LINK_KINDS = (("main", re.compile(r"^download now$", re.I)), ("mirror", re.compile(r"^mirror download$", re.I)),
              ("pixeldrain", re.compile(r"^pixeldrain(?: link)?$", re.I)))


class Post:
    def __init__(self, id, url, title):
        self.id, self.url, self.title = id, url, title


class Section:
    def __init__(self, title, size, links):
        self.title, self.size, self.links = title, size, links  # links: [(kind, url)] in kind order


def _text(s):
    s = html.unescape(re.sub(r"<[^>]+>", "", s))
    return re.sub(r"\s+", " ", s.replace("–", "-").replace("—", "-").replace(" ", " ")).strip()


def parse_search(page: bytes):
    """([Post], empty) for a search results page; SourceError when it holds neither results nor "no results"."""
    t = page.decode("utf-8", "replace")
    posts = []
    for m in re.finditer(r'<article id="post-(\d+)"(.*?)</article>', t, re.S):
        a = re.search(r'<h1 class="post-title"><a href="([^"]+)"[^>]*>(.*?)</a>', m.group(2), re.S)
        if a:
            posts.append(Post(m.group(1), html.unescape(a.group(1)), _text(a.group(2))))
    if posts:
        return posts, False
    if re.search(r'<body[^>]*class="[^"]*\bsearch-no-results\b', t):
        return [], True
    raise SourceError("other", "GetComics' page layout changed — its search results can't be read")


def _size(text):
    m = re.search(r"Size\s*:\s*([\d.,]+)\s*([KMG]B)", text, re.I)
    if not m:
        return 0
    try:
        return int(float(m.group(1).replace(",", ".")) * _UNITS[m.group(2).upper()])
    except ValueError:
        return 0


def parse_post(page: bytes):
    """[Section] for a post page: each header (title, Language, Size) and the download buttons under it."""
    t = page.decode("utf-8", "replace")
    heads = list(re.finditer(r"<strong>((?:(?!</?strong>).)+)</strong>\s*<br\s*/?>\s*<strong>Language\s*:(.*?)</p>",
                             t, re.S))
    out = []
    for n, h in enumerate(heads):
        end = heads[n + 1].start() if n + 1 < len(heads) else len(t)
        body = t[h.end():end]
        stop = re.search(r"support and donation|<h[1-6][ >]", body, re.I)
        body = body[:stop.start()] if stop else body
        found = {}
        for a in re.finditer(r'<a href="([^"]+)" class="aio-[a-z]+" title="([^"]+)"', body):
            title = _text(a.group(2))
            for kind, rx in LINK_KINDS:
                if rx.match(title) and kind not in found:
                    found[kind] = html.unescape(a.group(1))
        links = [(k, found[k]) for k, _ in LINK_KINDS if k in found]
        if links:
            out.append(Section(_text(h.group(1)), _size(_text(h.group(2))), links))
    return out


def query(pattern: str) -> str:
    """The pattern as GetComics' search wants it: zero-padded numbers find nothing there, so they go unpadded."""
    return re.sub(r"(?<![\w.])(#?)0+(\d)", r"\1\2", pattern)


def _words(s):
    return re.findall(r"[a-z0-9]+", s.lower())


def _num(pattern):
    """(series words, issue number) of a pattern; a 4-digit year is no issue number."""
    w = _words(pattern)
    if w and w[-1].isdigit() and not re.fullmatch(r"(?:19[3-9]|20[0-3])\d", w[-1]):
        return w[:-1], str(int(w[-1]))
    return w, None


def prefilter(pattern: str, title: str) -> bool:
    """Whether a post's title could be what the pattern looks for, so only those posts are read."""
    words, num = _num(pattern)
    title = _text(title)
    if num is not None and not (set(words) & _TRADE_WORDS):
        want = matcher.normalise_series(" ".join(words))
        p = matcher.parse_filename(title + ".cbz")
        if p is not None and p.issue == matcher.normalise_issue(num) and matcher.normalise_series(p.series) == want:
            return True
        pk = matcher.parse_pack(title)
        return pk is not None and matcher.normalise_series(pk.series) == want and pk.first <= int(num) <= pk.last
    tw = _words(title)
    if not all(w in tw for w in words if not w.isdigit() and w not in _SEED_WORDS and w not in _TRADE_WORDS):
        return False
    return num is None or any(x.isdigit() and int(x) == int(num) for x in tw)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **kw):
        return None


_NO_FOLLOW = urllib.request.build_opener(_NoRedirect)


def _urllib_http(method, url, headers, follow=True):
    req = urllib.request.Request(url, headers=headers, method=method)
    opener = urllib.request.urlopen if follow else _NO_FOLLOW.open
    try:
        with opener(req, timeout=TIMEOUT) as r:
            return r.status, dict(r.headers), r.read() if method != "HEAD" else b""
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers or {}), b""


def _urllib_open(url, headers):
    return urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=TIMEOUT)


def _header(headers, name):
    return next((v for k, v in (headers or {}).items() if k.lower() == name.lower()), None)


class GetComicsSource:
    name = "getcomics"

    def __init__(self, parallel=2, http=None, opener=None, sleep=time.sleep, clock=time.monotonic, feed=None):
        self.http = http or _urllib_http
        self.opener = opener or _urllib_open
        self.sleep, self.clock = sleep, clock
        self.feed = feed or activity.FEED
        self.parallel = max(1, int(parallel or 1))
        self.next_any = self.next_search = None
        self.last = "ok"  # ok | blocked | layout changed | unreachable
        self.down_until = None
        self.posts = {}  # post url -> (read at, [Section])
        self.series = {}  # series-name search url -> (read at, [Post])
        self.pace = threading.Lock()
        self.lock = threading.Lock()
        self.jobs = queue.Queue()
        self.state = {}
        self.workers = []

    # --- requests ------------------------------------------------------------
    def _wait(self, cancelled, search=False):
        with self.pace:
            while not cancelled():
                due = max([t for t in (self.next_any, self.next_search if search else None) if t is not None] or [0])
                left = due - self.clock()
                if left <= 0:
                    break
                self.sleep(min(left, 1.0))
            self.next_any = self.clock() + GAP
            if search:
                self.next_search = self.clock() + SEARCH_GAP

    def _get(self, method, url, cancelled, search=False, follow=True):
        self._wait(cancelled, search)
        try:
            status, headers, body = self.http(method, url, {"User-Agent": UA, "Referer": BASE + "/"}, follow)
        except Exception as e:  # noqa: BLE001 - urllib/socket errors
            self.last, self.down_until = "unreachable", self.clock() + UNREACHABLE_PAUSE
            raise SourceError("unreachable", "GetComics didn't answer (%s)" % type(e).__name__) from None
        if status in (403, 429, 503):
            self.last = "blocked"
            raise SourceError("limited", "GetComics refused the request (HTTP %d) — it is behind a Cloudflare check "
                                         "right now; try again later" % status)
        return status, headers, body

    def _page(self, url, cancelled, search=False):
        status, _, body = self._get("GET", url, cancelled, search)
        if status != 200:
            self.last = "unreachable"
            raise SourceError("unreachable", "GetComics answered HTTP %d" % status)
        return body

    # --- search --------------------------------------------------------------
    def search(self, pattern, limit, cancelled):
        if cancelled():
            return None
        if self.down_until is not None and self.clock() < self.down_until:
            raise SourceError("unreachable", "GetComics didn't answer a moment ago — skipped for %d more min"
                              % max(1, round((self.down_until - self.clock()) / 60)))
        q = urllib.parse.urlencode({"s": query(pattern)})
        posts = []
        for n in range(1, 3 if limit > 200 else 2):
            url = "%s/?%s" % (BASE, q) if n == 1 else "%s/page/%d/?%s" % (BASE, n, q)
            body = self._page(url, cancelled, search=True)
            if cancelled():
                return None
            try:
                got, empty = parse_search(body)
            except SourceError:
                self.last = "layout changed"
                raise
            posts += got
            if empty or not got:
                break
        words, num = _num(pattern)
        if num is not None and not (set(words) & _TRADE_WORDS) and words:
            # every word must be in a title, so a pack ("#1 - 6") is only found by the series name alone
            seen = {p.url for p in posts}
            try:
                extra = self._series_posts(re.sub(r"\s*#?\d+$", "", query(pattern)).strip(), cancelled)
            except SourceError as e:  # the issue's own search stands; only packs are missed
                log.info("GetComics series search skipped: %s", e)
                extra = []
            posts += [p for p in extra if p.url not in seen and matcher.parse_pack(p.title)]
            if cancelled():
                return None
        self.last, self.down_until = "ok", None
        hits = []
        for post in [p for p in posts if prefilter(pattern, p.title)][:MAX_POSTS]:
            if cancelled():
                return None
            hits += self._post_hits(post, cancelled)
        return Batch(None, hits)

    def _series_posts(self, name, cancelled):
        """A search for the series name alone, read once per POST_TTL."""
        url = "%s/?%s" % (BASE, urllib.parse.urlencode({"s": name}))
        got = self.series.get(url)
        if got and self.clock() - got[0] < POST_TTL:
            return got[1]
        posts, _ = parse_search(self._page(url, cancelled, search=True))
        self.series[url] = (self.clock(), posts)
        return posts

    def _sections(self, post, cancelled):
        got = self.posts.get(post.url)
        if got and self.clock() - got[0] < POST_TTL:
            return got[1]
        secs = parse_post(self._page(post.url, cancelled))
        self.posts[post.url] = (self.clock(), secs)
        return secs

    def _location(self, url, cancelled):
        status, headers, _ = self._get("HEAD", url, cancelled, follow=False)
        loc = _header(headers, "Location") if status in (301, 302, 303, 307, 308) else None
        return loc

    def _pixeldrain_id(self, url, cancelled):
        loc = self._location(url, cancelled) or ""
        m = re.match(r"https://pixeldrain\.com/(?:u|api/file)/([A-Za-z0-9]+)", loc)
        return m.group(1) if m else None

    def _post_hits(self, post, cancelled):
        out = []
        for n, sec in enumerate(self._sections(post, cancelled)):
            name, size = None, sec.size
            links = dict(sec.links)
            direct = links.get("main") or links.get("mirror")
            if direct:
                loc = self._location(direct, cancelled)
                if loc:
                    name = urllib.parse.unquote(urllib.parse.urlsplit(loc).path.rsplit("/", 1)[-1])
            if not name and links.get("pixeldrain"):
                pid = self._pixeldrain_id(links["pixeldrain"], cancelled)
                if pid:
                    status, _, body = self._get("GET", "%s/api/file/%s/info" % (PIXELDRAIN, pid), cancelled)
                    try:
                        info = json.loads(body.decode("utf-8", "replace")) if status == 200 else {}
                    except ValueError:
                        info = {}
                    name = str(info.get("name") or "") or None
                    size = int(info.get("size") or 0) or size
            if not name:
                continue
            name = safe_name(name)
            pk = matcher.parse_pack(name) or matcher.parse_pack(sec.title) or matcher.parse_pack(post.title)
            key = "%s-%d" % (post.id, n)
            out.append(Hit("getcomics", key, name, size, key=key, link=sec.links[0][1], mirrors=tuple(sec.links),
                           pack=(pk.first, pk.last) if pk else None))
        return out

    def release(self, handle):
        pass

    def status(self):
        if self.last == "unreachable" and self.down_until is not None and self.clock() >= self.down_until:
            return "ok"
        return self.last

    # --- downloads -------------------------------------------------------------
    def download(self, hit, target_dir):
        key = folder_key(target_dir)
        with self.lock:
            self.state[key] = Progress("queued", 0.0)
            while len(self.workers) < self.parallel:
                t = threading.Thread(target=self._work, daemon=True, name="getcomics-dl-%d" % len(self.workers))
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
                log.exception("GetComics download crashed")
                self._set(key, "failed", 0.0, "Download failed: %s" % type(e).__name__)

    def _url(self, kind, link):
        if kind != "pixeldrain":
            return link
        pid = self._pixeldrain_id(link, lambda: False)
        if not pid:
            raise SourceError("other", "Pixeldrain's link didn't lead to a file")
        return "%s/api/file/%s?download" % (PIXELDRAIN, pid)

    def _fetch(self, hit, folder, key):
        name = safe_name(hit.name)
        final = os.path.abspath(os.path.join(folder, name))
        if os.path.commonpath([final, os.path.abspath(folder)]) != os.path.abspath(folder):
            return self._set(key, "failed", 0.0, "Unsafe file name: %s" % name)
        if os.path.exists(final):
            return self._set(key, "failed", 0.0, "%s is already in the staging folder" % name)
        part = final + ".part"
        why = "no answer"
        for kind, link in (hit.mirrors or (("main", hit.link),)):
            if os.path.exists(part):
                os.remove(part)  # another server: never join two servers' bytes
            try:
                url = self._url(kind, link)
            except SourceError as e:
                why = "%s: %s" % (kind, e)
                continue
            for attempt in range(RETRIES):
                if attempt:
                    self.sleep(min(2 ** attempt, 30))
                try:
                    done = self._attempt(url, part, key)
                except SourceError as e:
                    why = "%s: %s" % (kind, e)
                    break  # the server said no: the next link
                except (OSError, http.client.HTTPException) as e:
                    why = "%s: connection lost (%s)" % (kind, type(e).__name__)
                    continue
                if done:
                    if os.path.exists(final):
                        return self._set(key, "failed", 0.0, "%s is already in the staging folder" % name)
                    os.replace(part, final)
                    self.feed.add("download", "GetComics: downloaded %s (%s)" % (name, kind))
                    return self._set(key, "finished", 1.0)
                why = "%s: the download ended early" % kind
        if os.path.exists(part):
            os.remove(part)
        self._set(key, "failed", 0.0, "Gave up on every GetComics link: %s" % why)

    def _attempt(self, url, part, key):
        """One request: True once the .part holds the whole file, False if the stream ended short."""
        have = os.path.getsize(part) if os.path.exists(part) else 0
        headers = {"User-Agent": UA, "Referer": BASE + "/"}
        if have:
            headers["Range"] = "bytes=%d-" % have
        try:
            r = self.opener(url, headers)
        except urllib.error.HTTPError as e:
            if e.code == 416 and have:
                os.remove(part)
            raise SourceError("other", "HTTP %d" % e.code) from None
        with r:
            status = getattr(r, "status", 200)
            if status >= 400:
                raise SourceError("other", "HTTP %d" % status)
            if have and status != 206:
                have = 0
            length = _header(r.headers, "Content-Length")
            total = have + int(length) if length and str(length).isdigit() else None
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
