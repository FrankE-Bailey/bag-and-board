"""Automatic search: on a schedule, search the Wanted issues most worth a try and download the best picks, within a
daily limit and only while the staging drive has room (spec: docs/specs/2026-12-24-mylar-parity-core-design.md, 3)."""
import datetime
import logging
import shutil
import time

import activity
import library_index
import store
from catalogue import CatalogueError, _with_shape

log = logging.getLogger(__name__)

DEFAULTS = {"auto_search": True, "auto_every_hours": 6, "auto_batch": 40, "auto_daily_downloads": 60,
            "min_free_gb": 5, "rss_every_minutes": 15, "rss_digital_only": True, "stall_hours": 12,
            "auto_upgrade": False, "auto_upgrade_batch": 10, "auto_upgrade_daily": 10}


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
    never when the staging drive is short of space. Digital copies of scans (issues with upgrade_from) have a daily limit
    of their own. Variant covers are left for a person to fetch."""

    def __init__(self, cat, dm, staging, feed=None, wall=time.time, free_bytes=None):
        self.cat, self.dm, self.staging = cat, dm, staging
        self.feed = feed or activity.FEED
        self.wall = wall
        self.free_bytes = free_bytes or (lambda p: shutil.disk_usage(p).free)
        self._said = {}  # what -> the day it was last said, so each stop is said once a day
        self._again = set()  # issues whose download was cancelled to be found elsewhere

    def today_count(self) -> int:
        """Today's automatic downloads of missing issues; upgrades are counted by themselves."""
        t = midnight(self.wall())
        return self.cat.auto_queued_since(t) - self.cat.auto_queued_since(t, "upgrade")

    def upgrades_today(self) -> int:
        return self.cat.auto_queued_since(midnight(self.wall()), "upgrade")

    def replacing(self, issue_id):
        """The next download of this issue takes the place of one cancelled here: the daily limits don't stop or count it."""
        self._again.add(issue_id)

    def _say_once(self, what, msg):
        day = midnight(self.wall())
        if self._said.get(what) != day:
            self._said[what] = day
            self.feed.add("auto", msg, level="warn")

    def check(self, issue_id, upgrade=False):
        """None when one more automatic download may go, else why not."""
        if self.dm.in_pipeline(issue_id):
            return "already on its way"
        cap = int(setting(self.cat, "auto_upgrade_daily" if upgrade else "auto_daily_downloads"))
        again = issue_id in self._again
        if upgrade and not again and self.upgrades_today() >= cap:
            return "today's limit of %d automatic upgrades is reached" % cap
        if not upgrade and not again and self.today_count() >= cap:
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

    def _record(self, res, issue_id, source, how, iss):
        if res.get("ok") and issue_id in self._again:
            self._again.discard(issue_id)
        elif res.get("ok"):
            run = self.cat.settings_get("auto_session", None) if how in ("auto", "upgrade") else None
            self.cat.record_auto_download(self.wall(), issue_id, source, how, iss, run)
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
            why = self.check(iss["issue_id"], bool(iss.get("upgrade_from")))
            if why:
                out.append(dict(rid=rid, issue_id=iss["issue_id"], ok=False, error=why))
                continue
            out.append(self._record(self.dm.queue(job_id, [rid])[0], iss["issue_id"], name,
                                    "upgrade" if iss.get("upgrade_from") else how, iss))
        return out

    def queue_hit(self, name, hit, iss, how) -> dict:
        """One result found without a search job (the RSS watch, a retry)."""
        up = bool(iss.get("upgrade_from"))
        why = self.check(iss["issue_id"], up)
        if why:
            return dict(rid=hit.rid, issue_id=iss["issue_id"], ok=False, error=why)
        return self._record(self.dm.queue_hit(name, hit, iss), iss["issue_id"], name, "upgrade" if up else how, iss)


FIRST_RUN_AFTER = 600  # seconds after startup before the first run
MAX_SERIES = 8  # series per run: one scheduled job each
CHECK_EVERY = 60
MAX_UPGRADE_SERIES = 3
UPGRADE_WAIT = 30 * 86400  # seconds before the same scan is looked for again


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


def upgrade_issues(scans, volume, shape) -> list:
    """A series' scans (library.scans) as issues to search for a digital copy of."""
    return [_with_shape(dict(issue_id=i["issue_id"], comic_id=i["comic_id"], series=i["series"], number=i["number"],
                             year=i["year"], annual=i["annual"], volume=None if i["annual"] else volume,
                             status="Scan · %d px" % i["height"], height=i["height"], upgrade_from=i["path"]), shape)
            for i in scans]


def names(labels, most=12) -> str:
    return ", ".join(labels[:most]) + (" and %d more" % (len(labels) - most) if len(labels) > most else "")


