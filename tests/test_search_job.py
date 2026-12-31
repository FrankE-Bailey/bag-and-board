import unittest
from unittest import mock

from activity import Activity
from airdcpp import AirDCError, Result
from search_job import JobRunner


class Clock:
    def __init__(self):
        self.t = 1000.0

    def now(self):
        return self.t

    def sleep(self, s):
        self.t += max(s, 0)


class FakeAirDC:
    def __init__(self, clock, answers=None, queue_time=0.0, fail=None):
        self.clock, self.answers, self.queue_time, self.fail = clock, answers or {}, queue_time, fail
        self.searches = []  # (time, instance, pattern)
        self.deleted = []
        self.next_id = 1
        self.current = {}
        self.counts = {}  # pattern -> how many results were asked for

    def create_instance(self, expiry_min=120):
        if self.fail:
            raise self.fail
        i = self.next_id
        self.next_id += 1
        return i

    def delete_instance(self, i):
        self.deleted.append(i)

    def hub_search(self, i, pattern, extensions):
        self.searches.append((self.clock.now(), i, pattern))
        self.current[i] = pattern
        return self.queue_time

    def status(self):
        return getattr(self, "st", "ok")

    def results(self, i, count=200):
        self.counts[self.current.get(i)] = count
        return list(self.answers.get(self.current.get(i), []))


def R(id, name, tth="", sources=1, slots=0, size=1000):
    return Result(id=id, name=name, size=size, tth=tth or id, sources=sources, free_slots=slots)


def issue(n, iid=None, year=2003, series="Terra Obscura"):
    return dict(issue_id=iid or "i%s" % n, comic_id="C1", series=series, number=str(n), year=year,
                status="Wanted", annual=False)


