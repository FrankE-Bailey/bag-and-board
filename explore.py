"""Explore: look up a creator, character or team on ComicVine and sort their issues against the catalogue (Have,
Wanted, Skipped, Not in catalogue). Everything fetched is kept in the app database only, never in the comic files.

Fetches run as jobs that the page polls; a job that finds ComicVine busy waits and carries on by itself."""
import itertools
import logging
import re
import secrets
import threading
import time

import comicvine
import store

log = logging.getLogger("mylar-airdcpp")
MAX_WAITS = 6  # a job waits for a busy ComicVine at most this many times, then fails
MIN_WAIT = 60  # seconds: the shortest wait, and the wait when ComicVine doesn't say until when
KEEP_JOBS = 200  # finished jobs remembered for polling
WAITING = "waiting for ComicVine — resuming ~%s"
STILL_BUSY = "ComicVine is still busy — try again later"
KINDS = ("person", "character", "team")  # what ComicVine.entity fetches
SEARCH_KINDS = KINDS + ("arc",)  # what a name search finds
STUB_BATCH = 100  # ids per stub request, as ComicVine's filter takes them
STUB_PRESS = 10  # stub requests per press of Show: one press must not drain the hour's issue budget
_ID = re.compile(r"[0-9]{1,12}")


class Jobs:
    """Background work the page polls by id ("x<n>-<run>"; run is new each start, so an old page's id isn't
    mistaken for a new job)."""

    def __init__(self, clock=time.time, sleep=time.sleep, inline=False, redact=None):
        """redact: takes secrets (the ComicVine key) out of a failure's text before it is logged or kept; Explore
        sets it to its client's when it is left None."""
        self.clock, self.sleep, self.inline, self.redact = clock, sleep, inline, redact
        self.run = secrets.token_hex(3)
        self._n = itertools.count(1)
        self._jobs, self._lock = {}, threading.Lock()

    def submit(self, label: str, work, reuse: bool = False) -> str:
        """Run work() (which returns a dict) as a job; returns its id at once (inline: after it has finished).
        reuse: when a job with the same label is still running or waiting, return its id and start nothing."""
        with self._lock:
            if reuse:
                for j in self._jobs.values():
                    if j["label"] == label and j["state"] in ("running", "waiting"):
                        return j["id"]
            job_id = "x%d-%s" % (next(self._n), self.run)
            self._jobs[job_id] = {"id": job_id, "label": label, "state": "running", "message": None, "result": None}
            self._prune()
        if self.inline:
            self._run(job_id, work)
        else:
            threading.Thread(target=self._run, args=(job_id, work), name="explore-" + job_id, daemon=True).start()
        return job_id

    def get(self, job_id: str):
        with self._lock:
            j = self._jobs.get(job_id)
            return dict(j) if j else None

    def _set(self, job_id, **kw):
        with self._lock:
            self._jobs[job_id].update(kw)

    def _prune(self):
        done = [k for k, j in self._jobs.items() if j["state"] in ("done", "failed")]
        for k in done[:max(0, len(self._jobs) - KEEP_JOBS)]:
            del self._jobs[k]

    def _run(self, job_id, work):
        waits = 0
        while True:
            try:
                result = work()
            except comicvine.ComicVineBusy as e:
                if waits >= MAX_WAITS:
                    return self._set(job_id, state="failed", message=STILL_BUSY)
                waits += 1
                now = self.clock()
                at = e.resume_at if e.resume_at is not None else now + MIN_WAIT
                wait = max(MIN_WAIT, at - now)
                self._set(job_id, state="waiting", message=WAITING % comicvine._hhmm(now + wait))
                self.sleep(wait)
                self._set(job_id, state="running", message=None)
                continue
            except Exception as e:  # noqa: BLE001 - a job's failure is its answer
                msg = str(e) if isinstance(e, comicvine.ComicVineError) else "%s: %s" % (type(e).__name__, e)
                msg = self.redact(msg) if self.redact else msg
                log.warning("Explore job %s failed: %s", job_id, msg)
                return self._set(job_id, state="failed", message=msg)
            return self._set(job_id, state="done", message=None, result=result)


