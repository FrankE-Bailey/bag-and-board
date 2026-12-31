"""Torrents as a source: Torznab indexers (Prowlarr or Jackett) to search, qBittorrent to download.

qBittorrent keeps the torrent in its own folder, in a category of its own, and seeds it by its own rules. Once it is
complete the comic files are copied into staging; the torrent's data is never moved, changed or deleted here. Each one
is found again (after a restart too) by a tag naming its staging folder, taken off once its files are copied.

Indexer keys, the qBittorrent login and download links never appear in anything said here."""
import json
import logging
import os
import re
import shutil
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

import activity
import agent
import filetypes
import matcher
import packs
from newznab import NewznabSearch, redact
from sources import Batch, Hit, Progress, SourceError, folder_key

log = logging.getLogger(__name__)

TIMEOUT = 15
TAG = "bagandboard-"
APPEAR = 180  # seconds a torrent may take to show up in qBittorrent, which fetches the link by itself
_ATTR = "{http://torznab.com/schemas/2015/feed}attr"
SEEDING = ("uploading", "pausedUP", "stoppedUP", "queuedUP", "stalledUP", "forcedUP")
WAITING = ("queuedDL", "pausedDL", "stoppedDL", "checkingDL", "checkingResumeData", "allocating")
FOLLOWED = set()  # staging folders followed now, so a source rebuilt by a settings change never takes them twice


def _int(v) -> int:
    try:
        return int(v or 0)
    except ValueError:
        return 0


class TorznabSearch(NewznabSearch):
    """Newznab's search over a Torznab feed. A torrent nobody is seeding is left out: it can't be downloaded."""
    label, none = "Torrents", "No torrent indexer is enabled — add one in Settings"

    def __init__(self, indexers, **kw):
        super().__init__(indexers, **kw)
        for i in self.indexers:  # Prowlarr and Jackett show the address with /api at its end, which is added here
            i.url = re.sub(r"/api/?$", "", i.url.rstrip("/"))

    def _hit(self, ix, item):
        title = (item.findtext("title") or "").strip()
        attrs = {a.get("name"): a.get("value") or "" for a in item.iter(_ATTR)}
        enc = item.find("enclosure")
        links = [enc.get("url", "") if enc is not None else "", (item.findtext("link") or "").strip(), attrs.get("magneturl", "")]
        link = next((u for u in links if u.startswith(("http://", "https://", "magnet:"))), "")
        guid = (item.findtext("guid") or "").strip() or attrs.get("infohash", "")
        if not title or not guid or not link or filetypes.refused(title):
            return None
        if attrs.get("seeders") == "0":
            return None
        size = (_int(enc.get("length")) if enc is not None else 0) or _int(item.findtext("size")) or _int(attrs.get("size"))
        key = attrs.get("infohash", "").lower()
        if not key:
            m = re.search(r"btih:([0-9a-fA-F]{40})", link)
            key = m.group(1).lower() if m else redact(guid, self.keys)
        title = redact(title, self.keys)
        # a comic's file name with a range is one book; a torrent named without one is a folder of issues
        book = title.rpartition(".")[2].lower() in matcher.EXTENSIONS
        pk = None if book else matcher.parse_pack(title)
        return Hit("torrents", "%s|%s" % (ix.name, redact(guid, self.keys)), title, size, sources=_int(attrs.get("seeders")),
                   key=key, link=link, pack=(pk.first, pk.last) if pk else None)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):  # the login is only ever sent to the address in Settings
        return None


def _urllib_http(method, url, headers, data):
    req = agent.request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.build_opener(_NoRedirect).open(req, timeout=TIMEOUT) as r:
            return r.status, dict(r.headers), r.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers or {}), e.read() if e.fp else b""