class TestSearchJob(unittest.TestCase):
    def make(self, **kw):
        self.clock = Clock()
        self.air = FakeAirDC(self.clock, **kw)
        return JobRunner(self.air, gap=10, collect_wait=5, sleep=self.clock.sleep, clock=self.clock.now)

    def test_query_fallback(self):
        r = self.make(answers={
            "Terra Obscura 003": [R("x", "Top 10 003.cbr")],
            "Terra Obscura 3": [R("a", "Terra Obscura 003 (2003).cbr"), R("b", "Terra Obscura 004.cbr")],
        })
        jid = r.submit("C1", "Terra Obscura", [issue(3)])
        r.run_pending()
        j = r.get(jid)
        self.assertEqual(j["state"], "done")
        self.assertEqual([p for _, _, p in self.air.searches], ["Terra Obscura 003", "Terra Obscura 3"])
        iss = j["issues"][0]
        self.assertEqual(iss["query"], "Terra Obscura 3")
        self.assertEqual([x["name"] for x in iss["results"]], ["Terra Obscura 003 (2003).cbr"])
        self.assertEqual(iss["hidden"], 1)
        self.assertEqual(iss["results"][0]["rid"], "dc:2:a")  # one search instance per pattern
        self.assertEqual(j["progress"], {"done": 1, "total": 1, "current": "3", "held": 0})

    def test_all_three_patterns_when_nothing_found(self):
        r = self.make()
        jid = r.submit("C1", "Terra Obscura", [issue(3)])
        r.run_pending()
        self.assertEqual([p for _, _, p in self.air.searches],
                         ["Terra Obscura 003", "Terra Obscura 3", "Terra Obscura #3"])
        self.assertEqual(r.get(jid)["issues"][0]["results"], [])

    def test_pacing(self):
        r = self.make()
        r.submit("C1", "Terra Obscura", [issue(1), issue(2)])
        r.run_pending()
        times = [t for t, _, _ in self.air.searches]
        self.assertEqual(len(times), 6)
        self.assertTrue(all(b - a >= 10 for a, b in zip(times, times[1:])), times)

    def test_pacing_respects_queue_time(self):
        r = self.make(queue_time=15.0)
        r.submit("C1", "Terra Obscura", [issue(1)])
        r.run_pending()
        times = [t for t, _, _ in self.air.searches]
        self.assertTrue(all(b - a >= 15 for a, b in zip(times, times[1:])), times)

    def test_waits_for_queued_search_before_collecting(self):
        # AirDC++ holds a search back by queue_time; results only arrive once it has actually gone out
        r = self.make(queue_time=6.0, answers={"Terra Obscura 003": [R("a", "Terra Obscura 003 (2003).cbr")]})
        air, clock = self.air, self.clock
        plain_results = air.results

        def results(i, count=200):
            sent = [t for t, inst, _ in air.searches if inst == i][-1] + air.queue_time
            return plain_results(i, count) if clock.now() >= sent + 1 else []
        air.results = results
        jid = r.submit("C1", "Terra Obscura", [issue(3)])
        r.run_pending()
        self.assertEqual([x["name"] for x in r.get(jid)["issues"][0]["results"]], ["Terra Obscura 003 (2003).cbr"])

    def test_job_ids_unique_across_runs(self):
        # a page left open across a restart must never match a new run's search by accident
        a = self.make().submit("C1", "Terra Obscura", [issue(1)])
        b = self.make().submit("C1", "Terra Obscura", [issue(1)])
        self.assertNotEqual(a, b)

    def test_other_volume_hidden(self):
        r = self.make(answers={"Terra Obscura 003": [R("a", "Terra Obscura v2 003.cbr"),
                                                     R("b", "Terra Obscura 003 (2003).cbr")]})
        jid = r.submit("C1", "Terra Obscura", [dict(issue(3), volume=1)])
        r.run_pending()
        res = r.get(jid)["issues"][0]
        self.assertEqual([x["name"] for x in res["results"]], ["Terra Obscura 003 (2003).cbr"])
        self.assertEqual(res["hidden"], 1)

    def test_dedupe_by_tth(self):
        r = self.make(answers={"Terra Obscura 003": [
            R("a", "Terra Obscura 003.cbr", tth="T", sources=2),
            R("b", "Terra Obscura 003.cbr", tth="T", sources=3),
            R("c", "Terra Obscura 003 (2003).cbr", tth="U")]})
        jid = r.submit("C1", "Terra Obscura", [issue(3)])
        r.run_pending()
        res = r.get(jid)["issues"][0]["results"]
        self.assertEqual(len(res), 2)
        merged = [x for x in res if x["name"] == "Terra Obscura 003.cbr"][0]
        self.assertEqual(merged["sources"], 5)
        self.assertEqual(res[0]["name"], "Terra Obscura 003 (2003).cbr")  # sorted by score

    def test_hidden_count(self):
        r = self.make(answers={"Terra Obscura 003": [R("a", "Terra Obscura 003.cbr"), R("b", "Other 003.cbr"),
                                                     R("c", "Terra Obscura 005.cbr")]})
        jid = r.submit("C1", "Terra Obscura", [issue(3)])
        r.run_pending()
        self.assertEqual(r.get(jid)["issues"][0]["hidden"], 2)

    def test_on_searched_reports_outcomes(self):
        r = self.make(answers={"Terra Obscura 2": [R("a", "Terra Obscura 002 (2003).cbr")]})
        got = []
        r.on_searched = lambda cid, out: got.append((cid, out))
        r.submit("C1", "Terra Obscura", [issue(2, "a2"), issue(3, "a3")])
        r.run_pending()
        self.assertEqual(got, [("C1", [("a2", False, True), ("a3", False, False)])])

    def test_cancelled_job_reports_nothing(self):
        r = self.make()
        got = []
        r.on_searched = lambda cid, out: got.append(cid)
        r.submit("C1", "Terra Obscura", [issue(1)])
        r.submit("C2", "Other", [issue(1)])  # replaces the first before it runs
        r.run_pending()
        self.assertEqual(got, ["C2"])

    def test_no_outcomes_when_the_hubs_dropped(self):
        r = self.make()
        got = []
        r.on_searched = lambda cid, out: got.append(cid)
        self.air.st = "no_hubs"  # nothing found because nothing could be asked
        r.submit("C1", "Terra Obscura", [issue(1)])
        r.run_pending()
        self.assertEqual(got, [])

    def test_upgrade_search_reports_nothing(self):
        r = self.make()
        got = []
        r.on_searched = lambda cid, out: got.append(cid)
        r.submit("C1", "Terra Obscura", [issue(1)], upgrade=True)  # no digital copy isn't "no release"
        r.run_pending()
        r.submit("C1", "Terra Obscura", [issue(1)], replace=True)  # nor is no better copy of a damaged one
        r.run_pending()
        self.assertEqual(got, [])

    def test_stop_a_waiting_search(self):
        r = self.make()
        jid = r.submit("C1", "Terra Obscura", [issue(1)])
        self.assertTrue(r.stop(jid))
        j = r.get(jid)
        self.assertEqual((j["state"], j["stopped"]), ("cancelled", True))
        r.run_pending()
        self.assertEqual(self.air.searches, [])
        self.assertFalse(r.stop(jid))  # already stopped
        self.assertFalse(r.stop("nope"))

    def test_stop_a_running_search_keeps_what_it_found(self):
        r = self.make(answers={"Terra Obscura 1": [R("a", "Terra Obscura 001 (2003).cbr")]})
        jid = r.submit("C1", "Terra Obscura", [issue(1), issue(2), issue(3)])
        orig = self.air.hub_search

        def hub_search(i, pattern, ext):
            if pattern == "Terra Obscura 002":  # #1 is done; the search in flight is dropped
                r.stop(jid)
            return orig(i, pattern, ext)
        self.air.hub_search = hub_search
        r.run_pending()
        j = r.get(jid)
        self.assertEqual((j["state"], j["stopped"]), ("cancelled", True))
        self.assertEqual([p for _, _, p in self.air.searches], ["Terra Obscura 001", "Terra Obscura 1", "Terra Obscura 002"])
        self.assertEqual(len(j["issues"][0]["results"]), 1)
        self.assertFalse(r.stop(jid))  # finished

    def test_snapshot_says_upgrade(self):
        r = self.make()
        self.assertFalse(r.get(r.submit("C1", "Terra Obscura", [issue(1)]))["upgrade"])
        self.assertTrue(r.get(r.submit("C1", "Terra Obscura", [issue(1)], upgrade=True))["upgrade"])
        self.assertFalse(r.get(r.submit("C1", "Terra Obscura", [issue(1)]))["stopped"])

    def test_replace_job_same_series(self):
        r = self.make()
        j1 = r.submit("C1", "Terra Obscura", [issue(1)])
        r.run_pending()
        j2 = r.submit("C1", "Terra Obscura", [issue(2)])
        self.assertEqual(r.get(j1)["state"], "cancelled")
        self.assertEqual(self.air.deleted, [1, 2, 3])  # searches that matched nothing are freed as they finish
        r.run_pending()
        self.assertEqual(r.get(j2)["state"], "done")

    def test_new_search_replaces_unfinished_search_of_another_series(self):
        # the page follows one search at a time, so an unfinished one for another series only blocks the queue
        r = self.make()
        j1 = r.submit("C1", "Terra Obscura", [issue(1)])
        j2 = r.submit("C2", "Top 10", [issue(1, series="Top 10")])
        self.assertEqual(r.get(j1)["state"], "cancelled")
        r.run_pending()
        self.assertEqual(r.get(j2)["state"], "done")
        self.assertTrue(all(p.startswith("Top 10") for _, _, p in self.air.searches))

    def test_new_search_stops_running_search_of_another_series(self):
        r = self.make()
        j1 = r.submit("C1", "Terra Obscura", [issue(1), issue(2), issue(3)])
        orig, box = self.air.hub_search, {}

        def hub_search(i, pattern, ext):
            if not box:
                box["j2"] = r.submit("C2", "Top 10", [issue(1, series="Top 10")])
            return orig(i, pattern, ext)
        self.air.hub_search = hub_search
        r.run_pending()
        self.assertEqual(r.get(j1)["state"], "cancelled")
        self.assertEqual(r.get(box["j2"])["state"], "done")
        self.assertEqual(len([p for _, _, p in self.air.searches if p.startswith("Terra")]), 1)

    def test_replaced_search_stops_waiting_out_a_long_airdc_hold(self):
        # AirDC++ can hold a search back for minutes (its hub search queue is busy); a newer search must not
        # sit behind the replaced one for all that time
        r = self.make(queue_time=500.0)
        r.submit("C1", "Terra Obscura", [issue(1), issue(2)])
        orig, box = self.air.hub_search, {}

        def hub_search(i, pattern, ext):
            qt = orig(i, pattern, ext)
            if not box:
                box["j2"] = r.submit("C2", "Top 10", [issue(1, series="Top 10")])
                self.air.queue_time = 0.0
            return qt
        self.air.hub_search = hub_search
        r.run_pending()
        self.assertEqual(r.get(box["j2"])["state"], "done")
        top10 = [t for t, _, p in self.air.searches if p.startswith("Top 10")]
        self.assertLess(top10[0] - 1000.0, 30, self.air.searches)

    def test_hold_reported_while_airdc_holds_the_search(self):
        r = self.make(queue_time=120.0)
        jid = r.submit("C1", "Terra Obscura", [issue(1)])
        seen = []
        plain_sleep = self.clock.sleep

        def sleep(s):
            seen.append(r.get(jid)["progress"].get("held", 0))
            plain_sleep(s)
        r.sources.source.sleep = sleep  # the DC source does the waiting now
        r.run_pending()
        self.assertGreaterEqual(max(seen), 100)
        self.assertEqual(r.get(jid)["progress"].get("held", 0), 0)

    def pick_answers(self):
        return {"Terra Obscura 003": [
            R("scan", "Terra Obscura 003 (2003) (c2c) (Zone).cbr", sources=10, size=5000),
            R("dig", "Terra Obscura 003 (2003) (digital) (Minutemen).cbz", size=1000),
            R("emp", "Terra Obscura 003 (2003) (digital-Empire).cbz", size=2000),
            R("tpb", "Terra Obscura 003 TPB (2004) (digital-Empire).cbr", size=90000),
        ]}

    def test_pick_score_and_best(self):
        r = self.make(answers=self.pick_answers())
        jid = r.submit("C1", "Terra Obscura", [issue(3)])
        r.run_pending()
        res = {x["rid"].split(":")[2]: x for x in r.get(jid)["issues"][0]["results"]}
        # the default point rules: digital +10, Empire +5, DC +2; the trade is never the pick
        self.assertEqual({k: v["pick"] for k, v in res.items()}, {"scan": 2, "dig": 12, "emp": 17, "tpb": 17})
        self.assertEqual(res["emp"]["why"], ["+10 digital", "+5 Empire", "+2 DC"])
        self.assertEqual((res["emp"]["source"], res["emp"]["label"]), ("dc", "DC"))
        self.assertEqual([k for k, v in res.items() if v["best"]], ["emp"])

    def test_a_file_two_years_out_is_never_picked_over_one_that_fits(self):
        r = self.make(answers={"Terra Obscura 003": [
            R("far", "Terra Obscura 003 (2001) (digital-Empire).cbr", size=9000), R("fits", "Terra Obscura 003 (2003).cbr", size=10)]})
        jid = r.submit("C1", "Terra Obscura", [issue(3)])
        r.run_pending()
        rows = r.get(jid)["issues"][0]["results"]
        self.assertEqual([x["name"] for x in rows if x["best"]], ["Terra Obscura 003 (2003).cbr"])
        self.assertEqual(r.next_result(jid, "i3", {})[1].name, "Terra Obscura 003 (2003).cbr")

    def test_a_pdf_is_the_last_resort(self):
        pdf = R("pdf", "Terra Obscura 003 (2003) (digital-Empire).pdf", size=90000)
        scan = R("scan", "Terra Obscura 003 (2003) (c2c).cbr", size=10)
        book = R("book", "Terra Obscura 001-006 (2003).cbz", size=100)
        for others, best in (([scan], scan), ([book], book), ([], pdf)):
            r = self.make(answers={"Terra Obscura 003": [pdf] + others})
            jid = r.submit("C1", "Terra Obscura", [issue(3)])
            r.run_pending()
            self.assertEqual([x["name"] for x in r.get(jid)["issues"][0]["results"] if x["best"]], [best.name])
            self.assertEqual(r.next_result(jid, "i3", {})[1].name, best.name)

    def test_a_pdf_never_takes_a_scans_place(self):
        from sources import Hit
        dc = mock.Mock()
        dc.name = "dc"
        rows = self.make()._match([(dc, Hit("dc", x, "Terra Obscura 003 (2003) (digital)." + x, 10, key=x)) for x in ("pdf", "cbz")],
                                  issue(3), digital_only=True)[0]
        self.assertEqual([x["name"] for x in rows], ["Terra Obscura 003 (2003) (digital).cbz"])

    def test_between_equals_the_nearer_year_is_picked(self):
        r = self.make(answers={"Terra Obscura 003": [
            R("near", "Terra Obscura 003 (2002) (digital).cbr", size=9000), R("fits", "Terra Obscura 003 (2003) (digital).cbr", size=10)]})
        jid = r.submit("C1", "Terra Obscura", [issue(3)])
        r.run_pending()
        self.assertEqual([x["name"] for x in r.get(jid)["issues"][0]["results"] if x["best"]],
                         ["Terra Obscura 003 (2003) (digital).cbr"])

    def test_pick_tie_goes_to_match_score(self):
        r = self.make(answers={"Terra Obscura 003": [
            R("few", "Terra Obscura 003 (2003) (digital) (A).cbz", sources=1),
            R("many", "Terra Obscura 003 (2003) (digital) (B).cbz", sources=8)]})
        jid = r.submit("C1", "Terra Obscura", [issue(3)])
        r.run_pending()
        best = [x["rid"] for x in r.get(jid)["issues"][0]["results"] if x["best"]]
        self.assertEqual(best, ["dc:1:many"])

    def test_pick_follows_the_current_rules(self):
        rules = [{"label": "c2c", "type": "contains", "value": "c2c", "score": 50}]
        r = JobRunner(FakeAirDC(Clock(), answers=self.pick_answers()), gap=0, collect_wait=0, sleep=lambda s: None,
                      rules=lambda: rules)
        jid = r.submit("C1", "Terra Obscura", [issue(3)])
        r.run_pending()
        best = [x["rid"] for x in r.get(jid)["issues"][0]["results"] if x["best"]]
        self.assertEqual(best, ["dc:1:scan"])

    def test_auto_download_queues_best_per_issue(self):
        answers = self.pick_answers()
        r = self.make(answers=answers)
        calls = []
        r.autopick = lambda job, rids: calls.append((job, rids)) or [dict(rid=x, ok=True, error=None) for x in rids]
        jid = r.submit("C1", "Terra Obscura", [issue(3), issue(4)], auto=True)  # #4 finds nothing
        r.run_pending()
        self.assertEqual(calls, [(jid, ["dc:1:emp"])])

    def variant_answers(self):
        a = self.pick_answers()
        a["Terra Obscura 003"].append(R("vc", "Terra Obscura 003 (2003) (Cover Only) (ScanDog).cbr", sources=50, size=900_000))
        a["Terra Obscura 003"].append(R("vc2", "Terra Obscura 003 (2003) (Alex Ross Variant Cover).cbz", size=2_000_000))
        return a

    def test_variant_results_marked_never_best(self):
        r = self.make(answers=self.variant_answers())
        jid = r.submit("C1", "Terra Obscura", [issue(3)])
        r.run_pending()
        rows = {x["rid"]: x for x in r.get(jid)["issues"][0]["results"]}
        self.assertEqual((rows["dc:1:vc"]["variant"], rows["dc:1:vc2"]["variant"]), ("Cover Only", "Alex Ross Variant Cover"))
        self.assertFalse(rows["dc:1:vc"]["best"] or rows["dc:1:vc2"]["best"])
        self.assertEqual((rows["dc:1:emp"]["variant"], rows["dc:1:emp"]["best"]), (None, True))

    def test_auto_download_takes_variants_too(self):
        r = self.make(answers=self.variant_answers())
        calls = []
        r.autopick = lambda job, rids: calls.append((job, rids)) or [dict(rid=x, ok=True, error=None) for x in rids]
        jid = r.submit("C1", "Terra Obscura", [issue(3)], auto=True)
        r.run_pending()
        self.assertEqual(calls, [(jid, ["dc:1:emp", "dc:1:vc", "dc:1:vc2"])])

    def test_unlabelled_variant_is_still_a_variant(self):
        a = self.pick_answers()
        a["Terra Obscura 003"].append(R("ratio", "Terra Obscura 003 (2003) 1-in-25.cbz", sources=99, size=800_000))
        r = self.make(answers=a)
        jid = r.submit("C1", "Terra Obscura", [issue(3)])
        r.run_pending()
        rows = {x["rid"]: x for x in r.get(jid)["issues"][0]["results"]}
        self.assertEqual((rows["dc:1:ratio"]["variant"], rows["dc:1:ratio"]["best"]), ("variant", False))

    def test_variant_search_keeps_only_new_variants(self):
        r = self.make(answers=self.variant_answers())
        r.held_variants = lambda cid, iid, annual: {"alex ross variant cover"}
        jid = r.submit("C1", "Terra Obscura", [issue(3)], variants=True)
        r.run_pending()
        j = r.get(jid)
        self.assertTrue(j["variants"])
        self.assertEqual([x["rid"] for x in j["issues"][0]["results"]], ["dc:1:vc"])  # not the issue, not one held
        self.assertFalse(j["issues"][0]["results"][0]["best"])

    def test_variant_search_auto_downloads_the_new_variants(self):
        r = self.make(answers=self.variant_answers())
        calls = []
        r.autopick = lambda job, rids: calls.append(rids) or [dict(rid=x, ok=True, error=None) for x in rids]
        r.submit("C1", "Terra Obscura", [issue(3)], auto=True, variants=True)
        r.run_pending()
        self.assertEqual(sorted(calls[0]), ["dc:1:vc", "dc:1:vc2"])

    def test_variant_search_reports_nothing(self):
        r = self.make(answers=self.variant_answers())
        seen = []
        r.on_searched = lambda cid, out: seen.append(out)
        r.submit("C1", "Terra Obscura", [issue(3)], variants=True)  # an owned issue's search isn't a missing one's
        r.run_pending()
        self.assertEqual(seen, [])

    def test_auto_download_skips_variants_already_held_and_repeats(self):
        a = self.variant_answers()
        a["Terra Obscura 003"].append(R("vc3", "Terra Obscura 003 (2003) (Cover Only) (ScanDog).cbr", sources=2, size=900_000))
        r = self.make(answers=a)
        r.held_variants = lambda cid, iid, annual: {"alex ross variant cover"} if (cid, iid, annual) == ("C1", "i3", False) else set()
        calls = []
        r.autopick = lambda job, rids: calls.append(rids) or [dict(rid=x, ok=True, error=None) for x in rids]
        r.submit("C1", "Terra Obscura", [issue(3)], auto=True)
        r.run_pending()
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][0], "dc:1:emp")
        self.assertEqual(len([x for x in calls[0] if x in ("dc:1:vc", "dc:1:vc3")]), 1)  # one per name
        self.assertNotIn("dc:1:vc2", calls[0])  # already in the library

    def test_no_auto_download_unless_asked(self):
        r = self.make(answers=self.pick_answers())
        calls = []
        r.autopick = lambda job, rids: calls.append(rids) or []
        r.submit("C1", "Terra Obscura", [issue(3)])
        r.run_pending()
        self.assertEqual(calls, [])

    def test_auto_download_refusal_reported(self):
        r = self.make(answers=self.pick_answers())
        r.feed = Activity()
        r.autopick = lambda job, rids: [dict(rid=x, ok=False, error="#3 is already queued") for x in rids]
        r.submit("C1", "Terra Obscura", [issue(3)], auto=True)
        r.run_pending()
        msgs = [e["msg"] + " " + " ".join(e["detail"]) for e in r.feed.since(0)]
        self.assertTrue(any("already queued" in m for m in msgs), msgs)

    def test_finished_search_of_another_series_is_kept(self):
        r = self.make()
        j1 = r.submit("C1", "Terra Obscura", [issue(1)])
        r.run_pending()
        r.submit("C2", "Top 10", [issue(1, series="Top 10")])
        self.assertEqual(r.get(j1)["state"], "done")  # its results can still be downloaded

    def test_airdc_error_marks_job(self):
        r = self.make(fail=AirDCError("unreachable", "AirDC++ isn't reachable"))
        j1 = r.submit("C1", "Terra Obscura", [issue(1)])
        r.run_pending()
        self.assertEqual(r.get(j1)["state"], "error")
        self.assertIn("reachable", r.get(j1)["error"])
        self.air.fail = None
        j2 = r.submit("C2", "Top 10", [issue(1, series="Top 10")])
        r.run_pending()
        self.assertEqual(r.get(j2)["state"], "done")

    def test_unexpected_error_marks_job(self):
        r = self.make(fail=ValueError("bad JSON"))
        j1 = r.submit("C1", "Terra Obscura", [issue(1)])
        r.run_pending()
        self.assertEqual(r.get(j1)["state"], "error")
        self.assertIn("bad JSON", r.get(j1)["error"])

    def test_lookup(self):
        r = self.make(answers={"Terra Obscura 003": [R("a", "Terra Obscura 003.cbr")]})
        jid = r.submit("C1", "Terra Obscura", [issue(3)])
        r.run_pending()
        name, hit, iss = r.lookup(jid, "dc:1:a")
        self.assertEqual((name, hit.id, iss["issue_id"], iss["result_name"]), ("dc", "1:a", "i3", "Terra Obscura 003.cbr"))
        with self.assertRaises(KeyError):
            r.lookup(jid, "dc:1:zzz")

    def test_smart_search_takes_later_issues_from_earlier_results(self):
        r = self.make(answers={"Terra Obscura 003": [R("a", "Terra Obscura 003 (2003).cbr"),
                                                     R("b", "Terra Obscura 004 (2003).cbr"),
                                                     R("c", "Top 10 004.cbr")]})
        jid = r.submit("C1", "Terra Obscura", [issue(3), issue(4, year=2004), issue(5, year=2005)], smart=True)  # no seeds
        r.run_pending()
        j = r.get(jid)
        pats = [p for _, _, p in self.air.searches]
        self.assertNotIn("Terra Obscura 004", pats)
        self.assertNotIn("Terra Obscura 4", pats)
        self.assertIn("Terra Obscura 005", pats)  # nothing for #5 came back, so it still gets its own search
        four = j["issues"][1]
        self.assertEqual([x["name"] for x in four["results"]], ["Terra Obscura 004 (2003).cbr"])
        self.assertTrue(four["results"][0]["best"])
        self.assertEqual(four["query"], 'from "Terra Obscura 003"')
        self.assertEqual(r.lookup(jid, "dc:1:b")[2]["issue_id"], "i4")
        self.assertEqual(j["progress"]["done"], 3)

    def test_smart_search_is_off_unless_asked(self):
        r = self.make(answers={"Terra Obscura 003": [R("a", "Terra Obscura 003 (2003).cbr"),
                                                     R("b", "Terra Obscura 004 (2003).cbr")]})
        r.submit("C1", "Terra Obscura", [issue(3), issue(4)])
        r.run_pending()
        self.assertIn("Terra Obscura 004", [p for _, _, p in self.air.searches])

    def test_smart_search_never_replaces_an_issue_already_searched(self):
        r = self.make(answers={"Terra Obscura 003": [R("a", "Terra Obscura 003 (2003).cbr")],
                               "Terra Obscura 004": [R("b", "Terra Obscura 004 (2003).cbr"),
                                                     R("c", "Terra Obscura 003 (2003) (other).cbr")]})
        jid = r.submit("C1", "Terra Obscura", [issue(3), issue(4, year=2004)], smart=True)
        r.run_pending()
        self.assertEqual([x["name"] for x in r.get(jid)["issues"][0]["results"]], ["Terra Obscura 003 (2003).cbr"])

    def test_smart_search_keeps_filled_results_when_trying_the_next_query(self):
        # "003" finds only #4: #4's pick must still be downloadable after #3 moves on to its "3" query
        r = self.make(answers={"Terra Obscura 003": [R("b", "Terra Obscura 004 (2003).cbr")],
                               "Terra Obscura 3": [R("a", "Terra Obscura 003 (2003).cbr")]})
        jid = r.submit("C1", "Terra Obscura", [issue(3, year=2003), issue(4, year=2004)], smart=True)
        r.run_pending()
        j = r.get(jid)
        three, four = (x["results"][0]["rid"].split(":")[1] for x in j["issues"])
        self.assertNotEqual(three, four)

    def test_seed_search_covers_a_year_before_issue_searches(self):
        r = self.make(answers={"Terra Obscura 2003 digital empire": [
            R("a", "Terra Obscura 003 (2003) (Digital) (Zone-Empire).cbr"),
            R("b", "Terra Obscura 004 (2003) (Digital) (Zone-Empire).cbr"),
            R("c", "Terra Obscura 005 (2003) (Digital) (Zone-Empire).cbr")]})
        jid = r.submit("C1", "Terra Obscura", [issue(3), issue(4), issue(5), issue(6, year=2004)], smart=True)
        r.run_pending()
        pats = [p for _, _, p in self.air.searches]
        self.assertEqual(pats[0], "Terra Obscura 2003 digital empire")
        self.assertNotIn("Terra Obscura 2003", pats)  # digital covered at least half: no plain-year seed
        self.assertNotIn("Terra Obscura 2004 digital empire", pats)  # one missing issue isn't worth a seed
        self.assertEqual([p for p in pats if p != pats[0]][0], "Terra Obscura 006")
        self.assertEqual(self.air.counts["Terra Obscura 2003 digital empire"], 500)
        j = r.get(jid)
        self.assertEqual([len(x["results"]) for x in j["issues"][:3]], [1, 1, 1])
        self.assertEqual(j["issues"][0]["query"], 'from "Terra Obscura 2003 digital empire"')
        self.assertEqual(j["state"], "done")

    def test_seed_falls_back_to_plain_year_when_digital_covers_under_half(self):
        r = self.make(answers={
            "Terra Obscura 2003 digital empire": [R("a", "Terra Obscura 003 (2003) (Digital) (Zone-Empire).cbr")],
            "Terra Obscura 2003": [R("b", "Terra Obscura 004 (2003).cbr"), R("c", "Terra Obscura 005 (2003).cbr")]})
        jid = r.submit("C1", "Terra Obscura", [issue(3), issue(4), issue(5), issue(6)], smart=True)
        r.run_pending()
        pats = [p for _, _, p in self.air.searches]
        self.assertEqual(pats[:3], ["Terra Obscura 2003 digital empire", "Terra Obscura 2003", "Terra Obscura 006"])
        self.assertEqual([len(x["results"]) for x in r.get(jid)["issues"][:3]], [1, 1, 1])

    def test_no_seed_search_without_smart_search(self):
        r = self.make()
        r.submit("C1", "Terra Obscura", [issue(3), issue(4)])
        r.run_pending()
        self.assertNotIn("Terra Obscura 2003 digital empire", [p for _, _, p in self.air.searches])

    def test_upgrade_search_only_takes_digital_releases(self):
        r = self.make(answers={"Terra Obscura 003": [
            R("a", "Terra Obscura 003 (2003).cbr"), R("b", "Terra Obscura 003 (2003) (hybrid) (Marika-Empire).cbz"),
            R("c", "Terra Obscura 003 (2003) (digital) (Zone-Empire).cbr")]})
        jid = r.submit("C1", "Terra Obscura", [issue(3)], upgrade=True)
        r.run_pending()
        self.assertEqual([x["name"] for x in r.get(jid)["issues"][0]["results"]],
                         ["Terra Obscura 003 (2003) (digital) (Zone-Empire).cbr"])

    def test_upgrade_seeds_skip_the_plain_year_search(self):
        r = self.make()
        r.submit("C1", "Terra Obscura", [issue(3), issue(4)], smart=True, upgrade=True)
        r.run_pending()
        pats = [p for _, _, p in self.air.searches]
        self.assertIn("Terra Obscura 2003 digital empire", pats)
        self.assertNotIn("Terra Obscura 2003", pats)

    def test_lookup_carries_the_file_an_upgrade_replaces(self):
        r = self.make(answers={"Terra Obscura 003": [R("a", "Terra Obscura 003 (2003) (digital) (Zone-Empire).cbr")]})
        jid = r.submit("C1", "Terra Obscura", [dict(issue(3), upgrade_from=r"q:\T\Terra Obscura 003 (2003).cbr")],
                       upgrade=True)
        r.run_pending()
        self.assertEqual(r.lookup(jid, "dc:1:a")[2]["upgrade_from"], r"q:\T\Terra Obscura 003 (2003).cbr")

    def test_get_unknown(self):
        self.assertIsNone(self.make().get("nope"))


