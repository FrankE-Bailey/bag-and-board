"""Search jobs: one paced AirDC++ hub search per missing issue, results scored and grouped by issue."""
import itertools
import logging
import queue
import re
import secrets
import threading
import time

import activity
import config
import matcher
from airdcpp import AirDCError

log = logging.getLogger(__name__)


def patterns(series: str, number: str) -> list:
    q = matcher.query_name(series)
    out = []
    if re.fullmatch(r"\d+", number):
        out.append("%s %03d" % (q, int(number)))
    out += ["%s %s" % (q, number), "%s #%s" % (q, number)]
    return list(dict.fromkeys(out))


def seed_patterns(series: str, year: int) -> list:
    """Smart Search seeds: one search for a whole cover year, official digital releases first."""
    q = matcher.query_name(series)
    return ["%s %d digital empire" % (q, year), "%s %d" % (q, year)]


SEED_RESULTS = 500  # a busy series in a busy year can pass the usual 200


class JobRunner:
    def __init__(self, airdc, gap: float, collect_wait: float, sleep=time.sleep, clock=time.monotonic, feed=None,
                 weights=None, on_searched=None):
        # on_searched(comic_id, [(issue_id, annual, found)]): a finished search's outcome per issue (dead ends)
        self.on_searched = on_searched
        self.feed = feed or activity.FEED
        self.weights = dict(config.SCORING_DEFAULTS, **(weights or {}))
        self.autopick = None  # (job_id, rids) -> results, set to DownloadManager.queue once that exists
        self.airdc, self.gap, self.collect_wait = airdc, gap, collect_wait
        self.sleep, self.clock = sleep, clock
        self.jobs = {}
        self.lock = threading.Lock()
        self.q = queue.Queue()
        self.ids = itertools.count(1)
        self.run = secrets.token_hex(3)  # in every job id, so ids from before a restart never match new jobs
        self.next_allowed = None
        self.thread = None

    # --- public ----------------------------------------------------------
    def start(self):
        self.thread = threading.Thread(target=self._loop, daemon=True, name="search-jobs")
        self.thread.start()

    def submit(self, comic_id: str, series: str, issues: list, auto: bool = False, smart: bool = False,
               upgrade: bool = False) -> str:
        """smart: Smart Search — results that also match a later issue of this job fill that issue in,
        and it skips its own search. upgrade: Upgrade mode — only digital releases count as matches."""
        jid = "j%d-%s" % (next(self.ids), self.run)
        job = dict(id=jid, comic_id=comic_id, series=series, state="queued", error=None, cancel=False, auto=auto,
                   smart=smart, upgrade=upgrade,
                   progress=dict(done=0, total=len(issues), current=None), instances=[],
                   issues=[dict(issue=i, query=None, results=[], hidden=0, rows={}) for i in issues])
        with self.lock:
            # The page follows one search at a time: a new search replaces any unfinished one (it would only
            # hold up the queue unseen) and any earlier one for the same series. Finished ones for other
            # series stay, so their picks can still be downloaded.
            for old in self.jobs.values():
                if old["state"] in ("queued", "running") or (old["comic_id"] == comic_id and old["state"] == "done"):
                    old["cancel"] = True
                    if old["state"] in ("queued", "running"):
                        self.feed.add("search", "Stopping the %s search (%s) — a new search replaces it"
                                      % (old["series"], old["state"]))
                    if old["state"] != "running":  # the worker cleans up a running job itself
                        old["state"] = "cancelled"
                        self._drop_instances(old)
            self.jobs[jid] = job
        self.feed.add("search", "Queued %ssearch %s: %s, %d issue%s" % ("Smart " if smart else "", jid, series, len(issues),
                                                                       "" if len(issues) == 1 else "s"),
                      ["#%s %s" % (i["number"], i["status"]) for i in issues])
        self.q.put(jid)
        return jid

    def get(self, job_id: str):
        with self.lock:
            j = self.jobs.get(job_id)
            if j is None:
                return None
            progress = dict(j["progress"])
            held_until = progress.pop("held_until", None)
            progress["held"] = max(0, round(held_until - self.clock())) if held_until else 0
            return dict(
                id=j["id"], comic_id=j["comic_id"], state=j["state"], error=j["error"], progress=progress,
                issues=[dict(issue_id=x["issue"]["issue_id"], number=x["issue"]["number"],
                             status=x["issue"]["status"], annual=x["issue"]["annual"], query=x["query"],
                             results=[dict(r) for r in x["results"]], hidden=x["hidden"]) for x in j["issues"]])

    def lookup(self, job_id: str, rid: str):
        with self.lock:
            j = self.jobs[job_id]
            for x in j["issues"]:
                if rid in x["rows"]:
                    inst, res = rid.split(":", 1)
                    return int(inst), res, dict(x["issue"], result_name=x["rows"][rid]["name"])
        raise KeyError(rid)

    def run_pending(self):
        """Run every queued job on the calling thread (tests, or the worker loop)."""
        while True:
            try:
                jid = self.q.get_nowait()
            except queue.Empty:
                return
            self._run(jid)

    # --- internals -------------------------------------------------------
    def _loop(self):
        while True:
            jid = self.q.get()
            try:
                self._run(jid)
            except Exception:  # keep the worker alive
                log.exception("job %s crashed", jid)

    def _drop_instances(self, job):
        for i in job["instances"]:
            try:
                self.airdc.delete_instance(i)
            except Exception:
                log.warning("could not delete search instance %s", i)
        job["instances"] = []

    def _pause(self, job, seconds):
        """Sleep, but stop as soon as the job is replaced (AirDC++ can hold a search back for minutes)."""
        end = self.clock() + seconds
        while not job["cancel"]:
            left = end - self.clock()
            if left <= 0:
                return
            self.sleep(min(left, 1.0))

    def _wait_turn(self, job):
        if self.next_allowed is not None:
            delay = self.next_allowed - self.clock()
            if delay > 0:
                self._pause(job, delay)

    def _run(self, jid):
        with self.lock:
            job = self.jobs[jid]
            if job["cancel"]:
                return
            job["state"] = "running"
        try:
            if job.get("smart"):
                self._seed(job)
            for n, slot in enumerate(job["issues"]):
                if job["cancel"]:
                    break
                iss = slot["issue"]
                with self.lock:
                    job["progress"].update(current=iss["number"])
                if slot["query"] is None:  # Smart Search may already have filled it from an earlier issue's results
                    self._search_issue(job, slot)
                with self.lock:
                    job["progress"]["done"] = n + 1
            with self.lock:
                if job["cancel"]:
                    job["state"] = "cancelled"
                else:
                    job["state"] = "done"
            if job["cancel"]:
                self._drop_instances(job)
            found = sum(1 for x in job["issues"] if x["results"])
            self.feed.add("search", "Search %s %s: %s — %d of %d issues have matches"
                          % (jid, job["state"], job["series"], found, len(job["issues"])))
            if job["state"] == "done" and self.on_searched and not job.get("upgrade"):
                self._report(job)
            if job["state"] == "done" and job["auto"]:
                self._auto_download(job)
        except Exception as e:  # AirDCError or anything unexpected: never leave a job "running"
            if not isinstance(e, AirDCError):
                log.exception("search job %s failed", jid)
            with self.lock:
                job["state"], job["error"] = "error", str(e) or type(e).__name__
            self.feed.add("search", "Search %s failed: %s" % (jid, job["error"]), level="error")

    def _report(self, job):
        # nothing found means nothing to find only if the hubs were there to ask: after an outage, record nothing
        try:
            st = self.airdc.status()
        except Exception:  # noqa: BLE001
            st = "unreachable"
        if st != "ok":
            self.feed.add("search", "Search %s: AirDC++ says %s, so its empty results don't count towards dead ends"
                          % (job["id"], st))
            return
        out = [(x["issue"]["issue_id"], bool(x["issue"].get("annual")), bool(x["results"]))
               for x in job["issues"] if x["query"] is not None]
        try:
            self.on_searched(job["comic_id"], out)
        except Exception:  # noqa: BLE001 - recording outcomes must never fail the search
            log.exception("search outcomes for %s not recorded", job["id"])

    def _auto_download(self, job):
        with self.lock:
            rids = [r["rid"] for x in job["issues"] for r in x["results"] if r["best"]]
        if not rids or self.autopick is None:
            return
        out = self.autopick(job["id"], rids)
        bad = [x for x in out if not x["ok"]]
        names = {r["rid"]: r["name"] for x in job["issues"] for r in x["results"] if r["best"]}
        self.feed.add("download", "Auto-download %s: queued %d of %d best picks" % (job["series"], len(out) - len(bad), len(rids)),
                      ["%s %s%s" % ("✓" if x["ok"] else "✗", names.get(x["rid"], x["rid"]), "" if x["ok"] else " — " + x["error"])
                       for x in out], level="error" if bad else "info")

    def _mark_pick(self, rows):
        """Pick score = digital/Empire points plus "largest" for the biggest file; the best non-trade result,
        ties going to the match score, is the one auto-download takes. Trades/TPBs are never the pick."""
        singles = [x for x in rows if not x["trade"]]
        biggest = max((x["size"] or 0 for x in singles), default=0)
        for x in rows:
            x["pick"] = x.pop("pick_base") + (self.weights["largest"] if not x["trade"] and biggest and x["size"] == biggest else 0)
            x["best"] = False
        if singles:
            max(singles, key=lambda x: (x["pick"], x["score"]))["best"] = True
        for x in rows:
            del x["trade"]

    def _match(self, got, iss, inst, digital_only=False):
        """Score search results against one issue: (matching rows best first, hidden count, activity lines)."""
        rows, hidden, lines = {}, 0, []
        for r in got:
            parsed = matcher.parse_filename(r.name)
            s = matcher.score(parsed, iss["series"], iss["number"], iss.get("year"), r.sources, r.free_slots,
                              iss.get("volume"))
            if digital_only and not matcher.is_digital(r.name):
                s = None
            lines.append((float("-inf"), "✗ %s" % r.name) if s is None
                         else (s, "✓ %4d  %s  (%d src)" % (s, r.name, r.sources)))
            if s is None:
                hidden += 1
                continue
            key = r.tth or r.id
            if key in rows:
                rows[key]["sources"] += r.sources
                continue
            rows[key] = dict(rid="%d:%s" % (inst, r.id), name=r.name, size=r.size, sources=r.sources,
                             free_slots=r.free_slots, score=s, pick_base=matcher.pick_points(parsed, self.weights),
                             trade=matcher.is_trade(r.name))
        self._mark_pick(rows.values())
        return sorted(rows.values(), key=lambda x: -x["score"]), hidden, lines

    def _fill_later(self, job, got, inst, pat) -> list:
        """Smart Search: give each issue of this job not yet searched any of these results that match it."""
        filled = []
        for other in job["issues"]:
            if other["query"] is not None:
                continue
            ordered, hidden, _ = self._match(got, other["issue"], inst, job.get("upgrade"))
            if not ordered:
                continue
            with self.lock:
                other.update(query='from "%s"' % pat, results=ordered, hidden=hidden,
                             rows={x["rid"]: x for x in ordered})
            filled.append("#%s: %d match%s" % (other["issue"]["number"], len(ordered), "" if len(ordered) == 1 else "es"))
        return filled

    def _seed(self, job):
        """Smart Search seeds: before the per-issue searches, one search per cover year with two or more missing
        issues; the plain-year search runs too when the digital one covers under half of that year."""
        years = {}
        for slot in job["issues"]:
            if slot["issue"].get("year"):
                years.setdefault(slot["issue"]["year"], []).append(slot)
        for year in sorted(years):
            slots = years[year]
            if len(slots) < 2:
                continue
            # an upgrade only wants digital releases: the plain-year fallback would only bring scans
            for pat in seed_patterns(job["series"], year)[:1 if job.get("upgrade") else None]:
                if job["cancel"]:
                    return
                self.feed.add("search", "Seed %d: searching hubs for \"%s\"" % (year, pat))
                inst = self._new_instance(job)
                got = self._hub(job, inst, pat, "Seed %d" % year, SEED_RESULTS)
                if got is None:
                    return
                filled = self._fill_later(job, got, inst, pat)
                covered = sum(1 for x in slots if x["query"] is not None)
                self.feed.add("search", "Seed %d \"%s\" → %d results, covered %d of %d missing that year"
                              % (year, pat, len(got), covered, len(slots)), filled)
                if covered * 2 >= len(slots):
                    break

    def _new_instance(self, job):
        inst = self.airdc.create_instance(120)
        with self.lock:
            job["instances"].append(inst)
        return inst

    def _hub(self, job, inst, pat, label, count=200):
        """One paced hub search; its results, or None if the job was replaced meanwhile."""
        self._wait_turn(job)
        if job["cancel"]:
            return None
        qt = self.airdc.hub_search(inst, pat, list(matcher.EXTENSIONS))
        # AirDC++ holds a search back by queue_time to avoid flooding hubs: collect only once it has gone out
        self.next_allowed = self.clock() + qt + self.gap
        if qt:
            self.feed.add("search", "%s: AirDC++ queued the search, sending in %.1f s" % (label, qt))
            with self.lock:
                job["progress"]["held_until"] = self.clock() + qt
        self._pause(job, qt + self.collect_wait)
        with self.lock:
            job["progress"].pop("held_until", None)
        if job["cancel"]:
            # a replaced search's hold says nothing about the next one: AirDC++ reports that one's own
            self.next_allowed = self.clock() + self.gap
            return None
        return self.airdc.results(inst, count)

    def _search_issue(self, job, slot):
        iss = slot["issue"]
        inst = self._new_instance(job)
        for pat in patterns(iss["series"], iss["number"]):
            if job["cancel"]:
                return
            self.feed.add("search", "#%s: searching hubs for \"%s\"" % (iss["number"], pat))
            got = self._hub(job, inst, pat, "#%s" % iss["number"])
            if got is None:
                return
            ordered, hidden, lines = self._match(got, iss, inst, job.get("upgrade"))
            self.feed.add("search", "#%s \"%s\" → %d results, %d match%s"
                          % (iss["number"], pat, len(got), len(ordered), "" if len(ordered) == 1 else "es"),
                          [text for _, text in sorted(lines, key=lambda x: (-x[0], x[1]))])  # best match first
            with self.lock:
                slot.update(query=pat, results=ordered, hidden=hidden, rows={x["rid"]: x for x in ordered})
            if job.get("smart"):
                filled = self._fill_later(job, got, inst, pat)
                if filled:
                    self.feed.add("search", "Smart Search: \"%s\" also covered %d more issue%s — skipping their searches"
                                  % (pat, len(filled), "" if len(filled) == 1 else "s"), filled)
                    if not ordered:  # a new query here would replace the results those issues' picks point to
                        inst = self._new_instance(job)
            if ordered:
                return