def _label(i):
    return ("Annual " if i.get("annual") else "") + str(i["number"])


class AutoSearch:
    """Every auto_every_hours (from the last run's start, kept in meta so a restart neither resets the schedule nor
    runs at once; never sooner than FIRST_RUN_AFTER after startup): pick the issues most worth a search and submit
    one scheduled Smart Search per series, whose best picks download through the Gate. With auto_upgrade on, a few of
    the issues had only as scans are searched too, for a digital copy. When a run's searches are done, one report says
    what it got and what it couldn't find."""

    def __init__(self, cat, runner, feed=None, today=None, annuals_on=True, wall=time.time, can_search=None,
                 scans=None):
        self.cat, self.runner, self.scans = cat, runner, scans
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

    def on(self) -> bool:
        return bool(setting(self.cat, "auto_search")) or self.upgrading()

    def upgrading(self) -> bool:
        return self.scans is not None and bool(setting(self.cat, "auto_upgrade"))

    def due(self) -> bool:
        return self.on() and self.wall() >= self.next_at() and not self.busy()

    # --- a run -----------------------------------------------------------
    def pick(self):
        batch = int(setting(self.cat, "auto_batch"))
        cands = self.cat.auto_candidates(self.today(), self.annuals_on, self.wall(), batch * 5)
        return choose(cands, batch)

    def pick_upgrades(self) -> list:
        """[(comic_id, [issues])]: the scans to look for a digital copy of, never looked for first (series still coming
        out lately before old ones, whose digital copies are rarer), then the longest since. Not a paused series', nor a
        bundle's: its file holds other issues. None once today's limit is reached."""
        if not self.upgrading():
            return []
        now = self.wall()
        if self.cat.auto_queued_since(midnight(now), "upgrade") >= int(setting(self.cat, "auto_upgrade_daily")):
            return []
        paused, bundled = self.cat.not_to_upgrade()
        done, newest, cands = self.cat.upgrade_searched(), {}, []
        for i in self.scans():
            newest[i["comic_id"]] = max(newest.get(i["comic_id"], 0), i["year"] or 0)
            at = done.get((i["issue_id"], 1 if i["annual"] else 0))
            if i["comic_id"] in paused or (at is not None and now - at < UPGRADE_WAIT) or library_index._key(i["path"]) in bundled:
                continue
            cands.append((at or 0, i))
        cands.sort(key=lambda x: (x[0], -newest[x[1]["comic_id"]], x[1]["comic_id"], x[1]["annual"], x[1]["path"].lower()))
        groups = choose([i for _, i in cands], int(setting(self.cat, "auto_upgrade_batch")), MAX_UPGRADE_SERIES)
        return [(cid, upgrade_issues(g, self.cat.series_volume(cid), self.cat.series_shape(cid))) for cid, g in groups]

    def search_these(self, comic_id, issue_ids, annual):
        """A retry: search some issues of a series now, as a scheduled job (after any manual search) that downloads
        its picks."""
        issues = [i for i in self.cat.search_issues(comic_id, list(issue_ids), self.annuals_on, self.today())
                  if bool(i["annual"]) == bool(annual)]
        if issues:
            self.runner.submit(comic_id, issues[0]["series"], issues, auto=True, smart=False, scheduled=True)
        rest = set(issue_ids) - {i["issue_id"] for i in issues}
        if rest and self.scans is not None:  # not missing: it was a digital copy for a scan
            ups = [i for i in self.scans(comic_id) if i["issue_id"] in rest and bool(i["annual"]) == bool(annual)]
            if ups:
                self.runner.submit(comic_id, ups[0]["series"], upgrade_issues(
                    ups, self.cat.series_volume(comic_id), self.cat.series_shape(comic_id)),
                    auto=True, smart=False, scheduled=True, upgrade=True)

    def run_once(self) -> dict:
        """One run now: what it searched. The schedule counts from here."""
        now = self.wall()
        ups = self.pick_upgrades()
        groups = self.pick() if setting(self.cat, "auto_search") or not ups else []
        jobs = []
        self.cat.settings_set("auto_session", now)  # before the searches start: their downloads are logged under it
        for cid, issues in groups:
            main = [i for i in issues if not i["annual"]] or issues
            jobs.append(self.runner.submit(cid, main[0]["series"], issues, auto=True, smart=True, scheduled=True))
        n = sum(len(g[1]) for g in groups)
        for cid, issues in ups:
            jobs.append(self.runner.submit(cid, issues[0]["series"], issues, auto=True, smart=True, scheduled=True, upgrade=True))
        last = dict(at=now, searched=n, series=len(groups), jobs=jobs, upgrades=sum(len(g[1]) for g in ups), reported=not jobs)
        self.cat.settings_set("auto_last", last)
        self.feed.add("auto", "Automatic search: %s" % (
            "%d issue%s in %d series" % (n, "" if n == 1 else "s", len(groups)) if groups else "nothing to search for now"),
            ["%s: %s" % (issues[0]["series"], ", ".join("#" + _label(i) for i in issues)) for _, issues in groups] +
            ["Digital copies of scans, %s: %s" % (issues[0]["series"], ", ".join("#" + _label(i) for i in issues)) for _, issues in ups])
        return last

    def report(self):
        """Once the last run's searches are done and their picks queued: say what it got and what it couldn't find, and
        note which scans were looked for. After a restart mid-run its searches are gone: nothing is said."""
        last = self._last()
        if not last or last.get("reported", True):
            return None
        jobs = [j for j in (self.runner.jobs.get(x) for x in last["jobs"]) if j is not None]
        if any(j.get("state") in ("queued", "running") or not j.get("settled", True) for j in jobs):
            return None
        self.cat.settings_set("auto_last", dict(last, reported=True))
        if not jobs:
            return None
        queued = self.cat.auto_ids_since(last["at"])
        got, upgraded, left, none, unsure = [], [], [], [], 0
        for j in jobs:
            sound = j["state"] == "done" and not j.get("errored")
            for x in j["issues"]:
                i = x["issue"]
                if i.get("sibling"):
                    continue
                name = "%s #%s" % (i["series"], i["number"])
                if i["issue_id"] in queued:
                    (upgraded if j.get("upgrade") else got).append(name)
                elif any(r.get("best") for r in x["results"]):
                    left.append(name)
                elif not sound:
                    unsure += 1
                else:
                    none.append(name + (" (digital)" if j.get("upgrade") else ""))
            if j.get("upgrade") and sound:
                self.cat.record_upgrade_searches([(x["issue"]["issue_id"], x["issue"]["annual"]) for x in j["issues"]], self.wall())
        parts = []
        if got:
            parts.append("Downloading %d: %s" % (len(got), names(got)))
        if upgraded:
            parts.append("Digital copies for %d scan%s: %s" % (len(upgraded), "" if len(upgraded) == 1 else "s", names(upgraded)))
        if not got and not upgraded:
            parts.append("Nothing new to download")
        if left:
            parts.append("Found but not downloaded (already on its way, or a limit was reached): %s" % names(left))
        if none:
            parts.append("Not found: %s" % names(none))
        if unsure:
            parts.append("%d couldn't be searched properly" % unsure)
        msg = "Automatic search is done. " + ". ".join(parts) + "."
        self.feed.add("auto", msg, event="auto_report")
        return msg

    def status(self) -> dict:
        last = self._last()
        # what's next moves with the time too: a minute old is near enough to show
        kept = lambda what, work: store.remembered(getattr(self.cat, "path", None), ("auto", what, self.today()), work, lasts=60)  # noqa: E731
        if last:
            last = dict(last, queued=self.cat.auto_queued_since(last["at"], "auto"),
                        upgraded=self.cat.auto_queued_since(last["at"], "upgrade"))
        return dict(on=self.on(), every_hours=setting(self.cat, "auto_every_hours"),
                    next_at=self.next_at(), busy=self.busy(), last=last,
                    preview=[dict(comic_id=cid, series=issues[0]["series"], numbers=[_label(i) for i in issues])
                             for cid, issues in (kept("pick", self.pick) if setting(self.cat, "auto_search") or not self.upgrading() else [])],
                    upgrades=[dict(comic_id=cid, series=issues[0]["series"], numbers=[_label(i) for i in issues])
                              for cid, issues in kept("upgrades", self.pick_upgrades)])

    # --- the thread ------------------------------------------------------
    def start(self):
        import threading
        self.thread = threading.Thread(target=self._loop, daemon=True, name="auto-search")
        self.thread.start()

    def _loop(self):
        while True:
            time.sleep(CHECK_EVERY)
            try:
                self.report()
                if self.due() and self.can_search():
                    self.run_once()
                self._failed = None
            except Exception as e:  # noqa: BLE001 - never stop the thread; say each new failure once
                log.exception("automatic search failed")
                msg = str(e) or type(e).__name__
                if msg != self._failed:
                    self._failed = msg
                    self.feed.add("auto", "Automatic search failed: %s — trying again next time" % msg, level="error")