U = {"cid": "CID1", "hub_url": "hub:411", "nicks": "Yosephus"}
RUN = "/Comics/Terra Obscura (2003)/"


class FolderAirDC(FakeAirDC):
    """A hub whose users' partial filelists can be opened: folders = {(cid, path): [Result]}."""

    def __init__(self, clock, folders=None, **kw):
        super().__init__(clock, **kw)
        self.folders, self.opened, self.closed, self.fetched, self.went = folders or {}, [], [], [], []

    open_already = False

    def open_list(self, user, directory):
        self.opened.append((user["cid"], directory))
        return "L%d" % len(self.opened), ("/was/" if self.open_already else None)

    def list_ready(self, sid, directory):
        return True

    def list_go(self, sid, directory):
        self.went.append((sid, directory))

    def list_items(self, sid, count=1000):
        cid, path = self.opened[int(sid[1:]) - 1]
        return list(self.folders.get((cid, path), []))

    def close_list(self, sid):
        self.closed.append(sid)

    def download_from(self, user, tth, size, name, target_dir):
        self.fetched.append((user["cid"], tth, size, name, target_dir))


def RU(id, name, folder=RUN, user=U, size=1000):
    return Result(id=id, name=name, size=size, tth=id, sources=3, free_slots=1, path=folder + name, user=user)


