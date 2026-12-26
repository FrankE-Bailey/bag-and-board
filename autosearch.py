"""Automatic search: on a schedule, search the Wanted issues most worth a try and download the best picks, within a
daily limit and only while the staging drive has room (spec: docs/specs/2026-12-24-mylar-parity-core-design.md, 3)."""
import datetime
import logging
import shutil
import time

import activity
from catalogue import CatalogueError

log = logging.getLogger(__name__)

DEFAULTS = {"auto_search": True, "auto_every_hours": 6, "auto_batch": 40, "auto_daily_downloads": 60,
            "min_free_gb": 5, "rss_every_minutes": 15, "rss_digital_only": True}


def setting(cat, key):
    try:
        return cat.settings_get(key, DEFAULTS[key])
    except CatalogueError:
        return DEFAULTS[key]


def midnight(t: float) -> float:
    """Local midnight at the start of the day t falls in."""
    d = datetime.datetime.fromtimestamp(t)
    return datetime.datetime(d.year, d.month, d.day).timestamp()


class Gate:
    """Every download automatic search or the RSS watch queues comes through here: never an issue already on its
    way, never past the day's limit (checked before each one, counted in the database so a restart keeps it),
    never when the staging drive is short of space. Variant covers are left for a person to fetch."""

    def __init__(self, cat, dm, staging, feed=None, wall=time.time, free_bytes=None):
        self.cat, self.dm, self.staging = cat, dm, staging
        self.feed = feed or activity.FEED
        self.wall = wall
        self.free_bytes = free_bytes or (lambda p: shutil.disk_usage(p).free)
        self._said = {}  # what -> the day it was last said, so each stop is said once a day

    def today_count(self) -> int:
        return self.cat.auto_queued_since(midnight(self.wall()))

    def _say_once(self, what, msg):
        day = midnight(self.wall())
        if self._said.get(what) != day:
            self._said[what] = day
            self.feed.add("auto", msg, level="warn")

    def check(self, issue_id):
        """None when one more automatic download may go, else why not."""
        if self.dm.in_pipeline(issue_id):
            return "already on its way"
        cap = int(setting(self.cat, "auto_daily_downloads"))
        if self.today_count() >= cap:
            self._say_once("cap", "Automatic downloads: today's limit of %d is reached — they start again after "
                                  "midnight (Settings → Searching)" % cap)
            return "today's limit of %d automatic downloads is reached" % cap
        need = float(setting(self.cat, "min_free_gb"))
        try:
            free = self.free_bytes(self.staging)
        except OSError as e:
            return "can't see the staging drive's free space: %s" % e
        if free < need * 1e9:
            self._say_once("space", "Automatic downloads paused: the staging drive has %.1f GB free, under the %g GB "
                                    "set in Settings → Searching" % (free / 1e9, need))
            return "the staging drive has less than %g GB free" % need
        return None

    def _record(self, res, issue_id, source, how):
        if res.get("ok"):
            self.cat.record_auto_download(self.wall(), issue_id, source, how)
        return res

    def queue(self, job_id, rids, how="auto") -> list:
        """A scheduled job's picks, one at a time."""
        out = []
        for rid in rids:
            try:
                name, _, iss = self.dm.runner.lookup(job_id, rid)
            except KeyError:
                out.append(dict(rid=rid, issue_id=None, ok=False, error="Result not found"))
                continue
            if iss.get("variant"):
                out.append(dict(rid=rid, issue_id=iss["issue_id"], ok=False, error="variant covers are left for you"))
                continue
            why = self.check(iss["issue_id"])
            if why:
                out.append(dict(rid=rid, issue_id=iss["issue_id"], ok=False, error=why))
                continue
            out.append(self._record(self.dm.queue(job_id, [rid])[0], iss["issue_id"], name, how))
        return out

    def queue_hit(self, name, hit, iss, how) -> dict:
        """One result found without a search job (the RSS watch, a retry)."""
        why = self.check(iss["issue_id"])
        if why:
            return dict(rid=hit.rid, issue_id=iss["issue_id"], ok=False, error=why)
        return self._record(self.dm.queue_hit(name, hit, iss), iss["issue_id"], name, how)


FIRST_RUN_AFTER = 600  # seconds after startup before the first run
MAX_SERIES = 8  # series per run: one scheduled job each
CHECK_EVERY = 60


