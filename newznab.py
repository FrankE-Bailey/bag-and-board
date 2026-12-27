"""Usenet as a source: Newznab indexers to search, SABnzbd to download.

An indexer's API key rides in every search URL and every NZB link, so everything said here (errors, the activity
pane, logs) goes through redact() first, and only Hit.link keeps the key."""
import logging
import os
import re
import shutil
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass

import activity
import matcher
from sources import Batch, Hit, Progress, SourceError, folder_key

log = logging.getLogger(__name__)

CATEGORY = "7030"  # comics
GAP = 5.0  # seconds between requests to one indexer
LIMIT_PAUSE = 3600  # an indexer that says its API limit is reached is left alone this long
UNREACHABLE_PAUSE = 300  # one that didn't answer is skipped this long, instead of waiting out its timeout per search
TIMEOUT = 30
MAX_RESULTS = 100  # most indexers cap a page at 100
_ATTR = "{http://www.newznab.com/DTD/2010/feeds/attributes/}attr"


def redact(text, keys) -> str:
    text = str(text)
    for k in keys:
        if k:
            for form in {k, urllib.parse.quote(k, safe=""), urllib.parse.quote_plus(k)}:
                text = text.replace(form, "•••")
    return text


@dataclass
class Indexer:
    name: str
    url: str
    key: str
    enabled: bool = True


USER_AGENT = "bag-and-board/1.0"  # Cloudflare, in front of most indexers, refuses Python's default with a 403


def _urllib_http(url, headers):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, **headers})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            return r.status, dict(r.headers), r.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers or {}), b""


class _Failed(Exception):
    def __init__(self, state, message):
        super().__init__(message)
        self.state = state