class TestWholeRun(unittest.TestCase):
    def make(self, folders, answers):
        self.clock = Clock()
        self.air = FolderAirDC(self.clock, folders=folders, answers=answers)
        return JobRunner(self.air, gap=10, collect_wait=5, sleep=self.clock.sleep, clock=self.clock.now)

    def run_job(self, r, smart=True, years=(2003, 2004, 2005, 2006)):
        jid = r.submit("C1", "Terra Obscura", [issue(n, year=y) for n, y in zip((3, 4, 5, 6), years)], smart=smart)
        r.run_pending()
        return r.get(jid)

    FOLDER = [RU("t3", "Terra Obscura 003 (2003).cbr"), RU("t4", "Terra Obscura 004 (2004).cbr"),
              RU("t5", "Terra Obscura 005 (2005).cbr"), RU("x9", "Top 10 009.cbr")]

    def test_a_pick_from_a_run_folder_fills_the_rest_from_it(self):
        r = self.make({("CID1", RUN): self.FOLDER}, {"Terra Obscura 003": [RU("t3", "Terra Obscura 003 (2003).cbr")]})
        j = self.run_job(r)
        pats = [p for _, _, p in self.air.searches]
        self.assertEqual(pats[0], "Terra Obscura 003")
        self.assertFalse(any(p.startswith(("Terra Obscura 004", "Terra Obscura 4", "Terra Obscura 005")) for p in pats))
        self.assertIn("Terra Obscura 006", pats)  # not in the folder: searched as usual
        self.assertEqual(self.air.opened, [("CID1", RUN)])  # one folder, opened once
        self.assertEqual(self.air.closed, ["L1"])
        four = j["issues"][1]
        self.assertEqual(four["query"], "from Yosephus's folder \"Terra Obscura (2003)\"")
        self.assertEqual([x["name"] for x in four["results"]], ["Terra Obscura 004 (2004).cbr"])
        self.assertTrue(four["results"][0]["best"])

    def test_a_list_already_open_is_left_open_where_it_was(self):
        r = self.make({("CID1", RUN): self.FOLDER}, {"Terra Obscura 003": [RU("t3", "Terra Obscura 003 (2003).cbr")]})
        self.air.open_already = True
        j = self.run_job(r)
        self.assertEqual(self.air.closed, [])
        self.assertEqual(self.air.went, [("L1", "/was/")])
        self.assertEqual(j["issues"][2]["results"][0]["name"], "Terra Obscura 005 (2005).cbr")

    def test_a_seed_pick_opens_its_folder_before_the_next_years_seed(self):
        run = [RU("s%d" % n, "Terra Obscura %03d (%d) (Digital) (Zone-Empire).cbr" % (n, y))
               for n, y in ((1, 2003), (2, 2003), (3, 2004), (4, 2004), (5, 2005), (6, 2005))]
        r = self.make({("CID1", RUN): run}, {"Terra Obscura 2003 digital empire": run[:2]})
        jid = r.submit("C1", "Terra Obscura", [issue(n, year=y) for n, y in
                                                ((1, 2003), (2, 2003), (3, 2004), (4, 2004), (5, 2005), (6, 2005))],
                       smart=True)
        r.run_pending()
        self.assertEqual([p for _, _, p in self.air.searches], ["Terra Obscura 2003 digital empire"])  # one search
        j = r.get(jid)
        self.assertTrue(all(x["results"] for x in j["issues"]))
        self.assertEqual(j["issues"][4]["query"], "from Yosephus's folder \"Terra Obscura (2003)\"")

    def test_off_without_smart_search(self):
        r = self.make({("CID1", RUN): self.FOLDER}, {"Terra Obscura 003": [RU("t3", "Terra Obscura 003 (2003).cbr")]})
        self.run_job(r, smart=False)
        self.assertEqual(self.air.opened, [])

    def test_each_folder_opened_once(self):
        answers = {"Terra Obscura 003": [RU("t3", "Terra Obscura 003 (2003).cbr")],
                   "Terra Obscura 006": [RU("t6", "Terra Obscura 006 (2006).cbr")]}
        r = self.make({("CID1", RUN): self.FOLDER[:1]}, answers)  # the folder only holds #3
        self.run_job(r)
        self.assertEqual(self.air.opened, [("CID1", RUN)])

    def test_a_folder_file_downloads_from_that_user(self):
        r = self.make({("CID1", RUN): self.FOLDER}, {"Terra Obscura 003": [RU("t3", "Terra Obscura 003 (2003).cbr")]})
        j = self.run_job(r)
        rid = j["issues"][1]["results"][0]["rid"]
        name, hit, _ = r.lookup(j["id"], rid)
        r.sources.get(name).download(hit, "q:\\staging\\x")
        self.assertEqual(self.air.fetched, [("CID1", "t4", 1000, "Terra Obscura 004 (2004).cbr", "q:\\staging\\x")])