# --- failed downloads ------------------------------------------------------
import re  # noqa: E402

# what filing says when the downloaded file itself is broken (filing.FilingError's wording)
_RELEASE = re.compile(r"is damaged|holds no pages|is empty$|holds no comic|can't be opened|is password-protected|"
                      r"^unpacking .* failed|it's only one story from the issue|"
                      r"which Bag & Board can't open$|which is switched off in Settings")
# and when it's our side: these never make a release bad, even beside a release fault
_OURS = re.compile(r"unrar isn't installed|already in staging|both in staging|no library folder|isn't in the catalogue|"
                   r"^filing failed|staging folder|errno|permission|disk|recycle|space", re.I)
RETRIES_A_DAY = 3


def release_fault(why: str, from_source: bool = False) -> bool:
    """Whether a failed download was the release's own fault (so it's never picked again for that issue): the
    source said it failed (a DC bundle, SAB's verify or unpack, an Easynews transfer), or every reason filing
    gave is about the file being broken. Our own trouble (unrar missing, staging, disk, Recycle Bin) never is."""
    if from_source:
        return True
    parts = [p.strip() for p in (why or "").split(";") if p.strip()]
    if not parts or any(_OURS.search(p) for p in parts):
        return False
    return all(_RELEASE.search(p) for p in parts)


