"""What every source of comics offers the search job and the download queue, and DC hubs as the first source.

A source searches a pattern (at its own pace), downloads a hit into a folder, reports progress per folder and
says how it is. Hits from every source go into one pool; the matcher and the point rules pick from it."""
import logging
import os
import threading
import time
from dataclasses import dataclass, field

import activity

log = logging.getLogger(__name__)

LABELS = {"dc": "DC", "easynews": "Easynews", "usenet": "Usenet", "getcomics": "GetComics", "torrents": "Torrents",
          "soulseek": "Soulseek"}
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
    origin: tuple | None = None  # DC: (user dict, folder path) — where it's shared, to open that user's folder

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
    slow: str | None = None  # why a queued download is better had from another source, when there is one
    place: tuple | None = field(default=None, compare=False)  # (number in line, whose queue), while it waits its turn
    name: str = field(default="", compare=False)  # the file's name where the source knows it, for a row rebuilt after a restart


def folder_key(path: str) -> str:
    """The progress() key for a download folder (with or without a trailing separator)."""
    return os.path.normcase(os.path.normpath(path.rstrip("\\/")))


class Stopped(Exception):
    """This download was given up on while it ran."""


class _Transfer:
    def __init__(self, key):
        self.key, self.part = key, None  # part: the half-made file, once there is one
        self.started = self.stopped = False
        self.idle = threading.Event()  # set once its worker has let go of its files


class WebDownloads:
    """The downloads a source fetches itself, a few at a time (Easynews, GetComics). The source gives lock, state,
    jobs, workers, parallel and _fetch(hit, folder, transfer), which reports with _set(transfer, ...)."""
    LET_GO = 5  # seconds to wait for a stopped download to close its file

    def download(self, hit, target_dir):
        """Queue the hit for download into target_dir; returns at once. At most `parallel` run together."""
        t = _Transfer(folder_key(target_dir))
        with self.lock:
            self.state[t.key] = Progress("queued", 0.0)
            self.live[t.key] = t
            while len(self.workers) < self.parallel:
                w = threading.Thread(target=self._work, daemon=True, name="%s-dl-%d" % (self.name, len(self.workers)))
                self.workers.append(w)
                w.start()
        self.jobs.put((hit, target_dir.rstrip("\\/") or target_dir, t))

    def forget(self, folder):
        """Stop the download into folder, waiting or under way, and drop its half-made file."""
        with self.lock:
            t = self.live.pop(folder_key(folder), None)
            self.state.pop(folder_key(folder), None)
            if t is None:
                return
            t.stopped = True
            started = t.started
        if started:
            t.idle.wait(self.LET_GO)  # a server gone quiet can take longer: the worker then tidies up by itself

    def progress(self):
        with self.lock:
            return dict(self.state)

    def busy(self):
        with self.lock:
            return any(p.state in ("queued", "downloading") for p in self.state.values())

    def _set(self, t, state, progress, error=None):
        with self.lock:
            if t.stopped:
                raise Stopped()
            self.state[t.key] = Progress(state, progress, error)

    def _still_wanted(self, t):
        if t.stopped:
            raise Stopped()

    def _work(self):
        while True:
            hit, folder, t = self.jobs.get()
            with self.lock:
                if t.stopped:
                    continue
                t.started = True
            try:
                try:
                    self._fetch(hit, folder, t)
                except Stopped:
                    raise
                except Exception as e:  # noqa: BLE001 - keep the worker alive
                    log.exception("%s download crashed", LABELS.get(self.name, self.name))
                    self._set(t, "failed", 0.0, "Download failed: %s" % type(e).__name__)
            except Stopped:
                self._tidy(t)
            finally:
                t.idle.set()

    def _tidy(self, t):
        with self.lock:
            if t.key in self.live or not t.part:  # the folder has a new download by now: leave it alone
                return
        try:
            os.remove(t.part)
        except OSError:
            pass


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
            self._pause(qt, cancelled)
            found = self._collect(inst, limit, cancelled)
        finally:
            self.held_until = None
        if cancelled():
            # a replaced search's hold says nothing about the next one: AirDC++ reports that one's own
            self.next_allowed = self.clock() + self.gap
            self.release(inst)
            return None
        hits = [Hit("dc", "%d:%s" % (inst, r.id), r.name, r.size, r.sources, r.free_slots, r.tth,
                    origin=(r.user, r.path.rsplit("/", 1)[0] + "/") if r.user and "/" in (r.path or "") else None)
                for r in found]
        return Batch(inst, hits)

    QUIET = 1.5  # seconds without a new result: hubs answer within a second or two, in bursts up to 1.3 s apart
    POLL = 0.5

    def _collect(self, inst, limit, cancelled) -> list:
        """The results that come in: until they stop arriving, and never longer than collect_wait. With none at all, or
        more than are asked for (their count can't tell then), it waits the whole time."""
        end = self.clock() + self.collect_wait
        found, since = [], self.clock()
        while not cancelled():
            left = end - self.clock()
            if left <= 0:
                return self.airdc.results(inst, limit)
            self.sleep(min(left, self.POLL))
            got = self.airdc.results(inst, limit)
            if len(got) != len(found):
                since = self.clock()
            found = got
            if found and len(found) < limit and self.clock() - since >= self.QUIET:
                break
        return found

    LIST_WAIT = 30  # seconds to wait for a user's folder to arrive

    def folder(self, origin, cancelled) -> list:
        """The files in one folder of one user's share, as hits downloaded straight from that user: no hub search,
        so no pacing. [] when the list doesn't arrive in time."""
        user, path = origin
        sid, was = self.airdc.open_list(user, path)
        try:
            end = self.clock() + self.LIST_WAIT
            while not self.airdc.list_ready(sid, path):
                if cancelled() or self.clock() >= end:
                    return []
                self.sleep(1.0)
            return [Hit("dc", "u:%s" % r.tth, r.name, r.size, 1, 1, r.tth, origin=(user, path))
                    for r in self.airdc.list_items(sid) if r.tth]
        finally:
            if was is None:
                self.airdc.close_list(sid)
            else:  # someone already had this list open: leave it open, showing what it showed
                self.airdc.list_go(sid, was)

    def release(self, handle):
        try:
            self.airdc.delete_instance(handle)
        except Exception:  # noqa: BLE001 - it expires by itself anyway
            log.warning("could not delete search instance %s", handle)

    def download(self, hit, target_dir):
        inst, res = hit.id.split(":", 1)
        if inst == "u":  # from a user's folder: that user, by TTH
            self.airdc.download_from(hit.origin[0], hit.key, hit.size, hit.name, target_dir)
            return
        self.airdc.download(int(inst), res, target_dir)

    def progress(self):
        return {folder_key(os.path.dirname(b.target.rstrip("\\/"))): Progress(b.state, b.progress, b.error, name=b.name or "")
                for b in self.airdc.bundles()}

    def bundles(self):
        return self.airdc.bundles()

    def forget(self, folder):
        """Remove the bundles downloading into folder from AirDC++'s queue."""
        if hasattr(self.airdc, "forget"):
            self.airdc.forget(folder)

    def status(self):
        return self.airdc.status()