if __name__ == "__main__":
    unittest.main()


LOST = dict(issue_id="L1", comic_id="LP", series="The Unbelievable Gwenpool: Lost In The Plot", number="1", year=2018,
            status="Wanted", annual=False, format="trade", count=1)


def twd(n, year):
    return dict(issue_id="w%d" % n, comic_id="TW", series="The Walking Dead", number=str(n), year=year,
                status="Wanted", annual=False, format="trade", count=32)


class TestSeriesCovers(unittest.TestCase):
    """A variant search of a whole series: a search or two for its covers, sorted onto the issues."""
    COVERS = "/Comics/Terra Obscura (2003)/Variant Covers/"

    def make(self, answers, folders=None):
        self.clock = Clock()
        self.air = FolderAirDC(self.clock, folders=folders, answers=answers)
        return JobRunner(self.air, gap=10, collect_wait=5, sleep=self.clock.sleep, clock=self.clock.now)

    def run_job(self, r, issues=None, **kw):
        self.jid = r.submit("C1", "Terra Obscura", issues or [issue(n) for n in range(1, 61)], variants=True, whole=True, **kw)
        r.run_pending()
        return r.get(self.jid)

    def names(self, j):
        return {x["number"]: [r["name"] for r in x["results"]] for x in j["issues"] if x["results"]}

    def test_the_series_is_searched_once_and_its_covers_sorted_onto_the_issues(self):
        r = self.make({
            "Terra Obscura variant": [R("a", "Terra Obscura 003 (2003) (Ross Variant) (Digital).cbz"),
                                      R("b", "Terra Obscura 004 (2003) (Ross Variant) (Digital).cbz"),
                                      R("full", "Terra Obscura 005 (2003) (Ross Variant).cbz", size=60_000_000),
                                      R("other", "Top 10 003 (2003) (Ross Variant).cbz"),
                                      R("late", "Terra Obscura 006 (2016) (Ross Variant).cbz")],
            "Terra Obscura cover": [R("b2", "Terra Obscura 004 (2003) (Ross Variant) (Digital).cbz", tth="b"),
                                    R("c", "Terra Obscura 004 (2003) (Cover ONLY).cbr"),
                                    R("plain", "Terra Obscura 007 (2003).cbr")]})
        j = self.run_job(r)
        self.assertEqual([p for _, _, p in self.air.searches], ["Terra Obscura variant", "Terra Obscura cover"])
        self.assertEqual((j["state"], j["whole"], j["progress"]["done"], j["progress"]["total"]), ("done", True, 2, 2))
        got = self.names(j)
        self.assertEqual(got["3"], ["Terra Obscura 003 (2003) (Ross Variant) (Digital).cbz"])
        self.assertEqual(sorted(got["4"]), ["Terra Obscura 004 (2003) (Cover ONLY).cbr",
                                            "Terra Obscura 004 (2003) (Ross Variant) (Digital).cbz"])
        self.assertEqual(set(got), {"3", "4"})
        four = next(x for x in j["issues"] if x["number"] == "4")
        self.assertEqual({x["sources"] for x in four["results"]}, {1})  # found by both searches, counted once
        self.assertTrue(all(x["query"] for x in j["issues"]))
        self.assertEqual(self.air.deleted, [])  # both searches still hold a result that can be downloaded

    def test_the_other_names_are_searched_unless_a_shorter_one_covers_them(self):
        r = self.make({})
        self.run_job(r, [dict(issue(n, series="Hellblazer"), aliases=["John Constantine, Hellblazer", "Constantine"]) for n in (1, 2)])
        self.assertEqual([p for _, _, p in self.air.searches],
                         ["Hellblazer variant", "Hellblazer cover", "Constantine variant", "Constantine cover"])

    def test_a_folder_of_covers_is_opened_for_the_rest(self):
        inside = [RU("a", "Terra Obscura 003 (2003) (Ross Variant).cbz", self.COVERS), RU("z", "Terra Obscura 009 (2003) (Ross Variant).cbz", self.COVERS)]
        r = self.make({"Terra Obscura variant": inside[:1]}, {("CID1", self.COVERS): inside})
        j = self.run_job(r)
        self.assertEqual(self.air.opened, [("CID1", self.COVERS)])
        self.assertEqual(set(self.names(j)), {"3", "9"})

    def test_a_folder_is_opened_even_when_the_cover_found_is_held(self):
        inside = [RU("a", "Terra Obscura 003 (2003) (Ross Variant).cbz", self.COVERS), RU("z", "Terra Obscura 009 (2003) (Ross Variant).cbz", self.COVERS)]
        r = self.make({"Terra Obscura variant": inside[:1]}, {("CID1", self.COVERS): inside})
        r.held_variants = lambda cid, iid, annual: {"ross variant"} if iid == "i3" else set()
        self.assertEqual(set(self.names(self.run_job(r))), {"9"})

    def test_new_covers_are_downloaded_and_the_library_asked_only_about_issues_with_some(self):
        r = self.make({"Terra Obscura variant": [R("a", "Terra Obscura 003 (2003) (Ross Variant).cbz")]})
        calls, asked = [], []
        r.autopick = lambda job, rids: calls.append(rids) or [dict(rid=x, ok=True, error=None) for x in rids]
        r.held_variants = lambda cid, iid, annual: asked.append(iid) or set()
        self.run_job(r, auto=True, smart=True)
        self.assertEqual(calls, [["dc:1:a"]])
        self.assertEqual(set(asked), {"i3"})
        self.assertEqual(self.air.deleted, [2])  # the search that found nothing is let go

    def test_stopping_keeps_what_was_found(self):
        r = self.make({"Terra Obscura variant": [R("a", "Terra Obscura 003 (2003) (Ross Variant).cbz")]})
        search = self.air.hub_search

        def stop_at_the_second(i, pattern, ext):
            if pattern.endswith("cover"):
                r.stop(self.jid)
            return search(i, pattern, ext)
        self.air.hub_search = stop_at_the_second
        self.jid = r.submit("C1", "Terra Obscura", [issue(n) for n in (3, 4)], variants=True, whole=True)
        r.run_pending()
        j = r.get(self.jid)
        self.assertEqual((j["state"], j["stopped"]), ("cancelled", True))
        self.assertEqual(set(self.names(j)), {"3"})
        self.assertEqual(sorted(self.air.deleted), [1, 2])


