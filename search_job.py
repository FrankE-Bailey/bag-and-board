"""Search jobs: one paced AirDC++ hub search per missing issue, results scored and grouped by issue."""
import itertools
import logging
import queue
import re
import secrets
import threading
import time

import activity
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


class JobRunner:
    def __init__(self, airdc, gap: float, collect_wait: float, sleep=time.sleep, clock=time.monotonic, feed=None):
        self.feed = feed or activity.FEED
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

    def submit(self, comic_id: str, series: str, issues: list) -> str:
        jid = "j%d-%s" % (next(self.ids), self.run)
        job = dict(id=jid, comic_id=comic_id, series=series, state="queued", error=None, cancel=False,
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
        self.feed.add("search", "Queued search %s: %s, %d issue%s" % (jid, series, len(issues), "" if len(issues) == 1 else "s"),
                      ["#%s %s" % (i["number"], i["status"]) for i in issues])
        self.q.put(jid)
        return jid

    def get(self, job_id: str):
        with self.lock:
            j = self.jobs.get(job_id)
            if j is None:
                return None
            return dict(
                id=j["id"], comic_id=j["comic_id"], state=j["state"], error=j["error"], progress=dict(j["progress"]),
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

    def _wait_turn(self):
        if self.next_allowed is not None:
            delay = self.next_allowed - self.clock()
            if delay > 0:
                self.sleep(delay)

    def _run(self, jid):
        with self.lock:
            job = self.jobs[jid]
            if job["cancel"]:
                return
            job["state"] = "running"
        try:
            for n, slot in enumerate(job["issues"]):
                if job["cancel"]:
                    break
                iss = slot["issue"]
                with self.lock:
                    job["progress"].update(current=iss["number"])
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
        except Exception as e:  # AirDCError or anything unexpected: never leave a job "running"
            if not isinstance(e, AirDCError):
                log.exception("search job %s failed", jid)
            with self.lock:
                job["state"], job["error"] = "error", str(e) or type(e).__name__
            self.feed.add("search", "Search %s failed: %s" % (jid, job["error"]), level="error")

    def _search_issue(self, job, slot):
        iss = slot["issue"]
        inst = self.airdc.create_instance(120)
        with self.lock:
            job["instances"].append(inst)
        for pat in patterns(iss["series"], iss["number"]):
            if job["cancel"]:
                return
            self._wait_turn()
            self.feed.add("search", "#%s: searching hubs for \"%s\"" % (iss["number"], pat))
            qt = self.airdc.hub_search(inst, pat, list(matcher.EXTENSIONS))
            # AirDC++ holds a search back by queue_time to avoid flooding hubs: collect only once it has gone out
            self.next_allowed = self.clock() + qt + self.gap
            if qt:
                self.feed.add("search", "#%s: AirDC++ queued the search, sending in %.1f s" % (iss["number"], qt))
            self.sleep(qt + self.collect_wait)
            rows, hidden, lines = {}, 0, []
            got = self.airdc.results(inst)
            for r in got:
                s = matcher.score(matcher.parse_filename(r.name), iss["series"], iss["number"], iss.get("year"),
                                  r.sources, r.free_slots)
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
                                 free_slots=r.free_slots, score=s)
            ordered = sorted(rows.values(), key=lambda x: -x["score"])
            self.feed.add("search", "#%s \"%s\" → %d results, %d match%s"
                          % (iss["number"], pat, len(got), len(ordered), "" if len(ordered) == 1 else "es"),
                          [text for _, text in sorted(lines, key=lambda x: (-x[0], x[1]))])  # best match first
            with self.lock:
                slot.update(query=pat, results=ordered, hidden=hidden, rows={x["rid"]: x for x in ordered})
            if ordered:
                return