class NewznabSearch:
    label, none = "Usenet", "No Newznab indexer is enabled — add one in Settings"

    def __init__(self, indexers, http=None, sleep=time.sleep, clock=time.monotonic, feed=None):
        self.indexers = [i for i in indexers if i.enabled]
        self.keys = [i.key for i in indexers]
        self.http = http or _urllib_http
        self.sleep, self.clock = sleep, clock
        self.feed = feed or activity.FEED
        self.state = {i.name: "ok" for i in self.indexers}
        self.next_allowed = {}
        self.paused_until = {}  # name -> clock time; auth failures pause until the settings change (a new instance)
        self.newest_how = {}  # name -> the way its newest comics last came (NEWEST)

    def statuses(self):
        return dict(self.state)

    def status(self):
        """ok only when every enabled indexer is: otherwise the worst of them, so an empty search with one
        indexer missing never counts towards a dead end."""
        if not self.indexers:
            return "not configured"
        for bad in ("auth failed", "limited", "unreachable"):
            if bad in self.state.values():
                return bad
        return "ok"

    def _say(self, text, level="info"):
        self.feed.add("search", redact(text, self.keys), level=level)

    def _ask(self, ix, pattern, limit, cancelled):
        return self._get(ix, "/api", {"t": "search", "q": pattern, "cat": CATEGORY, "limit": min(limit, MAX_RESULTS),
                                      "extended": 1, "apikey": ix.key}, cancelled)

    # an indexer's newest comics, asked three ways in turn until one works (that way is then used first)
    NEWEST = ("browse", "empty", "rss")

    def _newest_once(self, ix, how, limit):
        n = min(limit, MAX_RESULTS)
        if how == "rss":
            return self._get(ix, "/rss", {"t": CATEGORY, "dl": 1, "num": n, "r": ix.key}, lambda: False)
        q = {"t": "search"}
        if how == "empty":
            q["q"] = ""
        q.update({"cat": CATEGORY, "limit": n, "extended": 1, "apikey": ix.key})
        return self._get(ix, "/api", q, lambda: False)

    def _newest(self, ix, limit):
        worked = self.newest_how.get(ix.name)
        ways = ([worked] if worked else []) + [w for w in self.NEWEST if w != worked]
        for n, how in enumerate(ways):
            try:
                hits = self._newest_once(ix, how, limit)
            except _Failed as e:
                if e.state != "unreachable" or n == len(ways) - 1:  # a refused key or a limit: no other way helps
                    raise
                continue
            self.newest_how[ix.name] = how
            return hits

    def newest(self, limit=100):
        """Every enabled indexer's newest comics (for the RSS watch), as search hits."""
        return self._each(lambda ix: self._newest(ix, limit), lambda: False)

    def _get(self, ix, path, params, cancelled):
        while not cancelled():
            left = self.next_allowed.get(ix.name, 0) - self.clock()
            if left <= 0:
                break
            self.sleep(min(left, 1.0))
        if cancelled():
            return None
        self.next_allowed[ix.name] = self.clock() + GAP
        url = ix.url.rstrip("/") + path + "?" + urllib.parse.urlencode(params)
        try:
            status, _, body = self.http(url, {"Accept": "application/rss+xml, application/xml"})
        except Exception as e:  # noqa: BLE001 - its text may hold the URL, so only its type is said
            raise _Failed("unreachable", "didn't answer (%s)" % type(e).__name__) from None
        if status in (401, 403):
            raise _Failed("auth failed", "refused the API key (HTTP %d)" % status)
        if status == 429:
            raise _Failed("limited", "says its API limit is reached (HTTP 429)")
        if status != 200:
            raise _Failed("unreachable", "answered HTTP %d" % status)
        try:
            root = ET.fromstring(body)
        except ET.ParseError:
            raise _Failed("unreachable", "sent something that isn't a search answer") from None
        if root.tag == "error":
            code, desc = root.get("code", ""), (root.get("description") or "")[:120]
            if code in ("100", "101", "102"):
                raise _Failed("auth failed", "refused the API key: %s (code %s)" % (desc, code))
            if code == "500":
                raise _Failed("limited", "says its API limit is reached: %s" % desc)
            raise _Failed("unreachable", "answered an error: %s (code %s)" % (desc, code))
        if root.tag != "rss":
            raise _Failed("unreachable", "sent something that isn't a search answer")
        hits = []
        for item in root.iter("item"):
            h = self._hit(ix, item)
            if h is not None:
                hits.append(h)
        return hits

    def _hit(self, ix, item):
        title = (item.findtext("title") or "").strip()
        guid = (item.findtext("guid") or "").strip()
        enc = item.find("enclosure")
        link = enc.get("url", "") if enc is not None else ""
        if not title or not guid or not link.startswith(("http://", "https://")):
            return None
        size = 0
        try:
            size = int(enc.get("length") or 0)
        except ValueError:
            pass
        if not size:
            for a in item.iter(_ATTR):
                if a.get("name") == "size":
                    try:
                        size = int(a.get("value") or 0)
                    except ValueError:
                        pass
        guid = redact(guid, self.keys)
        return Hit("usenet", "%s|%s" % (ix.name, guid), redact(title, self.keys), size, key=guid, link=link)

    def search(self, pattern, limit, cancelled):
        """Each enabled indexer in turn: its hits, or None once cancelled. An indexer that fails is said and
        skipped; SourceError only when none could search."""
        return self._each(lambda ix: self._ask(ix, pattern, limit, cancelled), cancelled)

    def _each(self, ask, cancelled):
        if not self.indexers:
            raise SourceError("other", self.none)
        hits, errors, asked = [], [], 0
        for ix in self.indexers:
            if cancelled():
                return None
            until = self.paused_until.get(ix.name)
            if until is not None and self.clock() < until:
                errors.append((self.state[ix.name], "%s is paused (%s)" % (ix.name, self.state[ix.name])))
                continue
            try:
                got = ask(ix)
            except _Failed as e:
                self.state[ix.name] = e.state
                if e.state == "limited":
                    self.paused_until[ix.name] = self.clock() + LIMIT_PAUSE
                elif e.state == "auth failed":
                    self.paused_until[ix.name] = float("inf")
                else:
                    self.paused_until[ix.name] = self.clock() + UNREACHABLE_PAUSE
                msg = redact("%s %s" % (ix.name, e), self.keys)
                errors.append((e.state, msg))
                self._say("%s: %s — skipped%s" % (self.label, msg, " for an hour" if e.state == "limited" else
                                                      " until its settings change" if e.state == "auth failed" else
                                                      " for 5 minutes"),
                          level="error")
                continue
            if got is None:
                return None
            self.state[ix.name] = "ok"
            self.paused_until.pop(ix.name, None)
            asked += 1
            hits += got
        if not asked:
            kinds = {s for s, _ in errors}
            kind = "auth" if kinds == {"auth failed"} else "limited" if kinds == {"limited"} else "unreachable"
            raise SourceError(kind, redact("; ".join(m for _, m in errors), self.keys))
        return hits