class TestTradeSearch(unittest.TestCase):
    def make(self, **kw):
        self.clock = Clock()
        self.air = FakeAirDC(self.clock, **kw)
        return JobRunner(self.air, gap=10, collect_wait=5, sleep=self.clock.sleep, clock=self.clock.now)

    def test_patterns_per_format(self):
        from search_job import patterns
        self.assertEqual(patterns(twd(5, 2006)), ["Walking Dead Vol 05", "Walking Dead v05", "Walking Dead TPB 05",
                                                  "Walking Dead 005"])
        self.assertEqual(patterns(LOST), ["Unbelievable Gwenpool Lost In The Plot", "Unbelievable Gwenpool Vol Lost In The Plot",
                                          "Lost In The Plot 2018"])
        one = dict(series="Dark Nights: The Batman Who Laughs", number="1", year=2019, format="oneshot", count=1)
        self.assertEqual(patterns(one), ["Dark Nights The Batman Who Laughs", "Dark Nights The Batman Who Laughs 001"])
        self.assertEqual(patterns(issue(3)), ["Terra Obscura 003", "Terra Obscura 3", "Terra Obscura #3"])
        book = dict(series="Supergirl: Bizarrogirl", number="1", year=2011, format="issues", count=1, annual=False)
        self.assertEqual(patterns(book), ["Supergirl Bizarrogirl 001", "Supergirl Bizarrogirl 1", "Supergirl Bizarrogirl #1",
                                          "Supergirl Bizarrogirl"])
        manga = dict(series="Frieren: Beyond Journey's End", number="13", year=2025, format="issues", count=14,
                     annual=False, volumes=True)
        self.assertEqual(patterns(manga)[-1], "Frieren Beyond Journey s End v13")
        self.assertNotIn("Frieren Beyond Journey s End v13", patterns(dict(manga, volumes=False)))
        self.assertEqual(patterns(dict(book, count=6)), ["Supergirl Bizarrogirl 001", "Supergirl Bizarrogirl 1",
                                                         "Supergirl Bizarrogirl #1"])

    def test_smart_trade_run_seeds_with_tpb(self):
        r = self.make(answers={"Walking Dead TPB": [R("a", "The Walking Dead Vol. 05 (2006).cbz"),
                                                    R("b", "The Walking Dead Vol. 06 (2007).cbz"),
                                                    R("c", "The Walking Dead Vol. 07 (2007).cbz")]})
        jid = r.submit("TW", "The Walking Dead", [twd(5, 2006), twd(6, 2007), twd(7, 2007)], smart=True)
        r.run_pending()
        self.assertEqual([p for _, _, p in self.air.searches], ["Walking Dead TPB"])
        self.assertEqual([len(x["results"]) for x in r.get(jid)["issues"]], [1, 1, 1])

    def test_trade_can_be_the_pick_for_a_trade_series(self):
        r = self.make(answers={"Unbelievable Gwenpool Lost In The Plot": [
            R("a", "Gwenpool, The Unbelievable v05 - Lost In The Plot (2018) (Digital) (Kileko-Empire).cbr")]})
        jid = r.submit("LP", "The Unbelievable Gwenpool: Lost In The Plot", [dict(LOST)])
        r.run_pending()
        row = r.get(jid)["issues"][0]["results"][0]
        self.assertTrue(row["best"])
        self.assertEqual((row["trade_volume"], row["how"]), (5, "matched as Vol. 5"))

    def test_one_issue_book_can_pick_its_trade(self):
        book = dict(issue_id="b1", series="Supergirl: Bizarrogirl", number="1", year=2011, status="Wanted", annual=False,
                    format="issues", count=1)
        r = self.make(answers={"Supergirl Bizarrogirl": [
            R("a", "Supergirl Vol. 09 - Bizarrogirl (2011) (Digital) (Zone-Empire).cbr")]})
        jid = r.submit("SB", "Supergirl: Bizarrogirl", [book])
        r.run_pending()
        self.assertTrue(r.get(jid)["issues"][0]["results"][0]["best"])

    def test_issues_series_still_never_picks_a_trade(self):
        r = self.make(answers={"Terra Obscura 003": [R("a", "Terra Obscura 003 (2003) (TPB).cbr")]})
        jid = r.submit("C1", "Terra Obscura", [issue(3)])
        r.run_pending()
        row = r.get(jid)["issues"][0]["results"][0]
        self.assertFalse(row["best"])
        self.assertEqual((row["trade_volume"], row["how"]), (None, ""))



