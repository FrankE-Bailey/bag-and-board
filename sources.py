"""What every source of comics offers the search job and the download queue, and DC hubs as the first source.

A source searches a pattern (at its own pace), downloads a hit into a folder, reports progress per folder and
says how it is. Hits from every source go into one pool; the matcher and the point rules pick from it."""
import logging
import os
import time
from dataclasses import dataclass

import activity

log = logging.getLogger(__name__)

LABELS = {"dc": "DC", "easynews": "Easynews", "usenet": "Usenet", "getcomics": "GetComics"}
EXTENSIONS = ("cbr", "cbz", "cb7", "pdf")


class SourceError(Exception):
    """kind: expired | auth | unreachable | limited | other (AirDC++ adds its own: login_failed, api)."""

    def __init__(self, kind: str, message: str = ""):
        super().__init__(message or kind)
        self.kind = kind


@dataclass
class Hit:
    source: str
    id: str
    name: str
    size: int
    sources: int = 0  # DC: users sharing it
    free_slots: int = 0
    key: str = ""  # same file within one source (DC: TTH)
    link: str = ""  # where to fetch it: may hold a secret (an indexer key), so never log or return it
    mirrors: tuple = ()  # other links to the same file, tried in order when `link` fails (GetComics)
    pack: tuple | None = None  # (first, last): the hit is one download holding a range of issues (GetComics)

    @property
    def rid(self) -> str:
        return "%s:%s" % (self.source, self.id)


@dataclass
class Batch:
    handle: object  # what release() frees (DC: the search instance)
    hits: list


@dataclass
class Progress:
    state: str  # queued | downloading | finished | failed
    progress: float
    error: str | None = None


def folder_key(path: str) -> str:
    """The progress() key for a download folder (with or without a trailing separator)."""
    return os.path.normcase(os.path.normpath(path.rstrip("\\/")))


class OneSource:
    """A source set of one source (the DC hubs, when the runner is given an AirDC++ client)."""

    def __init__(self, source):
        self.source = source

    def enabled(self):
        return [self.source]

    def get(self, name):
        return self.source if name == self.source.name else None


class DCSource:
    """DC hubs through AirDC++: one search instance per search, paced by AirDC++'s queue time plus gap."""
    name = "dc"

    def __init__(self, airdc, gap: float, collect_wait: float, sleep=time.sleep, clock=time.monotonic, feed=None):
        self.airdc, self.gap, self.collect_wait = airdc, gap, collect_wait
        self.sleep, self.clock = sleep, clock
        self.feed = feed or activity.FEED
        self.next_allowed = None
        self.held_until = None  # while AirDC++ holds a search back: when it goes out (the page counts down)

    def _pause(self, seconds, cancelled):
        end = self.clock() + seconds
        while not cancelled():
            left = end - self.clock()
            if left <= 0:
                return
            self.sleep(min(left, 1.0))

    def search(self, pattern, limit, cancelled):
        if self.next_allowed is not None and self.next_allowed > self.clock():
            self._pause(self.next_allowed - self.clock(), cancelled)
        if cancelled():
            return None
        inst = self.airdc.create_instance(120)
        qt = self.airdc.hub_search(inst, pattern, list(EXTENSIONS))
        # AirDC++ holds a search back by queue_time to avoid flooding hubs: collect only once it has gone out
        self.next_allowed = self.clock() + qt + self.gap
        if qt:
            self.feed.add("search", "AirDC++ queued the search for \"%s\", sending in %.1f s" % (pattern, qt))
            self.held_until = self.clock() + qt
        try:
            self._pause(qt + self.collect_wait, cancelled)
        finally:
            self.held_until = None
        if cancelled():
            # a replaced search's hold says nothing about the next one: AirDC++ reports that one's own
            self.next_allowed = self.clock() + self.gap
            self.release(inst)
            return None
        hits = [Hit("dc", "%d:%s" % (inst, r.id), r.name, r.size, r.sources, r.free_slots, r.tth)
                for r in self.airdc.results(inst, limit)]
        return Batch(inst, hits)

    def release(self, handle):
        try:
            self.airdc.delete_instance(handle)
        except Exception:  # noqa: BLE001 - it expires by itself anyway
            log.warning("could not delete search instance %s", handle)

    def download(self, hit, target_dir):
        inst, res = hit.id.split(":", 1)
        self.airdc.download(int(inst), res, target_dir)

    def progress(self):
        return {folder_key(os.path.dirname(b.target.rstrip("\\/"))): Progress(b.state, b.progress, b.error)
                for b in self.airdc.bundles()}

    def bundles(self):
        return self.airdc.bundles()

    def status(self):
        return self.airdc.status()