class Qbit:
    """qBittorrent's Web API. A refused login isn't tried again until the settings change: it bans an address after a few."""

    def __init__(self, url, user="", password="", category="", http=None):
        self.url, self.user, self.password = (url or "").rstrip("/"), user or "", password or ""
        self.category, self.http = category or "", http or _urllib_http
        self.cookie, self.refused = None, None
        self.lock = threading.Lock()

    def _send(self, method, path, params):
        headers = {"Referer": self.url, "Origin": self.url}
        if self.cookie:
            headers["Cookie"] = self.cookie
        url, data = self.url + "/api/v2/" + path, None
        if method == "POST":
            data = urllib.parse.urlencode(params).encode()
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        elif params:
            url += "?" + urllib.parse.urlencode(params)
        try:
            return self.http(method, url, headers, data)
        except Exception as e:  # noqa: BLE001 - its text may hold a link, so only its type is said
            raise SourceError("unreachable", "qBittorrent didn't answer (%s)" % type(e).__name__) from None

    def _login(self):
        self.cookie = None
        status, headers, body = self._send("POST", "auth/login", {"username": self.user, "password": self.password})
        if status == 403:
            why = "qBittorrent has blocked this address after too many wrong logins"
        elif status == 401 or body.strip() == b"Fails.":
            why = "qBittorrent refused the login"
        elif status not in (200, 204):
            raise SourceError("unreachable", "qBittorrent answered HTTP %d to the login" % status)
        else:
            self.cookie = next((v for k, v in headers.items() if k.lower() == "set-cookie"), "").partition(";")[0] or None
            return
        self.refused = why + " — check it in Settings"
        raise SourceError("auth", self.refused)

    def _call(self, method, path, **params):
        if not self.url:
            raise SourceError("other", "qBittorrent's address isn't set")
        with self.lock:
            if self.refused:
                raise SourceError("auth", self.refused)
            if self.user and not self.cookie:
                self._login()
            status, _, body = self._send(method, path, params)
            if status in (401, 403):
                if not self.user:
                    raise SourceError("auth", "qBittorrent asks for a login — add it in Settings")
                self._login()  # the session ended
                status, _, body = self._send(method, path, params)
        return status, body.decode("utf-8", "replace")

    def _ok(self, method, path, **params):
        status, body = self._call(method, path, **params)
        if status not in (200, 202, 204):
            raise SourceError("auth" if status in (401, 403) else "unreachable", "qBittorrent answered HTTP %d" % status)
        return body

    def _json(self, path, **params):
        try:
            out = json.loads(self._ok("GET", path, **params))
        except ValueError:
            out = None
        if not isinstance(out, list):
            raise SourceError("unreachable", "qBittorrent sent something that isn't an API answer")
        return [x for x in out if isinstance(x, dict)]

    def version(self) -> str:
        return self._ok("GET", "app/version").strip()

    def info(self, **which) -> list:
        return self._json("torrents/info", **which)

    def files(self, h) -> list:
        return self._json("torrents/files", hash=h)

    def add(self, link, tag):
        params = {"urls": link, "tags": tag}
        if self.category:
            params["category"] = self.category
        status, body = self._call("POST", "torrents/add", **params)
        if status == 409 or body.strip() == "Fails.":
            raise SourceError("other", "qBittorrent didn't take the torrent: it may have it already, or the link is dead")
        if status == 415:
            raise SourceError("other", "qBittorrent says the torrent file isn't valid")
        if status not in (200, 202, 204):
            raise SourceError("other", "qBittorrent answered HTTP %d" % status)

    def tag(self, h, tag):
        self._ok("POST", "torrents/addTags", hashes=h, tags=tag)

    def untag(self, h, tag):
        if h and tag:  # an empty list would take every tag off
            self._ok("POST", "torrents/removeTags", hashes=h, tags=tag)


def _tags(t) -> list:
    return [x.strip() for x in str(t.get("tags") or "").split(",") if x.strip()]