class TestSiblings(unittest.TestCase):
    def make(self, **kw):
        self.clock = Clock()
        self.air = FakeAirDC(self.clock, **kw)
        return JobRunner(self.air, gap=10, collect_wait=5, sleep=self.clock.sleep, clock=self.clock.now)

    def test_sibling_slots_fill_but_never_search(self):
        head = dict(LOST, issue_id="H1", comic_id="HM", series="Gwenpool, The Unbelievable: Head of M.O.D.O.K.",
                    sibling=True)
        cont = dict(LOST, issue_id="C1", comic_id="TC", series="The Unbelievable Gwenpool: Totally In Continuity",
                    sibling=True)
        seen = []
        r = self.make(answers={"Unbelievable Gwenpool Lost In The Plot": [
            R("a", "The Unbelievable Gwenpool Vol. 05 - Lost In The Plot (2018) (digital).cbz"),
            R("b", "The Unbelievable Gwenpool Vol. 03 - Head of M.O.D.O.K. (2018) (digital).cbz")]})
        r.on_searched = lambda cid, out: seen.append((cid, out))
        jid = r.submit("LP", "The Unbelievable Gwenpool: Lost In The Plot", [dict(LOST), head, cont], smart=True)
        r.run_pending()
        j = r.get(jid)
        self.assertEqual([p for _, _, p in self.air.searches], ["Unbelievable Gwenpool Lost In The Plot"])
        self.assertEqual([len(x["results"]) for x in j["issues"]], [1, 1, 0])
        self.assertEqual(j["progress"]["total"], 1)
        self.assertEqual(sorted(seen), [("HM", [("H1", False, True)]), ("LP", [("L1", False, True)])])


    def test_siblings_fill_without_smart_search(self):
        head = dict(LOST, issue_id="H1", comic_id="HM", series="Gwenpool, The Unbelievable: Head of M.O.D.O.K.",
                    sibling=True)
        r = self.make(answers={"Unbelievable Gwenpool Lost In The Plot": [
            R("a", "The Unbelievable Gwenpool Vol. 05 - Lost In The Plot (2018) (digital).cbz"),
            R("b", "The Unbelievable Gwenpool Vol. 03 - Head of M.O.D.O.K. (2018) (digital).cbz")]})
        jid = r.submit("LP", "The Unbelievable Gwenpool: Lost In The Plot", [dict(LOST), head])
        r.run_pending()
        self.assertEqual([len(x["results"]) for x in r.get(jid)["issues"]], [1, 1])


    def test_job_issues_carry_format_count_and_sibling(self):
        head = dict(LOST, issue_id="H1", comic_id="HM", series="Gwenpool, The Unbelievable: Head of M.O.D.O.K.",
                    sibling=True)
        r = self.make()
        jid = r.submit("LP", "The Unbelievable Gwenpool: Lost In The Plot", [dict(LOST), head])
        r.run_pending()
        got = [(x["format"], x["count"], x["sibling"], x["series"]) for x in r.get(jid)["issues"]]
        self.assertEqual(got, [("trade", 1, False, LOST["series"]), ("trade", 1, True, head["series"])])