class UsenetSource:
    """Newznab indexers to search, SABnzbd to download. A finished download's comic files are moved from SAB's
    storage folder into the staging folder, and the storage folder goes to the Recycle Bin."""
    name = "usenet"

    def __init__(self, search: NewznabSearch, sab, recycle=None, feed=None, staging=None):
        if recycle is None:
            import downloads  # here, not at the top: downloads imports the search side of the app
            recycle = downloads.recycle
        self.searcher, self.sab, self.recycle = search, sab, recycle
        self.feed = feed or activity.FEED
        self.jobs = {}  # nzo_id -> target folder
        self.done = {}  # nzo_id -> final Progress, so a finished download is moved only once
        # downloads are named after their issue's staging folder, so after a restart SAB's jobs can be taken back
        self.staging, self.adopted = staging, staging is None

    def search(self, pattern, limit, cancelled):
        hits = self.searcher.search(pattern, limit, cancelled)
        return None if hits is None else Batch(None, hits)

    def release(self, handle):
        pass

    def forget(self, folder):
        """Remove SAB's jobs for folder (a failed or stalled download)."""
        want = folder.rstrip("\\/")
        for nzo, f in list(self.jobs.items()):
            if f == want:
                self.sab.remove(nzo)
                self.jobs.pop(nzo, None)
                self.done.pop(nzo, None)

    def newest(self, limit=100):
        """The indexers' newest comics, for the RSS watch."""
        return self.searcher.newest(limit)

    def status(self):
        try:
            self.sab.version()
        except SourceError:
            return "unreachable"
        return self.searcher.status()

    def statuses(self):
        return self.searcher.statuses()

    def busy(self):
        return any(n not in self.done for n in self.jobs)

    def download(self, hit, target_dir):
        folder = target_dir.rstrip("\\/")
        nzo = self.sab.add_url(hit.link, os.path.basename(folder))
        self.jobs[nzo] = folder
        self.feed.add("download", "Usenet: SABnzbd took %s" % redact(hit.name, self.searcher.keys))

    def _adopt(self):
        """After a restart: SAB jobs named after an existing staging folder are this app's, so follow them again."""
        q, h = self.sab.queue(), self.sab.history()
        for nzo, slot in list(q.items()) + list(h.items()):
            name = str(slot.get("name") or "")
            if nzo in self.jobs or not re.fullmatch(r"[\w.-]+", name) or name.startswith("."):
                continue
            folder = os.path.join(self.staging, name)
            if os.path.isdir(folder):
                self.jobs[nzo] = folder
                self.feed.add("download", "Usenet: following SABnzbd's download for %s again after a restart" % name)
        self.adopted = True

    def progress(self):
        if not self.adopted:
            self._adopt()
        if not self.jobs:
            return {}
        out, waiting = {}, [n for n in self.jobs if n not in self.done]
        q = self.sab.queue() if waiting else {}
        h = self.sab.history() if waiting else {}
        for nzo, folder in self.jobs.items():
            key = folder_key(folder)
            if nzo in self.done:
                out[key] = self.done[nzo]
            elif nzo in h:
                st = str(h[nzo].get("status") or "")
                if st == "Completed":
                    self.done[nzo] = self._take(h[nzo].get("storage") or "", folder)
                    out[key] = self.done[nzo]
                elif st == "Failed":
                    self.done[nzo] = Progress("failed", 0.0, "SABnzbd: %s" % (h[nzo].get("fail_message") or "failed"))
                    out[key] = self.done[nzo]
                else:  # Verifying, Repairing, Extracting, Moving…
                    out[key] = Progress("downloading", 0.99)
            elif nzo in q:
                try:
                    pct = float(q[nzo].get("percentage") or 0) / 100
                except (TypeError, ValueError):
                    pct = 0.0
                st = str(q[nzo].get("status") or "")
                out[key] = Progress("queued" if st in ("Queued", "Paused", "Grabbing") and not pct else "downloading", pct)
            else:
                out[key] = Progress("queued", 0.0)
        return out

    def _take(self, storage, folder):
        if not storage or not os.path.isdir(storage):
            return Progress("failed", 0.0, "SABnzbd finished but its folder isn't there: %s" % storage)
        found = []
        for root, _, files in os.walk(storage):
            for f in files:
                if f.rpartition(".")[2].lower() in matcher.EXTENSIONS:
                    found.append((os.path.join(root, f), f))
        if not found:
            return Progress("failed", 0.0, "SABnzbd finished but left no comic file in %s" % storage)
        names = [f for _, f in found]
        clash = [f for f in names if os.path.exists(os.path.join(folder, f))] + \
                [f for n, f in enumerate(names) if f in names[:n]]
        if clash:
            return Progress("failed", 0.0, "%s is already in the staging folder" % clash[0])
        try:
            os.makedirs(folder, exist_ok=True)
            for src, f in found:
                shutil.move(src, os.path.join(folder, f))
        except OSError as e:
            return Progress("failed", 0.0, "Couldn't move the download into staging: %s" % e)
        try:
            self.recycle(storage)
        except (OSError, subprocess.SubprocessError) as e:
            self.feed.add("download", "Usenet: moved the files, but couldn't recycle %s: %s" % (storage, e), level="error")
        return Progress("finished", 1.0)
