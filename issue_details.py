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

log = logging.getLogger("mylar-airdcpp")
BACKGROUND_EVERY = 900  # seconds between background passes
RANKS = {"filing": 0, "explore": 1}  # the worker takes a queued download's issue before Explore's role lookups
BUSY_WAIT = 60  # seconds to wait when ComicVine is busy and doesn't say until when


class Fetcher:
    def __init__(self, cat, cv, lib=None, enabled=lambda: True, clock=time.time, inline=False, sleep=time.sleep,
                 start=True):
        """inline: work in the caller's thread (tests). start=False: never start the worker thread; the queue is
        drained by calling _worker_once (tests)."""
        self.cat, self.cv, self.lib, self.enabled, self.clock, self.inline = cat, cv, lib, enabled, clock, inline
        self.sleep, self.start = sleep, start
        self._q, self._started, self._lock = queue.PriorityQueue(), False, threading.Lock()
        self._seq = itertools.count()  # keeps first-in, first-out within a rank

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
            log.info("ComicVine details for issue %s not fetched: %s", issue_id, e)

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
            while self._worker_once():
                pass
        elif todo:
            self._ensure_worker()
        return len(todo)

    def _put(self, issue_id, priority, seq=None):
        self._q.put((RANKS[priority], next(self._seq) if seq is None else seq, issue_id, priority))

    def _ensure_worker(self):
        if not self.start:
            return
        with self._lock:
            if not self._started:
                self._started = True
                threading.Thread(target=self._worker, name="issue-details", daemon=True).start()

    def _worker_once(self, block: bool = False) -> bool:
        """Take one queued issue and fetch it; False when the queue was empty. A download's issue is fetched
        quietly, once. An Explore issue that finds ComicVine busy waits until ComicVine says it may ask again (else
        a minute) and goes back in the queue; any other failure drops it (the background pass fills library
        issues later)."""
        try:
            rank, seq, issue_id, priority = self._q.get(block=block)
        except queue.Empty:
            return False
        if priority == "filing":
            self._quiet(issue_id)
            return True
        if not comicvine.ready(self.cv):
            return True
        try:
            self._fetch(issue_id, priority)
        except comicvine.ComicVineBusy as e:
            wait = e.resume_at - self.clock() if e.resume_at is not None else BUSY_WAIT
            log.info("ComicVine details for issue %s wait %.0f s: %s", issue_id, max(1.0, wait), e)
            self.sleep(max(1.0, wait))
            self._put(issue_id, priority, seq)
        except Exception as e:  # noqa: BLE001 - one issue's failure never stops the worker
            log.info("ComicVine details for issue %s not fetched: %s", issue_id, e)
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

    def status(self) -> dict:
        todo, total = self._todo()
        have = self.cat.cv_issue_versions()
        ids = {r["issue_id"] for r in (self.lib.rows_for(None) if self.lib else []) if r.get("issue_id")}
        per_hour = max(1, getattr(self.cv, "per_hour", 180) - comicvine.FLOORS["bulk"])
        return {"fetched": len(ids & set(have)), "total": total, "enabled": bool(self.enabled()),
                "comicvine": comicvine.ready(self.cv), "estimate_hours": len(todo) / per_hour,
                "old_fields": sum(1 for i in ids if have.get(i, comicvine.FIELDS_VERSION) < comicvine.FIELDS_VERSION)}

    def start_background(self, sleep=time.sleep):
        def loop():
            try:
                self.cat.rebuild_cv_credits()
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