class Retrier:
    """A download that failed through the release's fault (or stalled): its slot is cleared (the file to the Recycle
    Bin, the source's entry removed, the row dropped), then the job's next-best result is queued through the gate;
    with no job, no other result, or a search gone stale, a one-issue scheduled search goes in at once. At most
    RETRIES_A_DAY a day per issue; after that it waits for its normal turn."""

    def __init__(self, cat, dm, runner, gate, feed=None, wall=time.time, search_again=None):
        self.cat, self.dm, self.runner, self.gate = cat, dm, runner, gate
        self.feed = feed or activity.FEED
        self.wall, self.search_again = wall, search_again
        self.tries = {}  # (issue_id, local midnight) -> retries today

    def slow(self, rows):
        """Downloads [(item, why)] cancelled because everyone who has them has a long queue: searched for again, one
        search a series, up to RETRIES_A_DAY a day per issue. The Soulseek users left out don't come up again."""
        again = {}
        for item, why in rows:
            iid, annual = item["issue_id"], bool(item.get("annual"))
            who = "%s #%s" % (item.get("series") or "issue", item.get("number") or iid)
            self.dm.clear_slot(iid)
            day = ("long queue", iid, midnight(self.wall()))
            if self.tries.get(day, 0) >= RETRIES_A_DAY:
                self.feed.add("auto", "%s: %s — searched again %d times today already, so it waits for its normal turn" % (
                    who, why, RETRIES_A_DAY))
                continue
            self.tries[day] = self.tries.get(day, 0) + 1
            self.feed.add("auto", "%s: %s — cancelled, and searching for it again" % (who, why))
            self.gate.replacing(iid)
            again.setdefault((item["comic_id"], annual), []).append(iid)
        if self.search_again is not None:
            for (cid, annual), iids in again.items():
                self.search_again(cid, iids, annual)

    def failed(self, item, why, bad=True):
        iid, annual = item["issue_id"], bool(item.get("annual"))
        who = "%s #%s" % (item.get("series") or "issue", item.get("number") or iid)
        # the users who had it couldn't send it: another source, or another day, still can
        nobody = item.get("src") == "soulseek" and why.startswith("Soulseek: ")
        if bad and not nobody and item.get("name"):  # a row rebuilt after a restart may not know its file
            self.cat.record_bad_release(iid, annual, item.get("name") or "", item.get("src") or "", why, self.wall())
        self.dm.clear_slot(iid)
        day = (iid, midnight(self.wall()))
        if self.tries.get(day, 0) >= RETRIES_A_DAY:
            self.feed.add("auto", "%s: %d retries today already — it waits for its normal turn" % (who, RETRIES_A_DAY))
            return
        self.tries[day] = self.tries.get(day, 0) + 1
        nxt = None
        if item.get("job_id"):
            skip = {("soulseek", (item.get("name") or "").lower())} if nobody else set()
            nxt = self.runner.next_result(item["job_id"], iid, self.cat.bad_releases(iid, annual), skip)
        if nxt is not None:
            name, hit, iss = nxt
            res = self.gate.queue_hit(name, hit, dict(iss, result_name=hit.name), "retry")
            if res.get("ok"):
                self.feed.add("auto", "%s: %s — trying the next result, %s" % (who, why, hit.name))
                return
            if not re.search("expired|is banned|long queue", res.get("error") or "", re.I):
                self.feed.add("auto", "%s: %s — the next result couldn't be queued: %s" % (who, why, res.get("error")))
                return
        self.feed.add("auto", "%s: %s — searching for it again" % (who, why))
        if self.search_again is not None:
            self.search_again(item["comic_id"], [iid], annual)
