import unittest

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

    def results(self, i, count=200):
        return list(self.answers.get(self.current.get(i), []))


def R(id, name, tth="", sources=1, slots=0):
    return Result(id=id, name=name, size=1000, tth=tth or id, sources=sources, free_slots=slots)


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
        self.assertEqual(iss["results"][0]["rid"], "1:a")
        self.assertEqual(j["progress"], {"done": 1, "total": 1, "current": "3"})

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

    def test_replace_job_same_series(self):
        r = self.make()
        j1 = r.submit("C1", "Terra Obscura", [issue(1)])
        r.run_pending()
        j2 = r.submit("C1", "Terra Obscura", [issue(2)])
        self.assertEqual(r.get(j1)["state"], "cancelled")
        self.assertEqual(self.air.deleted, [1])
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
        inst, rid, iss = r.lookup(jid, "1:a")
        self.assertEqual((inst, rid, iss["issue_id"], iss["result_name"]), (1, "a", "i3", "Terra Obscura 003.cbr"))
        with self.assertRaises(KeyError):
            r.lookup(jid, "1:zzz")

    def test_get_unknown(self):
        self.assertIsNone(self.make().get("nope"))


if __name__ == "__main__":
    unittest.main()
