"""Search jobs: each missing issue searched on every enabled source at once, the hits pooled, matched and picked.

The matcher's hard rules decide which hits are the issue at all (and upgrade mode wants digital only); the point
rules (scoring.py) pick the best of those, ties going to the larger file, then to the match score."""
import itertools
import logging
import queue
import re
import secrets
import threading
import time

import activity
import languages
import matcher
import pdf
import scoring
import variants
from sources import LABELS, DCSource, OneSource, SourceError

log = logging.getLogger(__name__)


def patterns(issue: dict) -> list:
    """The searches for one issue: by its series' name, then by each other name the series goes by."""
    return list(dict.fromkeys(p for n in matcher.series_names(issue) for p in _patterns(dict(issue, series=n))))


def _patterns(issue: dict) -> list:
    """The searches for one issue by one name, by its series' format: a single issue by number; a numbered trade by its volume
    ("Vol 05", "v05", "TPB 05"); a one-book trade by its name and subtitle; a one-shot by its name."""
    series, number, fmt = issue["series"], str(issue["number"]), issue.get("format") or "issues"
    q = matcher.query_name(series)
    if fmt == "oneshot":
        return [q, "%s 001" % q]
    if fmt in COLLECTED and int(issue.get("count") or 2) > 1 and re.fullmatch(r"\d+", number):
        n = int(number)
        return ["%s Vol %02d" % (q, n), "%s v%02d" % (q, n), "%s TPB %02d" % (q, n), "%s %03d" % (q, n)]
    if fmt in COLLECTED:
        parts = re.split(r"\s*:\s*|\s+-\s+", series, maxsplit=1)
        if len(parts) == 2:
            parent, sub = matcher.query_name(parts[0]), matcher.query_name(parts[1])
            out = ["%s %s" % (parent, sub), "%s Vol %s" % (parent, sub)]
            if issue.get("year"):
                out.append("%s %s" % (sub, issue["year"]))
            return out
        return [q]
    out = []
    if re.fullmatch(r"\d+", number):
        out.append("%s %03d" % (q, int(number)))
    out += ["%s %s" % (q, number), "%s #%s" % (q, number)]
    if issue.get("volumes") and re.fullmatch(r"\d+", number):
        out.append("%s v%02d" % (q, int(number)))  # manga volumes are released as "v13"
    if matcher.one_issue_book(issue):
        out.append(q)  # a one-issue volume's book, released by name alone ("Supergirl v09 - Bizarrogirl")
    return list(dict.fromkeys(out))


def cover_patterns(issues: list) -> list:
    """The searches for a whole series' variant covers: "<name> variant" and "<name> cover" ("(Cover ONLY)"). A name
    holding every word of another ("John Constantine Hellblazer") is left out: the shorter one's results have it."""
    names = list(dict.fromkeys(matcher.query_name(n) for i in issues for n in matcher.series_names(i)))
    words = {n: set(n.lower().split()) for n in names}
    return ["%s %s" % (n, w) for n in names if words[n] and not any(words[o] and words[o] < words[n] for o in names)
            for w in ("variant", "cover")]


COLLECTED = ("trade", "gn", "hc")


def trade_seed(issue: dict):
    """Smart Search's seed for a numbered run of trades: one "<name> TPB" search, instead of a search per year."""
    if (issue.get("format") or "issues") in COLLECTED and int(issue.get("count") or 2) > 1:
        return "%s TPB" % matcher.query_name(issue["series"])
    return None


def seed_patterns(series: str, year: int) -> list:
    """Smart Search seeds: one search for a whole cover year, official digital releases first."""
    q = matcher.query_name(series)
    return ["%s %d digital empire" % (q, year), "%s %d" % (q, year)]


SEED_RESULTS = 500  # a busy series in a busy year can pass the usual 200


