"""ComicVine's details for each issue (credits, characters, teams, arcs, summary) kept in the app's own database.
Never written into the comic files: on the DC++ hubs an altered archive is a repack.

Fetched when a download is queued, and in the background for the issues already in the library, at the lowest
ComicVine priority so searches and adding series always come first."""
import itertools
import logging
import queue
import threading
import time

import comicvine
import store

log = logging.getLogger("mylar-airdcpp")
BACKGROUND_EVERY = 900  # seconds between background passes
RANKS = {"filing": 0, "explore": 1}  # the worker takes a queued download's issue before Explore's role lookups
BUSY_WAIT = 60  # seconds to wait when ComicVine is busy and doesn't say until when
IDLE_WAIT = 60  # seconds the worker waits at most before looking at its held items again
INLINE_WAITS = 6  # inline (tests): how many busy waits queue() sits out before giving up on what's still held


class Fetcher:
    def __init__(self, cat, cv, lib=None, enabled=lambda: True, clock=time.time, inline=False, sleep=time.sleep,
                 start=True):
        """inline: work in the caller's thread (tests). start=False: never start the worker thread; the queue is
        drained by calling _worker_once (tests)."""
        self.cat, self.cv, self.lib, self.enabled, self.clock, self.inline = cat, cv, lib, enabled, clock, inline
        self.sleep, self.start = sleep, start
        self._q, self._started, self._lock = queue.PriorityQueue(), False, threading.Lock()
        self._seq = itertools.count()  # keeps first-in, first-out within a rank
        self._held = []  # (not_before, item): items ComicVine was busy for, taken again once due

    def _fetch(self, issue_id, priority):
        """Fetch and cache one issue unless it's cached. Raises ComicVineError (incl. ComicVineBusy)."""
        if (self.cat.cv_issue_version(issue_id) or 0) >= comicvine.FIELDS_VERSION:
            return False
        self.cat.cache_cv_issue(issue_id, self.cv.issue(issue_id, priority=priority), self.clock())
        return True

    def _quiet(self, issue_id):
        if not comicvine.ready(self.cv):
            return
        try:
            self._fetch(issue_id, "filing")
        except Exception as e:  # noqa: BLE001 - a missing detail is fetched later by the background pass
            log.info("ComicVine details for issue %s not fetched: %s", issue_id, self._text(e))

    def _text(self, e) -> str:
        """An error's text with the ComicVine key taken out."""
        redact = getattr(self.cv, "_redact", None)
        return redact(str(e)) if redact else str(e)

    def prefetch(self, issue_id: str) -> None:
        """A download was queued: fetch its issue's details now (on a worker thread)."""
        if self.inline:
            return self._quiet(str(issue_id))
        self._put(str(issue_id), "filing")
        self._ensure_worker()

    def queue(self, issue_ids: list, priority: str = "explore") -> int:
        """Queue these issues' details (Explore wants their roles), after any queued download's. Issues whose
        details already have every field are left out; returns how many were queued. Inline, they are fetched
        before this returns."""
        if priority not in RANKS:
            raise ValueError("unknown details priority %r" % priority)
        have = self.cat.cv_issue_versions()
        todo = [i for i in dict.fromkeys(str(x) for x in issue_ids)
                if (have.get(i) or 0) < comicvine.FIELDS_VERSION]
        for i in todo:
            self._put(i, priority)
        if self.inline:
            self._drain()
        elif todo:
            self._ensure_worker()
        return len(todo)

    def _drain(self):
        """Inline: fetch everything queued, sitting out ComicVine's busy waits in this thread, at most
        INLINE_WAITS times; what is still held after that is dropped."""
        for waits in range(INLINE_WAITS + 1):
            while self._worker_once():
                pass
            with self._lock:
                if not self._held:
                    return
                due = min(t for t, _ in self._held)
            if waits == INLINE_WAITS:
                break
            self.sleep(max(1.0, due - self.clock()))
            self._release(force=True)  # waited until due by our own reckoning
        with self._lock:
            dropped, self._held = self._held, []
        for _, item in dropped:
            log.info("ComicVine details for issue %s not fetched: ComicVine still busy", item[2])

    def _put(self, issue_id, priority, seq=None):
        self._q.put((RANKS[priority], next(self._seq) if seq is None else seq, issue_id, priority))

    def _release(self, force=False):
        """Move held items that are due (all of them, with force) back into the queue; returns the earliest
        not-before time still held, or None."""
        now = self.clock()
        with self._lock:
            due = [x for x in self._held if force or x[0] <= now]
            self._held = [x for x in self._held if x not in due]
            nxt = min((t for t, _ in self._held), default=None)
        for _, item in due:
            self._q.put(item)
        return nxt

    def _take(self, block):
        """The best-ranked queued item that is due, or None. Blocking, it waits while nothing is due; a newly
        queued item ends the wait at once."""
        while True:
            nxt = self._release()
            try:
                if not block:
                    return self._q.get(block=False)
                wait = IDLE_WAIT if nxt is None else min(IDLE_WAIT, max(0.0, nxt - self.clock()))
                return self._q.get(timeout=max(0.01, wait))
            except queue.Empty:
                if not block:
                    return None

    def _ensure_worker(self):
        if not self.start:
            return
        with self._lock:
            if not self._started:
                self._started = True
                threading.Thread(target=self._worker, name="issue-details", daemon=True).start()

    def _worker_once(self, block: bool = False) -> bool:
        """Take one queued issue that is due and fetch it; False when none was. A download's issue is fetched
        quietly, once. An Explore issue that finds ComicVine busy is held, not waited for, until ComicVine says it
        may ask again (else a minute), so downloads queued meanwhile still go first; any other failure drops it
        (the background pass fills library issues later)."""
        item = self._take(block)
        if item is None:
            return False
        rank, seq, issue_id, priority = item
        if priority == "filing":
            self._quiet(issue_id)
            return True
        if not comicvine.ready(self.cv):
            return True
        try:
            self._fetch(issue_id, priority)
        except comicvine.ComicVineBusy as e:
            now = self.clock()
            at = max(now + 1.0, e.resume_at if e.resume_at is not None else now + BUSY_WAIT)
            log.info("ComicVine details for issue %s held %.0f s: %s", issue_id, at - now, self._text(e))
            with self._lock:
                self._held.append((at, item))
        except Exception as e:  # noqa: BLE001 - one issue's failure never stops the worker
            log.info("ComicVine details for issue %s not fetched: %s", issue_id, self._text(e))
        return True

    def _worker(self):
        while True:
            try:
                self._worker_once(block=True)
            except Exception:  # noqa: BLE001 - the worker never dies
                log.exception("ComicVine details worker failed")

    def _todo(self):
        """(ids still to fetch, library total): ids with no details first, then those with older fields."""
        have = self.cat.cv_issue_versions()
        ids = sorted({r["issue_id"] for r in (self.lib.rows_for(None) if self.lib else []) if r.get("issue_id")})
        new = [i for i in ids if i not in have]
        old = [i for i in ids if i in have and have[i] < comicvine.FIELDS_VERSION]
        return new + old, len(ids)

    def fill_pass(self, limit: int = 40) -> int:
        """Fetch details for up to limit issues in the library that have none; stops when ComicVine's budget for
        background work is used up or ComicVine doesn't answer. How many were fetched."""
        if not self.enabled() or not comicvine.ready(self.cv):
            return 0
        n = 0
        for issue_id in self._todo()[0][:limit]:
            try:
                n += self._fetch(issue_id, "bulk")
            except comicvine.ComicVineError as e:  # busy or down: the next pass carries on
                log.info("ComicVine details paused: %s", e)
                break
        return n

    def _counts(self) -> tuple:
        """(how many are to fetch, how many issues are here, how many are fetched, how many of those lack newer fields)."""
        todo, total = self._todo()
        have = self.cat.cv_issue_versions()
        ids = {r["issue_id"] for r in (self.lib.rows_for(None) if self.lib else []) if r.get("issue_id")}
        return (len(todo), total, len(ids & set(have)),
                sum(1 for i in ids if have.get(i, comicvine.FIELDS_VERSION) < comicvine.FIELDS_VERSION))

    def status(self) -> dict:
        # a page asks every few seconds while it's open: counted again when something changed, or after a minute
        todo, total, fetched, old = store.remembered(getattr(self.cat, "path", None), ("details", getattr(self.lib, "_version", None)),
                                                     self._counts, lasts=60)
        per_hour = max(1, getattr(self.cv, "per_hour", 180) - comicvine.FLOORS["bulk"])
        return {"fetched": fetched, "total": total, "enabled": bool(self.enabled()),
                "comicvine": comicvine.ready(self.cv), "estimate_hours": todo / per_hour, "old_fields": old}

    def start_background(self, sleep=time.sleep):
        def loop():
            try:
                self.cat.refresh_cv_credits()
            except Exception:  # noqa: BLE001 - the background pass never dies
                log.exception("ComicVine credits rebuild failed")
            while True:
                sleep(BACKGROUND_EVERY)
                try:
                    n = self.fill_pass()
                    if n:
                        log.info("ComicVine details fetched for %d more issues", n)
                except Exception:  # noqa: BLE001 - the background pass never dies
                    log.exception("ComicVine details pass failed")
        threading.Thread(target=loop, name="issue-details-bg", daemon=True).start()