class TestScheduledJobs(unittest.TestCase):
    def make(self, **kw):
        self.clock = Clock()
        self.air = FakeAirDC(self.clock, **kw)
        return JobRunner(self.air, gap=10, collect_wait=5, sleep=self.clock.sleep, clock=self.clock.now)

    def test_a_scheduled_job_cancels_nothing(self):
        r = self.make()
        m = r.submit("C1", "Terra Obscura", [issue(1)])
        s1 = r.submit("C2", "Top 10", [issue(1, series="Top 10")], scheduled=True)
        s2 = r.submit("C1", "Terra Obscura", [issue(2)], scheduled=True)
        self.assertEqual([r.get(j)["state"] for j in (m, s1, s2)], ["queued"] * 3)

    def test_a_manual_search_leaves_other_series_scheduled_jobs_alone(self):
        r = self.make()
        s1 = r.submit("C2", "Top 10", [issue(1, series="Top 10")], scheduled=True)
        s2 = r.submit("C1", "Terra Obscura", [issue(2)], scheduled=True)
        m = r.submit("C1", "Terra Obscura", [issue(1)])
        self.assertEqual([r.get(j)["state"] for j in (s1, s2, m)], ["queued", "cancelled", "queued"])
        self.assertTrue(r.get(s1)["scheduled"])

    def test_a_search_on_the_side_waits_its_turn(self):
        r = self.make()
        m = r.submit("C1", "Terra Obscura", [issue(1)])
        s = r.submit("C2", "Top 10", [issue(1, series="Top 10")], scheduled=True)
        a = r.submit("C1", "Terra Obscura", [issue(2)], variants=True, aside=True)
        self.assertEqual([r.get(j)["state"] for j in (m, s, a)], ["queued"] * 3)
        r.run_pending()
        self.assertEqual([r.get(j)["state"] for j in (m, a)], ["done", "done"])
        r.submit("C1", "Terra Obscura", [issue(3)], aside=True)
        self.assertEqual(r.get(m)["state"], "done")  # what a person's search found is still there to pick from

    def test_a_persons_search_leaves_one_on_the_side_alone(self):
        r = self.make()
        a = r.submit("C1", "Terra Obscura", [issue(2)], variants=True, aside=True)
        r.submit("C1", "Terra Obscura", [issue(1)])
        self.assertEqual(r.get(a)["state"], "queued")

    def test_manual_searches_go_before_waiting_scheduled_ones(self):
        r = self.make()
        r.submit("C2", "Top 10", [issue(1, series="Top 10")], scheduled=True)
        r.submit("C1", "Terra Obscura", [issue(1)])
        r.run_pending()
        self.assertTrue(self.air.searches[0][2].startswith("Terra Obscura"))

    def test_scheduled_auto_download_goes_through_the_gate_and_releases(self):
        r = self.make(answers={"Terra Obscura 001": [R("a", "Terra Obscura 001 (2003).cbr")]})
        got = []
        r.autopick = lambda jid, rids: self.fail("a scheduled job never queues past the gate")
        r.autogate = lambda jid, rids: got.append((jid, rids)) or [dict(rid=x, ok=True) for x in rids]
        j = r.submit("C1", "Terra Obscura", [issue(1)], auto=True, scheduled=True)
        r.run_pending()
        self.assertEqual(got, [(j, ["dc:1:a"])])
        self.assertIn(1, self.air.deleted)  # its search is let go once the picks are queued

    def test_finished_jobs_dropped_after_a_day(self):
        r = self.make()
        j = r.submit("C1", "Terra Obscura", [issue(1)])
        r.run_pending()
        self.clock.t += 23 * 3600
        r.prune()
        self.assertIsNotNone(r.get(j))
        self.clock.t += 2 * 3600
        r.prune()
        self.assertIsNone(r.get(j))

class TestBadReleases(unittest.TestCase):
    def make(self, **kw):
        self.clock = Clock()
        self.air = FakeAirDC(self.clock, **kw)
        return JobRunner(self.air, gap=10, collect_wait=5, sleep=self.clock.sleep, clock=self.clock.now)

    ANSWERS = {"Terra Obscura 003": [R("a", "Terra Obscura 003 (2003) (Digital).cbr", size=9000),
                                     R("b", "Terra Obscura 003 (2003).cbr", size=5000),
                                     R("c", "Terra Obscura 003 (2003) (scan).cbr", size=4000)]}

    def test_a_release_that_failed_before_is_marked_and_never_the_pick(self):
        r = self.make(answers=self.ANSWERS)
        r.bad_names = lambda iid, annual: {"terra obscura 003 (2003) (digital).cbr": "damaged"} if iid == "i3" else {}
        jid = r.submit("C1", "Terra Obscura", [issue(3)])
        r.run_pending()
        rows = {x["name"]: x for x in r.get(jid)["issues"][0]["results"]}
        bad = rows["Terra Obscura 003 (2003) (Digital).cbr"]
        self.assertEqual((bad["bad"], bad["best"]), (True, False))
        self.assertIn("failed before: damaged", bad["why"])
        self.assertTrue(rows["Terra Obscura 003 (2003).cbr"]["best"])

    def test_next_result(self):
        r = self.make(answers=self.ANSWERS)
        jid = r.submit("C1", "Terra Obscura", [issue(3)])
        r.run_pending()
        best = next(x for x in r.get(jid)["issues"][0]["results"] if x["best"])["name"]
        name, hit, iss = r.next_result(jid, "i3", {best.lower(): "damaged"})
        self.assertEqual((name, iss["issue_id"]), ("dc", "i3"))
        self.assertNotEqual(hit.name, best)
        left = {x["name"].lower(): "x" for x in r.get(jid)["issues"][0]["results"]}
        self.assertIsNone(r.next_result(jid, "i3", left))
        self.assertIsNone(r.next_result("nope", "i3", {}))
        self.assertNotEqual(r.next_result(jid, "i3", {}, {("dc", best.lower())})[1].name, best)
        self.assertEqual(r.next_result(jid, "i3", {}, {("soulseek", best.lower())})[1].name, best)  # the same file elsewhere