def choose(cands, batch, max_series=MAX_SERIES) -> list:
    """[(comic_id, [issues])] from candidates best first: at most batch issues from at most max_series series,
    each series' issues together, series in the order their best issue came."""
    groups, n = {}, 0
    for i in cands:
        if n >= batch:
            break
        cid = i["comic_id"]
        if cid not in groups:
            if len(groups) >= max_series:
                continue
            groups[cid] = []
        groups[cid].append(i)
        n += 1
    return list(groups.items())


def _label(i):
    return ("Annual " if i.get("annual") else "") + str(i["number"])


class AutoSearch:
    """Every auto_every_hours (from the last run's start, kept in meta so a restart neither resets the schedule nor
    runs at once; never sooner than FIRST_RUN_AFTER after startup): pick the issues most worth a search and submit
    one scheduled Smart Search per series, whose best picks download through the Gate."""

    def __init__(self, cat, runner, feed=None, today=None, annuals_on=True, wall=time.time, can_search=None):
        self.cat, self.runner = cat, runner
        self.feed = feed or activity.FEED
        self.today = today or (lambda: datetime.date.today().isoformat())
        self.annuals_on, self.wall = annuals_on, wall
        self.can_search = can_search or (lambda: True)
        self.started = wall()
        self.thread, self._failed = None, None

    # --- schedule --------------------------------------------------------
    def _last(self):
        try:
            return self.cat.settings_get("auto_last", None)
        except CatalogueError:
            return None

    def next_at(self) -> float:
        last = self._last()
        earliest = self.started + FIRST_RUN_AFTER
        if not last:
            return earliest
        return max(earliest, last["at"] + float(setting(self.cat, "auto_every_hours")) * 3600)

    def busy(self) -> bool:
        """The last run's searches haven't all finished: the next waits for them."""
        ids = set((self._last() or {}).get("jobs") or [])
        return any(j.get("state") in ("queued", "running") for jid, j in list(self.runner.jobs.items()) if jid in ids)

    def due(self) -> bool:
        return bool(setting(self.cat, "auto_search")) and self.wall() >= self.next_at() and not self.busy()

    # --- a run -----------------------------------------------------------
    def pick(self):
        batch = int(setting(self.cat, "auto_batch"))
        cands = self.cat.auto_candidates(self.today(), self.annuals_on, self.wall(), batch * 5)
        return choose(cands, batch)

    def run_once(self) -> dict:
        """One run now: what it searched. The schedule counts from here."""
        now = self.wall()
        groups = self.pick()
        jobs = []
        for cid, issues in groups:
            main = [i for i in issues if not i["annual"]] or issues
            jobs.append(self.runner.submit(cid, main[0]["series"], issues, auto=True, smart=True, scheduled=True))
        n = sum(len(g[1]) for g in groups)
        last = dict(at=now, searched=n, series=len(groups), jobs=jobs)
        self.cat.settings_set("auto_last", last)
        self.feed.add("auto", "Automatic search: %s" % (
            "%d issue%s in %d series" % (n, "" if n == 1 else "s", len(groups)) if groups else "nothing to search for now"),
            ["%s: %s" % (issues[0]["series"], ", ".join("#" + _label(i) for i in issues)) for _, issues in groups])
        return last

    def status(self) -> dict:
        last = self._last()
        if last:
            last = dict(last, queued=self.cat.auto_queued_since(last["at"], "auto"))
        return dict(on=bool(setting(self.cat, "auto_search")), every_hours=setting(self.cat, "auto_every_hours"),
                    next_at=self.next_at(), busy=self.busy(), last=last,
                    preview=[dict(comic_id=cid, series=issues[0]["series"], numbers=[_label(i) for i in issues])
                             for cid, issues in self.pick()])

    # --- the thread ------------------------------------------------------
    def start(self):
        import threading
        self.thread = threading.Thread(target=self._loop, daemon=True, name="auto-search")
        self.thread.start()

    def _loop(self):
        while True:
            time.sleep(CHECK_EVERY)
            try:
                if self.due() and self.can_search():
                    self.run_once()
                self._failed = None
            except Exception as e:  # noqa: BLE001 - never stop the thread; say each new failure once
                log.exception("automatic search failed")
                msg = str(e) or type(e).__name__
                if msg != self._failed:
                    self._failed = msg
                    self.feed.add("auto", "Automatic search failed: %s — trying again next time" % msg, level="error")