class TorrentSource:
    name = "torrents"

    def __init__(self, search: TorznabSearch, qbit: Qbit, auto=False, feed=None, staging=None, clock=time.monotonic,
                 threaded=True):
        self.searcher, self.qbit = search, qbit
        self.auto_ok = bool(auto)  # whether automatic search may use it
        self.feed = feed or activity.FEED
        self.staging, self.adopted = staging, staging is None
        self.clock, self.threaded = clock, threaded
        self.jobs = {}  # staging folder -> {tag, hash, since}
        self.state = {}  # staging folder -> its final Progress, or how the copy is doing
        self.lock = threading.RLock()

    # --- searching
    def search(self, pattern, limit, cancelled):
        hits = self.searcher.search(pattern, limit, cancelled)
        return None if hits is None else Batch(None, hits)

    def release(self, handle):
        pass

    def ready(self):
        self.qbit.version()

    def status(self):
        try:
            self.qbit.version()
        except SourceError as e:
            return "auth failed" if e.kind == "auth" else "unreachable"
        return self.searcher.status()

    def statuses(self):
        return self.searcher.statuses()

    # --- downloading
    def busy(self):
        with self.lock:
            return any(self.state.get(f) is None or self.state[f].state == "downloading" for f in self.jobs)

    def download(self, hit, target_dir):
        folder = target_dir.rstrip("\\/")
        tag = TAG + os.path.basename(folder)
        h = hit.key if re.fullmatch(r"[0-9a-f]{40}", hit.key or "") else None
        there = self.qbit.info(hashes=h) if h else []
        if there:  # qBittorrent has it already: only followed
            self.qbit.tag(h, tag)
        else:
            self.qbit.add(hit.link, tag)
        with self.lock:
            self.jobs[folder] = {"tag": tag, "hash": h if there else None, "maybe": h, "since": self.clock()}
            self.state.pop(folder, None)
            FOLLOWED.add(folder)
        self.feed.add("download", "Torrents: qBittorrent %s %s" % ("already has" if there else "took",
                                                                  redact(hit.name, self.searcher.keys)))

    def forget(self, folder):
        """Stop following a failed or stalled torrent. It stays in qBittorrent, which is where to remove it."""
        folder = folder.rstrip("\\/")
        with self.lock:
            job = self.jobs.pop(folder, None)
            self.state.pop(folder, None)
            FOLLOWED.discard(folder)
        if job:
            self._untag(job)

    def _untag(self, job):
        try:
            self.qbit.untag(job["hash"], job["tag"])
        except SourceError as e:
            log.info("tag not taken off: %s", e)

    def _adopt(self):
        for t in self.qbit.info():
            for tag in _tags(t):
                name = tag[len(TAG):]
                if not tag.startswith(TAG) or not re.fullmatch(r"\w[\w.-]*", name):
                    continue
                folder = os.path.join(self.staging, name)
                if folder in FOLLOWED or not os.path.isdir(folder):
                    continue
                self.jobs[folder] = {"tag": tag, "hash": t.get("hash"), "maybe": None, "since": self.clock()}
                FOLLOWED.add(folder)
                self.feed.add("download", "Torrents: following qBittorrent's download for %s again after a restart" % name)
        self.adopted = True

    def progress(self):
        if not self.adopted:
            self._adopt()
        with self.lock:
            going = {f: j for f, j in self.jobs.items() if f not in self.state}
        known = [j["hash"] for j in going.values() if j["hash"]]
        got = {t.get("hash"): t for t in self.qbit.info(hashes="|".join(known))} if known else {}
        out = {}
        for folder, job in going.items():
            p = self._look(folder, job, got)
            if p.state in ("finished", "failed"):
                self._end(folder, job, p)
            out[folder_key(folder)] = p
        with self.lock:
            for f, p in self.state.items():
                out[folder_key(f)] = p
        return out

    def _end(self, folder, job, p):
        with self.lock:
            if self.jobs.get(folder) is not job:  # given up on meanwhile
                return
            self.state[folder] = p
            FOLLOWED.discard(folder)
        self._untag(job)

    def _look(self, folder, job, got) -> Progress:
        t = got.get(job["hash"])
        if job["hash"] and t is None:
            return Progress("failed", 0.0, "The torrent was removed from qBittorrent")
        if t is None:
            found = self.qbit.info(tag=job["tag"]) or (self.qbit.info(hashes=job["maybe"]) if job["maybe"] else [])
            if not found:
                if self.clock() - job["since"] > APPEAR:
                    return Progress("failed", 0.0, "qBittorrent couldn't fetch the torrent: its link is dead, or it has it already")
                return Progress("queued", 0.0)
            t = found[0]
            job["hash"] = t.get("hash")
        st, done = str(t.get("state") or ""), float(t.get("progress") or 0)
        if st in ("error", "missingFiles"):
            return Progress("failed", 0.0, "qBittorrent: %s" % (
                "its files are missing" if st == "missingFiles" else t.get("error") or "the torrent stopped with an error"))
        if st in SEEDING and done >= 1:
            with self.lock:
                self.state[folder] = Progress("downloading", 0.99)
            if self.threaded:  # a big one takes a while, and the queue must not wait for it
                threading.Thread(target=self._copy_all, args=(folder, job, t), daemon=True, name="torrent-copy").start()
                return Progress("downloading", 0.99)
            self._copy_all(folder, job, t)
            return self.state.get(folder) or Progress("downloading", 0.99)
        return Progress("queued" if st in WAITING and not done else "downloading", min(done, 0.99))

    def _copy_all(self, folder, job, t):
        try:
            p = self._copy(folder, t)
        except SourceError as e:  # qBittorrent didn't answer just now: looked at again on the next round
            log.info("torrent not copied yet: %s", e)
            with self.lock:
                if self.jobs.get(folder) is job:
                    self.state.pop(folder, None)
            return
        except OSError as e:
            p = Progress("failed", 0.0, "Couldn't copy the torrent's files into staging: %s" % (e.strerror or type(e).__name__))
        except Exception as e:  # noqa: BLE001 - a copy going wrong must still end the row
            log.exception("copying a torrent failed")
            p = Progress("failed", 0.0, "Couldn't copy the torrent's files: %s" % type(e).__name__)
        self._end(folder, job, p)

    def _copy(self, folder, t) -> Progress:
        base = os.path.abspath(str(t.get("save_path") or ""))
        found = []
        for f in self.qbit.files(t.get("hash")):
            name = str(f.get("name") or "")
            path = os.path.abspath(os.path.join(base, name))
            if name.rpartition(".")[2].lower() in matcher.EXTENSIONS + ("zip",) and _int(f.get("priority", 1)) \
                    and float(f.get("progress") or 0) >= 1 and path.startswith(base.rstrip("\\/") + os.sep):
                found.append(path)
        if not found:
            return Progress("failed", 0.0, "The torrent holds no comic file")
        if packs.is_pack(folder):  # only the issues it was queued for
            want = (packs.read_manifest(folder) or {}).get("issues", [])
            found = [p for p in found if p.lower().endswith(".zip") or
                     any(matcher.judge(matcher.as_comic(os.path.basename(p)), i, 0, 0)[0] is not None for i in want)]
            if not found:
                return Progress("failed", 0.0, "The torrent holds none of the issues it was wanted for")
        elif len(found) > 1:
            return Progress("failed", 0.0, "The torrent holds %d comic files, not one issue" % len(found))
        if not os.path.exists(found[0]):
            return Progress("failed", 0.0, "qBittorrent finished, but its download folder can't be seen from here")
        os.makedirs(folder, exist_ok=True)
        ready = []
        for n, src in enumerate(found):  # nothing counts as downloaded until every file is whole
            part = os.path.join(folder, "%d.part" % n)
            shutil.copyfile(src, part)
            if os.path.getsize(part) != os.path.getsize(src):
                raise OSError("a file came out short")
            ready.append((part, os.path.join(folder, os.path.basename(src))))
        for part, final in ready:
            os.replace(part, final)
        return Progress("finished", 1.0)