class JobRunner:
    def __init__(self, airdc=None, gap: float = 10, collect_wait: float = 5, sleep=time.sleep, clock=time.monotonic,
                 feed=None, on_searched=None, *, sources=None, rules=None):
        # on_searched(comic_id, [(issue_id, annual, found)]): a finished search's outcome per issue (dead ends)
        self.on_searched = on_searched
        self.feed = feed or activity.FEED
        self.rules = rules or (lambda: scoring.DEFAULT_RULES)
        self.held_variants = None  # (comic_id, issue_id, annual) -> lowercased labels of variants already held
        self.autopick = None  # (job_id, rids) -> results, set to DownloadManager.queue once that exists
        self.autogate = None  # the same for scheduled jobs: automatic search's checks (pipeline, daily cap, space)
        self.bad_names = None  # (issue_id, annual) -> {lowercased release name: why}: releases that failed before
        self.sources = sources or OneSource(DCSource(airdc, gap, collect_wait, sleep=sleep, clock=clock, feed=self.feed))
        self.clock = clock
        self.jobs = {}
        self.lock = threading.Lock()
        self.q = queue.PriorityQueue()  # (0 a person's search / 1 scheduled, order, job id)
        self.order = itertools.count()
        self.ids = itertools.count(1)
        self.run = secrets.token_hex(3)  # in every job id, so ids from before a restart never match new jobs
        self.thread = None

    # --- public ----------------------------------------------------------
    def start(self):
        self.thread = threading.Thread(target=self._loop, daemon=True, name="search-jobs")
        self.thread.start()

    KEEP_FINISHED = 24 * 3600.0  # a finished job's results stay downloadable this long

    def submit(self, comic_id: str, series: str, issues: list, auto: bool = False, smart: bool = False,
               upgrade: bool = False, variants: bool = False, scheduled: bool = False, pieces=None,
               whole: bool = False, replace: bool = False, aside: bool = False) -> str:
        """smart: Smart Search — results that also match a later issue of this job fill that issue in,
        and it skips its own search. upgrade: Upgrade mode — only digital releases count as matches.
        variants: a variant search of issues already had — only variant covers not yet in the library count.
        whole: a variant search of the series at once (_covers) instead of issue by issue.
        replace: a better copy of issues already had, whose copies are damaged — finding none makes no dead end.
        scheduled: automatic search's job — it cancels no other job, waits behind people's searches, and only a
        person's search of the same series cancels it.
        aside: a look on the side of a person's own search: it cancels nothing, waits its turn, and no new search
        cancels it.
        pieces: (patterns, sort) — search these patterns, then sort(pairs) says which issue each hit belongs to:
        ([(issue, source, hit)], others). The job starts with no issues and ends with the ones found."""
        self.prune()
        jid = "j%d-%s" % (next(self.ids), self.run)
        job = dict(id=jid, comic_id=comic_id, series=series, state="queued", error=None, cancel=False, auto=auto,
                   scheduled=scheduled, aside=aside, pieces=pieces, whole=whole, others=[], settled=False,
                   smart=smart, upgrade=upgrade, variants=variants, replace=replace, errored=False, pooled=0, stopped=False,
                   progress=dict(done=0, total=sum(1 for i in issues if not i.get("sibling")), current=None), batches=[],
                   issues=[dict(issue=i, query=None, results=[], hidden=0, rows={}, hits={}) for i in issues])
        with self.lock:
            # The page follows one search at a time: a new search replaces any unfinished one (it would only
            # hold up the queue unseen) and any earlier one for the same series. Finished ones for other
            # series stay, so their picks can still be downloaded.
            for old in self.jobs.values():
                if scheduled or aside or old.get("aside") or (old.get("scheduled") and old["comic_id"] != comic_id):
                    continue
                if old["state"] in ("queued", "running") or (old["comic_id"] == comic_id and old["state"] == "done"):
                    old["cancel"] = True
                    if old["state"] in ("queued", "running"):
                        self.feed.add("search", "Stopping the %s search (%s) — a new search replaces it"
                                      % (old["series"], old["state"]))
                    if old["state"] != "running":  # the worker cleans up a running job itself
                        old["state"] = "cancelled"
                        self._release_all(old)
            self.jobs[jid] = job
        self.feed.add("search", "Queued %s%ssearch %s: %s, %d issue%s" % (
            "automatic " if scheduled else "", "Smart " if smart else "", jid, series, len(issues),
                                                                       "" if len(issues) == 1 else "s") if not pieces else
                      "Queued search %s: %s" % (jid, series),
                      ["#%s %s" % (i["number"], i["status"]) for i in issues])
        self.q.put((1 if scheduled else 0, next(self.order), jid))
        return jid

    def prune(self):
        """Drop jobs finished more than KEEP_FINISHED ago, letting go of any searches they still hold."""
        now = self.clock()
        with self.lock:
            old = [j for j in self.jobs.values()
                   if j.get("finished_at") is not None and now - j["finished_at"] > self.KEEP_FINISHED]
            for j in old:
                self._release_all(j)
                del self.jobs[j["id"]]

    def stop(self, job_id: str) -> bool:
        """Stop a waiting or running search, keeping what it has found so far; False if it isn't going."""
        with self.lock:
            job = self.jobs.get(job_id)
            if job is None or job["state"] not in ("queued", "running"):
                return False
            job["cancel"] = job["stopped"] = True
            if job["state"] == "queued":  # the worker cleans up a running job itself
                job["state"] = "cancelled"
                self._release_all(job)
        self.feed.add("search", "Stopping the %s search: you stopped it" % job["series"])
        return True

    def get(self, job_id: str):
        with self.lock:
            j = self.jobs.get(job_id)
            if j is None:
                return None
            progress = dict(j["progress"])
            held = 0
            if j["state"] == "running":
                holds = [getattr(s, "held_until", None) for s in self.sources.enabled()]
                held = max([h - self.clock() for h in holds if h] or [0])
            progress["held"] = max(0, round(held))
            return dict(
                id=j["id"], comic_id=j["comic_id"], state=j["state"], error=j["error"], progress=progress,
                upgrade=bool(j.get("upgrade")), variants=bool(j.get("variants")), stopped=bool(j.get("stopped")),
                scheduled=bool(j.get("scheduled")), pieces=bool(j.get("pieces")), whole=bool(j.get("whole")),
                others=[dict(o) for o in j.get("others") or []],
                issues=[dict(issue_id=x["issue"]["issue_id"], number=x["issue"]["number"],
                             status=x["issue"]["status"], annual=x["issue"]["annual"], query=x["query"],
                             format=x["issue"].get("format") or "issues", count=x["issue"].get("count"),
                             sibling=bool(x["issue"].get("sibling")), series=x["issue"].get("series"),
                             results=[dict(r) for r in x["results"]], hidden=x["hidden"]) for x in j["issues"]])

    def lookup(self, job_id: str, rid: str):
        """(source name, hit, issue dict with result_name) for one result row of a job, or KeyError."""
        with self.lock:
            j = self.jobs[job_id]
            for x in j["issues"]:
                if rid in x["hits"]:
                    name, hit = x["hits"][rid]
                    row = x["rows"].get(rid) or {}
                    return name, hit, dict(x["issue"], result_name=hit.name, variant=row.get("variant"))
        raise KeyError(rid)

    def next_result(self, job_id: str, issue_id: str, bad: dict, skip=()):
        """(source name, hit, issue dict) for an issue's best result left once the releases in bad are set aside,
        the way the pick is chosen; None when there's none, or the job is gone. skip: (source, lowercased name) of
        results not to take from there, though the same file from another source will do."""
        with self.lock:
            j = self.jobs.get(job_id)
            x = next((x for x in j["issues"] if x["issue"]["issue_id"] == issue_id), None) if j else None
            if x is None:
                return None
            rows = [dict(r, trade=False) for r in x["results"] if r["name"].lower() not in bad and not r.get("bad")
                    and not r.get("variant") and not r.get("trade_volume") and not r.get("excluded")
                    and r["rid"] in x["hits"] and (x["hits"][r["rid"]][0], r["name"].lower()) not in skip
                    and getattr(self.sources.get(x["hits"][r["rid"]][0]), "auto_ok", True)]
            if not rows:
                return None
            best = max(rows, key=lambda r: (not pdf.is_pdf(r["name"]), not (r.get("pack") or r.get("bundle")), *self._rank(r)))
            name, hit = x["hits"][best["rid"]]
            return name, hit, dict(x["issue"])

    def pack_cover(self, job_id: str, rid: str) -> list:
        """The issues of a job (not sibling trades) a pack result holds, in the job's order; KeyError if unknown."""
        name, hit, _ = self.lookup(job_id, rid)
        if not getattr(hit, "pack", None):
            return []
        with self.lock:
            issues = [dict(x["issue"]) for x in self.jobs[job_id]["issues"] if not x["issue"].get("sibling")]
        return [i for i in issues if matcher.pack_covers(hit.name, i) is not None]

    def run_pending(self):
        """Run every queued job on the calling thread (tests, or the worker loop)."""
        while True:
            try:
                _, _, jid = self.q.get_nowait()
            except queue.Empty:
                return
            self._run(jid)

    # --- internals -------------------------------------------------------
    def _loop(self):
        while True:
            _, _, jid = self.q.get()
            try:
                self._run(jid)
            except Exception:  # keep the worker alive
                log.exception("job %s crashed", jid)

    def _release_all(self, job):
        for src, handle in job["batches"]:
            try:
                src.release(handle)
            except Exception:  # noqa: BLE001
                log.warning("could not release %s search %s", src.name, handle)
        job["batches"] = []

    def _run(self, jid):
        with self.lock:
            job = self.jobs[jid]
            if job["cancel"]:
                job.setdefault("finished_at", self.clock())
                job["settled"] = True
                return
            job["state"] = "running"
        try:
            if job.get("pieces"):
                self._pieces(job)
            if job.get("whole"):
                self._covers(job)
            elif job.get("smart"):
                self._seed(job)
            asked = [s for s in job["issues"] if not s["issue"].get("sibling")]  # siblings only take what's found
            for n, slot in enumerate(asked if not job.get("whole") else ()):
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
                job["state"] = "cancelled" if job["cancel"] else "done"
                job["finished_at"] = self.clock()
            if job["cancel"]:
                self._release_all(job)
            found = sum(1 for x in asked if x["results"])
            extra = sum(1 for x in job["issues"] if x["issue"].get("sibling") and x["results"])
            self.feed.add("search", "Search %s %s: %s — %d of %d issues have matches%s"
                          % (jid, job["state"], job["series"], found, len(asked),
                             ", and %d sibling trade%s" % (extra, "" if extra == 1 else "s") if extra else ""))
            if job["state"] == "done" and self.on_searched and not job.get("upgrade") and not job.get("variants") \
                    and not job.get("replace"):
                self._report(job)
            if job["state"] == "done" and job["auto"]:
                self._auto_download(job)
            if job.get("scheduled"):  # nobody is looking at it: once its picks are queued, its searches go
                self._release_all(job)
        except Exception as e:  # SourceError or anything unexpected: never leave a job "running"
            if not isinstance(e, SourceError):
                log.exception("search job %s failed", jid)
            with self.lock:
                job["state"], job["error"] = "error", str(e) or type(e).__name__
                job["finished_at"] = self.clock()
            self._release_all(job)
            self.feed.add("search", "Search %s failed: %s" % (jid, job["error"]), level="error")
        finally:
            job["settled"] = True  # done, and its picks queued

    def _report(self, job):
        # nothing found means nothing to find only if every source was there to ask: after an error, record nothing
        if job["errored"]:
            self.feed.add("search", "Search %s: a source failed during the search, so its empty results don't count "
                          "towards dead ends" % job["id"])
            return
        for src in self._asked(job):
            try:
                st = src.status()
            except Exception:  # noqa: BLE001
                st = "unreachable"
            if st != "ok":
                self.feed.add("search", "Search %s: %s says %s, so its empty results don't count towards dead ends"
                              % (job["id"], LABELS.get(src.name, src.name), st))
                return
        per = {}
        for x in job["issues"]:
            if x["query"] is not None:
                cid = x["issue"].get("comic_id") if x["issue"].get("sibling") else job["comic_id"]
                per.setdefault(cid, []).append(
                    (x["issue"]["issue_id"], bool(x["issue"].get("annual")), bool(x["results"])))
        try:
            for cid, out in per.items():
                self.on_searched(cid, out)
        except Exception:  # noqa: BLE001 - recording outcomes must never fail the search
            log.exception("search outcomes for %s not recorded", job["id"])

    def _held(self, iss):
        if self.held_variants is None:
            return set()
        try:
            return set(self.held_variants(iss.get("comic_id"), iss.get("issue_id"), bool(iss.get("annual"))))
        except Exception:  # noqa: BLE001 - a library lookup failing never stops a download
            log.exception("variants held for %s not read", iss.get("issue_id"))
            return set()

    def _auto_download(self, job):
        with self.lock:
            issues = [(x["issue"], list(x["results"])) for x in job["issues"]]
        # each issue's best pick, then each variant cover found for it: one per name, none already in the library
        rids, bundled = [], set()
        for iss, results in issues:
            if not results:
                continue
            held = self._held(iss)
            names = set()
            for r in sorted(results, key=lambda r: not r["best"]):
                if r["best"]:
                    if r.get("bundle"):  # one file, the pick of every issue it holds: downloaded once
                        if (r["name"].lower(), r["size"]) in bundled:
                            continue
                        bundled.add((r["name"].lower(), r["size"]))
                    rids.append(r["rid"])
                elif r.get("variant") and not r.get("excluded") and r["variant"].lower() not in held and r["name"].lower() not in names:
                    names.add(r["name"].lower())
                    rids.append(r["rid"])
        pick = self.autogate if job.get("scheduled") and self.autogate is not None else self.autopick
        if not rids or pick is None:
            return
        out = pick(job["id"], rids)
        bad = [x for x in out if not x["ok"]]
        names = {r["rid"]: r["name"] for x in job["issues"] for r in x["results"] if r["best"] or r.get("variant")}
        self.feed.add("download", "Auto-download %s: queued %d of %d best picks" % (job["series"], len(out) - len(bad), len(rids)),
                      ["%s %s%s" % ("✓" if x["ok"] else "✗", names.get(x["rid"], x["rid"]), "" if x["ok"] else " — " + x["error"])
                       for x in out], level="error" if bad else "info")

    @staticmethod
    def _rank(x):
        """Best last: the language wanted first (languages.second); a year that fits before one that's two out, whatever its points; then points, the nearer year,
        size and match score."""
        off = x.get("off", 0)
        return not x.get("second"), off <= 1, x["pick"], -off, x["size"] or 0, x["score"]

    @staticmethod
    def _mark_pick(rows):
        """The best non-trade, non-variant result (_rank) is the one auto-download takes.
        Trades/TPBs and excluded results are never the pick; a pack or a bundle is, only when no single file matched; and a PDF
        only when nothing else did."""
        rows = list(rows)
        ok = [x for x in rows if not x.get("bad") and not x.get("excluded")]  # one that failed before is never the pick
        ok = [x for x in ok if not pdf.is_pdf(x["name"])] or ok
        singles = [x for x in ok if not x["trade"] and not x["variant"] and not x.get("pack") and not x.get("bundle")] or \
            [x for x in ok if (x.get("pack") or x.get("bundle")) and not x["variant"]]
        for x in rows:
            x["best"] = False
        if singles:
            max(singles, key=JobRunner._rank)["best"] = True
        for x in rows:
            del x["trade"]

    def _match(self, pairs, iss, digital_only=False, variants_only=False):
        """Score pooled hits against one issue: (rows best first, {rid: (source, hit)}, hidden count, lines)."""
        rows, hits, hidden, lines = {}, {}, 0, []
        rules = self.rules()
        for src, h in pairs:
            name = matcher.as_comic(h.name)  # a GetComics .zip is read as the comic (or pack) it holds
            pack, bundle = getattr(h, "pack", None), None
            if pack:  # one download holding a range of issues: never an upgrade
                s, tvol = (None if digital_only else matcher.pack_covers(h.name, iss)), None
            else:
                s, tvol = matcher.judge(name, iss, h.sources, h.free_slots)
                if s is None and not digital_only and not variants_only:
                    s, bundle = matcher.bundle_covers(h.name, iss)  # one book of several issues
            if digital_only and (not matcher.is_digital(name) or pdf.is_pdf(name)):  # a PDF never takes a scan's place
                s = None
            label = LABELS.get(src.name, src.name)
            lines.append((float("-inf"), "✗ %s  [%s]" % (h.name, label)) if s is None
                         else (s, "✓ %4d  %s  [%s%s]" % (s, h.name, label, ", %d src" % h.sources if h.sources else "")))
            if s is None:
                hidden += 1
                continue
            key = (src.name, h.key or h.id)
            if key in rows:  # the same file from more users of one source
                rows[key]["sources"] += h.sources
                continue
            pick, why = scoring.evaluate(rules, h.name, h.size, src.name)
            collected = (iss.get("format") or "issues") in COLLECTED
            vol = tvol or (int(iss["number"]) if collected and int(iss.get("count") or 2) > 1
                           and str(iss["number"]).isdigit() else None)
            how = ("matched as Vol. %d" % vol) if vol else ("matched as a trade" if collected else "")
            if pack:
                how = "pack #%d-%d" % pack
            if bundle:
                how = "bundle #%d-%d: one file holding these issues" % bundle
            small = not pack and not bundle and variants.is_variant(name, h.size)
            out = scoring.excluded(rules, h.name, h.size, src.name, whole=not pack and not bundle and not small)
            rows[key] = dict(rid=h.rid, name=h.name, size=h.size, sources=h.sources, free_slots=h.free_slots,
                             off=0 if pack or bundle else matcher.years_off(name, iss), second=languages.second(name, iss),
                             score=s, source=src.name, label=label, pick=pick, why=why, trade_volume=tvol, how=how,
                             # a trade is never a single issue's pick; for a trade series it's what's wanted
                             trade=matcher.is_trade(h.name) and (iss.get("format") or "issues") == "issues"
                             and not matcher.one_issue_book(iss),  # a one-issue volume's #1 is the book itself
                             # a small "cover only" / "variant cover" file: fetched beside the issue, filed in Variants
                             variant=(variants.label(name) or "variant") if small else None,
                             pack=("#%d-%d" % pack) if pack else None, bundle=("#%d-%d" % bundle) if bundle else None,
                             excluded=out)
            if matcher.foreign_edition(name):
                rows[key]["why"] = why = why + ["in %s" % matcher.language_of(name)]
            if out:
                rows[key]["why"] = why = why + ["excluded: %s" % out]
            failed = (self.bad_names(iss["issue_id"], bool(iss.get("annual"))) if self.bad_names else {}).get(h.name.lower())
            if failed:
                rows[key].update(bad=True, why=why + ["failed before: %s" % failed])
            hits[h.rid] = (src.name, h)
        if variants_only:  # a variant search: only covers the library doesn't have yet
            held = self._held(iss)
            for key in [k for k, x in rows.items() if not x["variant"] or x["variant"].lower() in held]:
                del hits[rows.pop(key)["rid"]]
                hidden += 1
        self._mark_pick(rows.values())
        ordered = sorted(rows.values(), key=lambda x: -x["score"])
        return ordered, {r["rid"]: hits[r["rid"]] for r in ordered}, hidden, lines

    def _take(self, slot, query, ordered, hits, hidden):
        with self.lock:
            slot.update(query=query, results=ordered, hidden=hidden, rows={x["rid"]: x for x in ordered}, hits=hits)

    def _fill_later(self, job, pairs, pat, siblings_only=False, query=None) -> list:
        """Smart Search: give each issue of this job not yet searched any of these hits that match it. A plain
        search fills only sibling trades, which are never searched on their own."""
        filled = []
        for other in job["issues"]:
            if other["query"] is not None or (siblings_only and not other["issue"].get("sibling")):
                continue
            ordered, hits, hidden, _ = self._match(pairs, other["issue"], job.get("upgrade"), job.get("variants"))
            if all(r["excluded"] for r in ordered):  # nothing, or nothing wanted: it still gets its own search
                continue
            self._take(other, query or 'from "%s"' % pat, ordered, hits, hidden)
            filled.append("#%s: %d match%s" % (other["issue"]["number"], len(ordered), "" if len(ordered) == 1 else "es"))
        return filled

    MAX_FOLDERS = 5  # users' folders opened per search

    @staticmethod
    def _picks(job, pairs):
        """The hits among pairs that are some issue's pick, those from the folder holding most picks first."""
        rids = {h.rid: h for _, h in pairs}
        picks = [rids[r["rid"]] for x in job["issues"] for r in x["results"] if r["best"] and r["rid"] in rids]
        n = {}
        for h in picks:
            if getattr(h, "origin", None):
                key = (h.origin[0]["cid"], h.origin[1])
                n[key] = n.get(key, 0) + 1
        return sorted(picks, key=lambda h: -n.get((h.origin[0]["cid"], h.origin[1]), 0) if h.origin else 0)

    def _from_folders(self, job, picks):
        """Smart Search: a pick shared from a folder (a run like "West Coast Avengers (1985-1993)") opens that
        folder of that user's filelist, and its files fill the issues not searched yet, which then skip their own
        searches. Each folder once per search; a few seconds each, with no hub search."""
        src = self.sources.get("dc")
        if src is None or not hasattr(src, "folder"):
            return
        tried = job.setdefault("folders", set())
        for h in picks:
            if job["cancel"] or len(tried) >= self.MAX_FOLDERS:
                return
            if not getattr(h, "origin", None) or not any(x["query"] is None for x in job["issues"]):
                continue
            user, path = h.origin
            if (user["cid"], path) in tried:
                continue
            tried.add((user["cid"], path))
            where = "%s's folder \"%s\"" % (user.get("nicks") or "a user", path.rstrip("/").rsplit("/", 1)[-1])
            try:
                files = src.folder(h.origin, lambda: job["cancel"])
            except Exception as e:  # noqa: BLE001 - a folder that can't be opened only means searching as usual
                self.feed.add("search", "Couldn't open %s: %s" % (where, e))
                continue
            filled = self._fill_later(job, [(src, f) for f in files], where, query="from " + where)
            self.feed.add("search", "Opened %s: %d files, filled %d issue%s — skipping their searches"
                          % (where, len(files), len(filled), "" if len(filled) == 1 else "s"), filled)

    def _keep_or_release(self, job, batches):
        """Free the searches none of whose hits any issue kept (DC search instances); keep the others for the job."""
        with self.lock:
            kept = {rid for x in job["issues"] for rid in x["hits"]}
        for src, b in batches:
            if any(h.rid in kept for h in b.hits):
                job["batches"].append((src, b.handle))
            else:
                try:
                    src.release(b.handle)
                except Exception:  # noqa: BLE001
                    log.warning("could not release %s search %s", src.name, b.handle)

    def _seed(self, job):
        """Smart Search seeds: before the per-issue searches, one search per cover year with two or more missing
        issues; the plain-year search runs too when the digital one covers under half of that year."""
        seed = next((trade_seed(s["issue"]) for s in job["issues"] if trade_seed(s["issue"])), None)
        if seed:
            batches = self._pool(job, seed, "Seed", SEED_RESULTS)
            if batches is None:
                return
            pairs = [(s, h) for s, b in batches for h in b.hits]
            filled = self._fill_later(job, pairs, seed)
            self._keep_or_release(job, batches)
            self.feed.add("search", "Seed \"%s\" → %d results, covered %d of %d" % (
                seed, len(pairs), sum(1 for x in job["issues"] if x["query"] is not None), len(job["issues"])), filled)
            return
        years = {}
        for slot in job["issues"]:
            if slot["issue"].get("year") and not slot["issue"].get("sibling"):
                years.setdefault(slot["issue"]["year"], []).append(slot)
        for year in sorted(years):
            slots = [s for s in years[year] if s["query"] is None]  # an earlier seed or folder may have filled some
            if len(slots) < 2:
                continue
            # an upgrade only wants digital releases: the plain-year fallback would only bring scans
            pats = [p for n in [job["series"], *(slots[0]["issue"].get("aliases") or ())]
                    for p in seed_patterns(n, year)[:1 if job.get("upgrade") else None]]
            for pat in pats:
                if job["cancel"]:
                    return
                batches = self._pool(job, pat, "Seed %d" % year, SEED_RESULTS)
                if batches is None:
                    return
                pairs = [(s, h) for s, b in batches for h in b.hits]
                filled = self._fill_later(job, pairs, pat)
                self._from_folders(job, self._picks(job, pairs))
                self._keep_or_release(job, batches)
                covered = sum(1 for x in slots if x["query"] is not None)
                self.feed.add("search", "Seed %d \"%s\" → %d results, covered %d of %d missing that year"
                              % (year, pat, len(pairs), covered, len(slots)), filled)
                if covered * 2 >= len(slots):
                    break

    def _asked(self, job) -> list:
        """The sources a job searches: every one that is on, but a scheduled one leaves out those that automatic search may
        not use (torrents, until Settings allows it)."""
        return [s for s in self.sources.enabled() if not job.get("scheduled") or getattr(s, "auto_ok", True)]

    def _pool(self, job, pat, label, limit=200):
        """Every enabled source searches pat at once, each at its own pace: [(source, batch)], or None once the job
        is replaced. A failing source is reported and left out; if every source fails on the job's first search,
        the job fails."""
        srcs = self._asked(job)
        if not srcs:
            raise SourceError("other", "No source is enabled — turn one on in Settings")
        names = [s.name for s in srcs]
        self.feed.add("search", "%s: searching %s for \"%s\"" % (
            label, "hubs" if names == ["dc"] else " + ".join(LABELS.get(n, n) for n in names), pat))
        cancelled = lambda: job["cancel"]  # noqa: E731
        got = [None] * len(srcs)

        def one(n, src):
            try:
                got[n] = src.search(pat, limit, cancelled)
            except Exception as e:  # noqa: BLE001 - one source failing never stops the others
                got[n] = e
        if len(srcs) == 1:
            one(0, srcs[0])
        else:
            threads = [threading.Thread(target=one, args=(n, s), daemon=True, name="search-" + s.name)
                       for n, s in enumerate(srcs)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
        batches, errors = [], []
        for src, g in zip(srcs, got):
            if isinstance(g, Exception):
                if not isinstance(g, SourceError):
                    log.error("%s search failed", src.name, exc_info=g)
                errors.append("%s: %s" % (LABELS.get(src.name, src.name), str(g) or type(g).__name__))
            elif g is not None:
                batches.append((src, g))
        first = job["pooled"] == 0
        job["pooled"] += 1
        if errors:
            job["errored"] = True
            self.feed.add("search", "%s: %s" % (label, "; ".join(errors)), level="error")
            if len(errors) == len(srcs) and first:
                raise SourceError("other", "No source could search: " + "; ".join(errors))
        if job["cancel"]:
            for src, b in batches:
                src.release(b.handle)
            return None
        return batches

    def _pieces(self, job):
        """Connecting covers: every pattern searched, the results sorted onto their issues, and the best release of each
        cover kept."""
        pats, sort = job["pieces"]
        batches = []
        with self.lock:
            job["progress"]["total"] = len(pats)
        for n, pat in enumerate(pats):
            got = None if job["cancel"] else self._pool(job, pat, "Connecting covers", SEED_RESULTS)
            if got is None:
                self._keep_or_release(job, batches)
                return
            batches += got
            with self.lock:
                job["progress"]["done"] = n + 1
        found, others = sort([(s, h) for s, b in batches for h in b.hits])
        slots = {}
        rules = self.rules()
        for iss, src, h in found:
            pick, why = scoring.evaluate(rules, h.name, h.size, src.name)
            row = dict(rid=h.rid, name=h.name, size=h.size, sources=h.sources, free_slots=h.free_slots, score=0,
                       source=src.name, label=LABELS.get(src.name, src.name), pick=pick, why=why, trade_volume=None, how="",
                       variant=variants.label(matcher.as_comic(h.name)) or "variant", pack=None, bundle=None,
                       excluded=scoring.excluded(rules, h.name, h.size, src.name, whole=False), best=False)
            if row["excluded"]:
                row["why"] = why + ["excluded: %s" % row["excluded"]]
            piece = iss.pop("piece")
            at = slots.setdefault((iss["comic_id"], iss["issue_id"], iss["annual"]), (iss, {}))[1]
            was = at.get(piece)
            if was is None or (not row["excluded"], pick, h.size or 0) > (
                    not was[0]["excluded"], was[0]["pick"], was[0]["size"] or 0):
                at[piece] = (row, src.name, h)
        with self.lock:
            job["others"] = others
            job["issues"] = [dict(issue=iss, query=pats[0], hidden=0, results=[r for r, _, _ in at.values()],
                                  rows={r["rid"]: r for r, _, _ in at.values()}, hits={r["rid"]: (s, h) for r, s, h in at.values()})
                             for iss, at in slots.values()]
        self._keep_or_release(job, batches)

    def _covers(self, job):
        """A variant search of the whole series: a search or two for its covers, sorted onto the issues; then the folders
        those covers are shared from, as a hub sends only some of each user's matching files."""
        issues = [x["issue"] for x in job["issues"]]
        pats = cover_patterns(issues)
        batches, covers, seen = [], {}, set()  # covers: which slot -> the (source, hit) pairs that are its covers
        with self.lock:
            job["progress"]["total"] = len(pats)

        def take(pairs, query):
            """Sort the covers among pairs onto their issues; the ones that are some issue's."""
            new = [(s, h) for s, h in pairs if (s.name, h.key or h.id) not in seen
                   and not getattr(h, "pack", None) and variants.is_variant(matcher.as_comic(h.name), h.size)]
            seen.update((s.name, h.key or h.id) for s, h in new)  # one search's file isn't counted again for the next's
            ours, changed = [], set()
            for s, h in new:
                name, at = matcher.as_comic(h.name), len(ours)
                for n, iss in enumerate(issues):
                    if matcher.judge(name, iss, h.sources, h.free_slots)[0] is not None:
                        covers.setdefault(n, []).append((s, h))
                        changed.add(n)
                        ours[at:] = [(s, h)]
            for n in changed:
                ordered, hits, _, _ = self._match(covers[n], issues[n], variants_only=True)
                self._take(job["issues"][n], query, ordered, hits, 0)
            return ours

        found = []
        for n, pat in enumerate(pats):
            with self.lock:
                job["progress"]["current"] = pat
            got = None if job["cancel"] else self._pool(job, pat, "Variant covers", SEED_RESULTS)
            if got is None:
                break
            batches += got
            pairs = [(s, h) for s, b in got for h in b.hits]
            ours = take(pairs, pat)
            found += ours
            self.feed.add("search", "Variant covers \"%s\" → %d results, %d of them covers of your issues"
                          % (pat, len(pairs), len(ours)), [h.name for _, h in ours])
            with self.lock:
                job["progress"]["done"] = n + 1
        for src, where, files in self._folders(job, found):
            ours = take([(src, f) for f in files], "from " + where)
            self.feed.add("search", "Opened %s: %d files, %d more covers of your issues" % (where, len(files), len(ours)),
                          [h.name for _, h in ours])
        with self.lock:
            for x in job["issues"]:
                x["query"] = x["query"] or ", ".join(pats)
        self._keep_or_release(job, batches)

    def _folders(self, job, found):
        """(source, where, files) of the folders these hits are shared from, the one with most of them first."""
        n = {}
        for src, h in found:
            if getattr(h, "origin", None) and hasattr(src, "folder"):
                key = (h.origin[0]["cid"], h.origin[1])
                n[key] = (n[key][0] + 1, src, h.origin) if key in n else (1, src, h.origin)
        for _, src, origin in sorted(n.values(), key=lambda x: -x[0])[:self.MAX_FOLDERS]:
            if job["cancel"]:
                return
            where = "%s's folder \"%s\"" % (origin[0].get("nicks") or "a user", origin[1].rstrip("/").rsplit("/", 1)[-1])
            with self.lock:
                job["progress"]["current"] = where
            try:
                files = src.folder(origin, lambda: job["cancel"])
            except Exception as e:  # noqa: BLE001 - a folder that can't be opened only means fewer covers
                self.feed.add("search", "Couldn't open %s: %s" % (where, e))
                continue
            yield src, where, files

    def _search_issue(self, job, slot):
        iss, kept = slot["issue"], False
        for pat in patterns(iss):
            if job["cancel"]:
                return
            batches = self._pool(job, pat, "#%s" % iss["number"])
            if batches is None:
                return
            pairs = [(s, h) for s, b in batches for h in b.hits]
            ordered, hits, hidden, lines = self._match(pairs, iss, job.get("upgrade"), job.get("variants"))
            self.feed.add("search", "#%s \"%s\" → %d results, %d match%s"
                          % (iss["number"], pat, len(pairs), len(ordered), "" if len(ordered) == 1 else "es"),
                          [text for _, text in sorted(lines, key=lambda x: (-x[0], x[1]))])  # best match first
            if ordered or not kept:  # excluded results stay listed while the other searches look for better
                self._take(slot, pat, ordered, hits, hidden)
            kept = kept or bool(ordered)
            best = next((r for r in ordered if r["best"]), None)
            if best:
                self.feed.add("search", "#%s pick: %s [%s] — %s" % (iss["number"], best["name"], best["label"],
                                                                    ", ".join(best["why"]) or "no points"))
            if job.get("smart") or any(x["issue"].get("sibling") for x in job["issues"]):
                filled = self._fill_later(job, pairs, pat, siblings_only=not job.get("smart"))
                if filled:
                    self.feed.add("search", "Smart Search: \"%s\" also covered %d more issue%s — skipping their searches"
                                  % (pat, len(filled), "" if len(filled) == 1 else "s"), filled)
            if job.get("smart") and best:
                self._from_folders(job, [hits[best["rid"]][1]])
            self._keep_or_release(job, batches)
            if any(not r["excluded"] for r in ordered):
                return
