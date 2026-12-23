"""Usenet as a source: Newznab indexers to search, SABnzbd to download.

An indexer's API key rides in every search URL and every NZB link, so everything said here (errors, the activity
pane, logs) goes through redact() first, and only Hit.link keeps the key."""
import logging
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass

import activity
from sources import Hit, SourceError

log = logging.getLogger(__name__)

CATEGORY = "7030"  # comics
GAP = 5.0  # seconds between requests to one indexer
LIMIT_PAUSE = 3600  # an indexer that says its API limit is reached is left alone this long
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


def _urllib_http(url, headers):
    req = urllib.request.Request(url, headers=headers)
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
    def __init__(self, indexers, http=None, sleep=time.sleep, clock=time.monotonic, feed=None):
        self.indexers = [i for i in indexers if i.enabled]
        self.keys = [i.key for i in indexers]
        self.http = http or _urllib_http
        self.sleep, self.clock = sleep, clock
        self.feed = feed or activity.FEED
        self.state = {i.name: "ok" for i in self.indexers}
        self.next_allowed = {}
        self.paused_until = {}  # name -> clock time; auth failures pause until the settings change (a new instance)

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
        while not cancelled():
            left = self.next_allowed.get(ix.name, 0) - self.clock()
            if left <= 0:
                break
            self.sleep(min(left, 1.0))
        if cancelled():
            return None
        self.next_allowed[ix.name] = self.clock() + GAP
        q = urllib.parse.urlencode({"t": "search", "q": pattern, "cat": CATEGORY, "limit": min(limit, MAX_RESULTS),
                                    "extended": 1, "apikey": ix.key})
        url = ix.url.rstrip("/") + "/api?" + q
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
            title = (item.findtext("title") or "").strip()
            guid = (item.findtext("guid") or "").strip()
            enc = item.find("enclosure")
            link = enc.get("url", "") if enc is not None else ""
            if not title or not guid or not link.startswith(("http://", "https://")):
                continue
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
            hits.append(Hit("usenet", "%s|%s" % (ix.name, guid), redact(title, self.keys), size, key=guid, link=link))
        return hits

    def search(self, pattern, limit, cancelled):
        """Each enabled indexer in turn: its hits, or None once cancelled. An indexer that fails is said and
        skipped; SourceError only when none could search."""
        if not self.indexers:
            raise SourceError("other", "No Newznab indexer is enabled — add one in Settings")
        hits, errors, asked = [], [], 0
        for ix in self.indexers:
            if cancelled():
                return None
            until = self.paused_until.get(ix.name)
            if until is not None and self.clock() < until:
                errors.append((self.state[ix.name], "%s is paused (%s)" % (ix.name, self.state[ix.name])))
                continue
            try:
                got = self._ask(ix, pattern, limit, cancelled)
            except _Failed as e:
                self.state[ix.name] = e.state
                if e.state == "limited":
                    self.paused_until[ix.name] = self.clock() + LIMIT_PAUSE
                elif e.state == "auth failed":
                    self.paused_until[ix.name] = float("inf")
                msg = redact("%s %s" % (ix.name, e), self.keys)
                errors.append((e.state, msg))
                self._say("Usenet: %s — skipped%s" % (msg, " for an hour" if e.state == "limited" else
                                                      " until its settings change" if e.state == "auth failed" else ""),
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