class Explore:
    ENTITY_STALE = 90 * 86400
    ARC_STALE = 180 * 86400

    def __init__(self, cat, cv, cvdb, fetcher, jobs, clock=time.time):
        self.cat, self.cv, self.cvdb, self.fetcher, self.clock = cat, cv, cvdb, fetcher, clock
        self.jobs = jobs
        if getattr(jobs, "redact", None) is None:
            jobs.redact = self._redact

    def _redact(self, text: str) -> str:
        redact = getattr(self.cv, "_redact", None)
        return redact(text) if redact else text

    def _redacted(self, e) -> str:
        """A failure's text with the ComicVine key taken out, whoever made it."""
        text = str(e) if isinstance(e, comicvine.ComicVineError) else "%s: %s" % (type(e).__name__, e)
        return self._redact(text)

    def _guard(self, work):
        """work, with every failure but a busy ComicVine (which the job waits out; its text isn't shown) turned
        into a ComicVineError whose text is redacted."""
        def run():
            try:
                return work()
            except comicvine.ComicVineBusy:
                raise
            except Exception as e:  # noqa: BLE001 - reported through the job, redacted
                raise comicvine.ComicVineError(self._redacted(e)) from None
        return run

    @staticmethod
    def _check(kind, entity_id):
        if kind not in KINDS:
            raise ValueError("unknown entity kind %r" % (kind,))
        if not _ID.fullmatch(str(entity_id)):
            raise ValueError("not a ComicVine id: %r" % (entity_id,))

    def fetch_entity(self, kind: str, entity_id: str) -> str:
        """Fetch the entity's details and issue list (1 request), then queue roles for the catalogue issues that
        have no details yet. A job; its result is {"queued": n}."""
        self._check(kind, entity_id)
        entity_id = str(entity_id)

        def work():
            try:
                detail = self.cv.entity(kind, entity_id, priority="user")
                self.cvdb.save_entity(detail, self.clock())
            except comicvine.ComicVineBusy:
                raise  # not the entity's fault: the job waits and asks again
            except Exception as e:
                self.cvdb.entity_failed(kind, entity_id, self.clock(), self._redacted(e))
                raise
            g = self.cvdb.entity_groups(kind, entity_id)
            ids = sorted(r["issue_id"] for k in ("have", "wanted", "skipped") for r in g[k] if r["roles"] is None)
            return {"queued": self.fetcher.queue(ids, "explore") if ids and self.fetcher is not None else 0}
        return self.jobs.submit("%s %s" % (kind, entity_id), self._guard(work))

    def entity_view(self, kind: str, entity_id: str):
        """What the entity page shows, or None when the entity isn't known here at all."""
        e = self.cvdb.entity(kind, entity_id)
        if e is None:
            return None
        groups = self.cvdb.entity_groups(kind, entity_id)
        fetched = e["fetched_at"]
        return {"entity": e, "series": self.cvdb.entity_series(kind, entity_id), "groups": groups,
                "stale": fetched is None or self.clock() - fetched > self.ENTITY_STALE,
                "truncated": fetched is not None and e["listed"] < (e["issue_count"] or 0),
                "roles_pending": sum(1 for k in ("have", "wanted", "skipped") for r in groups[k]
                                     if r["roles"] is None)}

    def fetch_stubs(self, kind: str, entity_id: str) -> str:
        """Fetch short records (series, number, date) for the entity's (or arc's) issues outside the catalogue that have
        none, STUB_BATCH per request and at most STUB_PRESS requests (the rest wait for the next press), at "explore"
        priority so user and filing keep their share. Each batch is saved as it arrives, so a busy wait never asks
        twice. An id ComicVine doesn't answer for gets an empty record, so it isn't asked for again. A press while
        the same group's job runs gets that job. A job; its result is {"fetched": n}."""
        if kind == "arc":
            if not _ID.fullmatch(str(entity_id)):
                raise ValueError("not a ComicVine id: %r" % (entity_id,))
        else:
            self._check(kind, entity_id)
        entity_id = str(entity_id)
        fetched = [0]

        def work():
            self._stubs(kind, entity_id, fetched)
            return {"fetched": fetched[0]}
        return self.jobs.submit("stubs %s %s" % (kind, entity_id), self._guard(work), reuse=True)

    def _stubs(self, kind, entity_id, fetched, priority="explore"):
        todo = self.cvdb.missing_without_stub(kind, entity_id)[:STUB_BATCH * STUB_PRESS]
        for i in range(0, len(todo), STUB_BATCH):
            batch = todo[i:i + STUB_BATCH]
            stubs = self.cv.issues_by_ids(batch, priority=priority)
            got = {s["issue_id"] for s in stubs}
            self.cvdb.save_stubs(stubs + [{"issue_id": x} for x in batch if x not in got], self.clock())
            fetched[0] += len(stubs)

    def fetch_arc(self, arc_id: str, priority: str = "user") -> str:
        """Fetch a story arc's name and its issues in ComicVine's order (1 request). A job; its result is
        {"members": n}."""
        if not _ID.fullmatch(str(arc_id)):
            raise ValueError("not a ComicVine id: %r" % (arc_id,))
        arc_id = str(arc_id)

        def work():
            try:
                arc = self.cv.story_arc(arc_id, priority=priority)
                self.cvdb.save_arc(arc, self.clock())
            except comicvine.ComicVineBusy:
                raise
            except Exception as e:
                self.cvdb.arc_failed(arc_id, self.clock(), self._redacted(e))
                raise
            return {"members": len(arc.get("issue_ids") or [])}
        return self.jobs.submit("arc %s" % arc_id, self._guard(work))

    def want_arc(self, arc_id: str, add_series, want) -> str:
        """Want missing: every issue of the story arc that the library doesn't have becomes Wanted. A series the
        arc needs that isn't in the catalogue is added first, its other issues Skipped (add_series(volume_id); one
        already here is fine). Then each arc issue still skipped is wanted (want(comic_id, [(issue_id, annual)])
        returns how many changed). Issues with no details yet can't be placed in a series and are counted. A job;
        its result says what happened, with any series that couldn't be added."""
        if not _ID.fullmatch(str(arc_id)):
            raise ValueError("not a ComicVine id: %r" % (arc_id,))
        aid = str(arc_id)

        def members():
            v = self.cvdb.arc_view(aid)
            if v is None:
                raise comicvine.ComicVineError("That story arc isn't known here yet: open it in Explore first")
            return v["members"]
        return self.jobs.submit("want arc %s" % aid, self._guard(lambda: self._want(members, add_series, want)))

    def want_list(self, list_id: int, members, add_series, want) -> str:
        """want_arc for a reading list (members() gives its items): ComicVine is first asked which series its issues are in."""
        def work():
            if comicvine.ready(self.cv):
                self._stubs("list", list_id, [0], "user")
            return self._want(members, add_series, want)
        return self.jobs.submit("want list %s" % list_id, self._guard(work), reuse=True)

    def bring(self, name, work) -> str:
        """A job that brings a reading order in from elsewhere."""
        return self.jobs.submit(name, self._guard(work), reuse=True)

    def _want(self, members, add_series, want) -> dict:
        need = {}
        for m in members():
            if m["group"] == "missing" and m["volume_id"]:
                need.setdefault(m["volume_id"], m["series"] or m["volume_id"])
        have, added, failed = set(self.cat.comics_info()), [], []
        for vid, name in need.items():
            if vid in have:
                continue
            try:
                add_series(vid)
                added.append(name)
            except Exception as e:  # noqa: BLE001 - one series failing never stops the rest
                if getattr(e, "status", None) != 409:  # 409: it's here after all
                    failed.append("%s: %s" % (name, self._redacted(e) if not hasattr(e, "status") else e))
        per, no_details = {}, 0
        for m in members():
            if m["group"] == "skipped":
                per.setdefault(m["comic_id"], []).append((m["issue_id"], bool(m["annual"])))
            elif m["group"] == "missing" and not m["volume_id"]:
                no_details += 1
        wanted = 0
        for cid, keys in per.items():
            try:
                wanted += want(cid, keys)
            except Exception as e:  # noqa: BLE001
                failed.append("%s: %s" % (self.cat.series_label(cid), self._redacted(e)))
        return {"wanted": wanted, "added": added, "no_details": no_details, "failed": failed}

    def arc_view(self, arc_id: str):
        """What the arc page shows (cvdb's arc_view and whether it is stale), or None when the arc isn't known."""
        v = self.cvdb.arc_view(arc_id)
        if v is None:
            return None
        fetched = (v["arc"] or {}).get("fetched_at")
        v["stale"] = fetched is None or self.clock() - fetched > self.ARC_STALE
        return v

    def fetch_series(self, comic_id: str) -> str:
        """Fetch one series' credits now (1 request, the volume pass's lookup at "user" priority) so its tag bar
        fills without waiting for the pass. A job; its result is {"people": n, "characters": n}."""
        if not _ID.fullmatch(str(comic_id)):
            raise ValueError("not a ComicVine id: %r" % (comic_id,))
        comic_id = str(comic_id)

        def work():
            try:
                credits = self.cv.volume_credits(comic_id, priority="user")
                self.cvdb.save_volume_credits(comic_id, credits, self.clock())
            except comicvine.ComicVineBusy:
                raise
            except Exception as e:
                self.cvdb.volume_failed(comic_id, self.clock(), self._redacted(e))
                raise
            # a volume's credits carry no roles: its issues' details do, so queue those it lacks
            ids = self.cvdb.series_issue_ids(comic_id)
            queued = self.fetcher.queue(ids, "explore") if ids and self.fetcher is not None else 0
            return {"people": len(credits.get("person") or []), "characters": len(credits.get("character") or []),
                    "queued": queued}
        return self.jobs.submit("series %s" % comic_id, self._guard(work), reuse=True)

    FIRSTS_BATCH = 100

    def fill_firsts(self) -> str:
        """Ask ComicVine where every character, team and story arc credited in the library first appeared, 100
        per request at "bulk" priority (so a person's own lookups keep their share). Each batch is saved as it
        arrives, so a wait for budget never asks twice and a later press carries on. A press while it runs gets the
        running job. A job; its result is {"checked": n, "found": n}."""
        done = {"checked": 0, "found": 0}

        def work():
            for kind in self.cvdb.FIRST_KINDS:
                todo = self.cvdb.firsts_todo(kind)
                for i in range(0, len(todo), self.FIRSTS_BATCH):
                    batch = todo[i:i + self.FIRSTS_BATCH]
                    rows = self.cv.first_appearances(kind, batch, priority="bulk")
                    self.cvdb.save_firsts(kind, batch, rows, self.clock())
                    done["checked"] += len(batch)
                    done["found"] += sum(1 for r in rows if r.get("first_issue_id"))
            return dict(done)
        return self.jobs.submit("first appearances", self._guard(work), reuse=True)

    def firsts_status(self) -> dict:
        return {"todo": store.remembered(getattr(self.cvdb, "db_path", None), "firsts_todo", self.cvdb.firsts_todo_count)}

    def search_cv(self, q: str, kind: "str | None" = None) -> list:
        """Search ComicVine (1 request), keeping the names found: story arcs by name when kind is "arc" (ComicVine's
        /search never finds arcs), else people, characters and teams."""
        if kind == "arc":
            results = self.cv.search_arcs(q, priority="user")
        else:
            results = self.cv.search_entities(q, priority="user")
        self.cvdb.save_names(results, self.clock())
        return results
