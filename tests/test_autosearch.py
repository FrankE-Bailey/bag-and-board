import datetime
import os
import tempfile
import unittest

import catalogue
from activity import Activity
from autosearch import AutoSearch, Gate, Retrier, choose, release_fault
from sources import Hit


def local(y, m, d, hh=0, mm=0):
    return datetime.datetime(y, m, d, hh, mm).timestamp()


class FakeRunner:
    def __init__(self, issues):
        self.issues = issues  # rid -> issue dict

    def lookup(self, job, rid):
        iss = self.issues[rid]
        return "dc", Hit("dc", rid, iss["result_name"], 1), iss


class FakeDM:
    def __init__(self, runner):
        self.runner, self.queued, self.busy = runner, [], set()

    def in_pipeline(self, iid):
        return iid in self.busy

    def queue(self, job, rids):
        self.queued += rids
        return [dict(rid=r, issue_id=self.runner.issues[r]["issue_id"], ok=True, error=None) for r in rids]

    def queue_hit(self, name, hit, iss, job_id=None, rid=None):
        self.queued.append(hit.rid)
        return dict(rid=hit.rid, issue_id=iss["issue_id"], ok=True, error=None)


def iss(iid, variant=None):
    return dict(issue_id=iid, comic_id="A", series="Series A", number=iid, annual=False,
                result_name="Series A %s.cbz" % iid, variant=variant)


class GateCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cat = catalogue.Catalogue(os.path.join(self.tmp.name, "app.db"))
        self.now = local(2026, 12, 26, 15)
        self.free = 50e9
        self.feed = Activity()
        self.runner = FakeRunner({"r%d" % n: iss("i%d" % n) for n in range(1, 6)})
        self.runner.issues["v1"] = iss("i1", variant="Cover B")
        self.dm = FakeDM(self.runner)
        self.gate = self.make()

    def make(self):
        return Gate(self.cat, self.dm, self.tmp.name, self.feed, wall=lambda: self.now,
                    free_bytes=lambda path: self.free)

    def tearDown(self):
        self.tmp.cleanup()

    def said(self):
        return [e["msg"] for e in self.feed.since(0)]


class TestGate(GateCase):
    def test_queues_and_records(self):
        out = self.gate.queue("j1", ["r1", "r2"], "auto")
        self.assertEqual([x["ok"] for x in out], [True, True])
        self.assertEqual(self.dm.queued, ["r1", "r2"])
        self.assertEqual(self.gate.today_count(), 2)

    def test_pipeline_issues_skipped(self):
        self.dm.busy = {"i2"}
        out = self.gate.queue("j1", ["r1", "r2"], "auto")
        self.assertEqual(self.dm.queued, ["r1"])
        self.assertEqual(out[1]["ok"], False)
        self.assertIn("already on its way", out[1]["error"])

    def test_variant_covers_are_left_for_a_person(self):
        self.gate.queue("j1", ["r1", "v1"], "auto")
        self.assertEqual(self.dm.queued, ["r1"])

    def test_daily_cap_checked_before_every_queue_and_said_once(self):
        self.cat.settings_set("auto_daily_downloads", 2)
        self.gate.queue("j1", ["r1", "r2", "r3"], "auto")
        self.assertEqual(self.dm.queued, ["r1", "r2"])
        self.gate.queue("j2", ["r4"], "rss")
        self.assertEqual(self.dm.queued, ["r1", "r2"])
        self.assertEqual(sum("limit" in m for m in self.said()), 1)

    def test_cap_survives_a_restart_and_resets_at_midnight(self):
        self.cat.settings_set("auto_daily_downloads", 2)
        self.gate.queue("j1", ["r1", "r2"], "auto")
        self.gate = self.make()  # a restart: the count comes from the database
        self.gate.queue("j2", ["r3"], "auto")
        self.assertEqual(self.dm.queued, ["r1", "r2"])
        self.now = local(2026, 12, 27, 0, 1)
        self.gate.queue("j3", ["r3"], "auto")
        self.assertEqual(self.dm.queued, ["r1", "r2", "r3"])

    def test_low_free_space_stops_queueing(self):
        self.cat.settings_set("min_free_gb", 10)
        self.free = 9e9
        out = self.gate.queue("j1", ["r1"], "auto")
        self.assertEqual((self.dm.queued, out[0]["ok"]), ([], False))
        self.assertTrue(any("free" in m for m in self.said()))

    def test_queue_hit_through_the_gate(self):
        self.dm.busy = {"i2"}
        ok = self.gate.queue_hit("dc", Hit("dc", "x", "Series A 1.cbz", 1), iss("i1"), "rss")
        no = self.gate.queue_hit("dc", Hit("dc", "y", "Series A 2.cbz", 1), iss("i2"), "rss")
        self.assertEqual((ok["ok"], no["ok"]), (True, False))
        self.assertEqual(self.gate.today_count(), 1)


def cand(cid, n, annual=False):
    return dict(issue_id="%s%d" % (cid, n), comic_id=cid, series="Series " + cid, number=str(n), annual=annual)


class TestChoose(unittest.TestCase):
    def test_at_most_eight_series_and_batch_issues(self):
        cands = [cand(c, n) for n in range(1, 4) for c in "ABCDEFGHIJ"]  # best first, ten series interleaved
        got = choose(cands, batch=40, max_series=8)
        self.assertEqual([g[0] for g in got], list("ABCDEFGH"))
        self.assertEqual(sum(len(g[1]) for g in got), 24)
        got = choose(cands, batch=5, max_series=8)
        self.assertEqual([(g[0], [i["number"] for i in g[1]]) for g in got],
                         [("A", ["1"]), ("B", ["1"]), ("C", ["1"]), ("D", ["1"]), ("E", ["1"])])


class FakeJobs:
    def __init__(self):
        self.jobs, self.submitted = {}, []

    def submit(self, cid, series, issues, **kw):
        jid = "j%d" % (len(self.submitted) + 1)
        self.submitted.append((cid, series, [i["issue_id"] for i in issues], kw))
        self.jobs[jid] = dict(id=jid, scheduled=kw.get("scheduled"), state="queued")
        return jid


class FakeCat:
    """The settings and candidates AutoSearch reads, over a real catalogue's settings."""
    def __init__(self, cat, cands):
        self.cat, self.cands, self.asked = cat, cands, []

    def __getattr__(self, name):
        return getattr(self.cat, name)

    def auto_candidates(self, today, annuals_on, now, limit):
        self.asked.append(limit)
        return self.cands[:limit]

    def search_issues(self, comic_id, issue_ids, annuals_on, today):
        return [c for c in self.cands if c["comic_id"] == comic_id and c["issue_id"] in issue_ids]


class TestAutoSearch(GateCase):
    def auto(self):
        self.jobs = getattr(self, "jobs", None) or FakeJobs()
        self.fc = FakeCat(self.cat, [cand("A", 1), cand("A", 2), cand("B", 1, annual=True)])
        return AutoSearch(self.fc, self.jobs, self.feed, today=lambda: "2026-12-26", annuals_on=True,
                          wall=lambda: self.now, can_search=lambda: True)

    def test_first_run_ten_minutes_after_start(self):
        a = self.auto()
        self.assertFalse(a.due())
        self.now += 9 * 60
        self.assertFalse(a.due())
        self.now += 61
        self.assertTrue(a.due())

    def test_runs_every_n_hours_from_the_last_start_and_a_restart_keeps_it(self):
        a = self.auto()
        self.now += 601
        a.run_once()
        self.jobs.jobs.clear()  # its searches have finished
        self.now += 5 * 3600
        self.assertFalse(a.due())
        self.now += 3600
        self.assertTrue(a.due())
        b = self.auto()  # a restart well after the last run: still waits its 10 minutes
        self.assertFalse(b.due())
        self.now += 601
        self.assertTrue(b.due())

    def test_one_scheduled_smart_auto_job_per_series(self):
        a = self.auto()
        a.run_once()
        self.assertEqual([(s[0], s[2]) for s in self.jobs.submitted], [("A", ["A1", "A2"]), ("B", ["B1"])])
        self.assertTrue(all(s[3] == dict(auto=True, smart=True, scheduled=True) for s in self.jobs.submitted))
        st = a.status()
        self.assertEqual((st["last"]["searched"], st["last"]["series"]), (3, 2))

    def test_search_one_issue_now(self):
        a = self.auto()
        a.search_one("A", "A2", False)
        a.search_one("A", "gone", False)
        self.assertEqual([(s[0], s[2], s[3]) for s in self.jobs.submitted],
                         [("A", ["A2"], dict(auto=True, smart=False, scheduled=True))])

    def test_off_means_no_runs(self):
        a = self.auto()
        self.cat.settings_set("auto_search", False)
        self.now += 7 * 3600
        self.assertFalse(a.due())

    def test_waits_while_its_last_jobs_still_run(self):
        a = self.auto()
        self.now += 601
        a.run_once()
        self.now += 7 * 3600
        self.assertFalse(a.due())  # the last run's jobs are still queued
        for j in self.jobs.jobs.values():
            j["state"] = "done"
        self.assertTrue(a.due())

    def test_preview_and_queued_count(self):
        a = self.auto()
        self.assertEqual([(p["series"], p["numbers"]) for p in a.status()["preview"]],
                         [("Series A", ["1", "2"]), ("Series B", ["Annual 1"])])
        a.run_once()
        self.cat.record_auto_download(self.now + 5, "A1", "dc", "auto")
        self.assertEqual(a.status()["last"]["queued"], 1)


class TestReleaseFault(unittest.TestCase):
    def test_the_releases_fault(self):
        for why in ("Batman 001.cbz is damaged", "Batman 001.cbr holds no pages", "x.cbz is empty",
                    "x.rar holds no comic", "x.cbr can't be opened (unrar said 3)", "x.cbz is password-protected",
                    "unpacking x.part1.rar failed (unrar said 10)", "Disk full? no: the source said Failed",
                    "a.cbz is damaged; b.cbz holds no pages"):
            self.assertTrue(release_fault(why, from_source=why.startswith("Disk")), why)

    def test_our_fault(self):
        for why in ("unrar isn't installed, so x.cbr can't be unpacked", "Can't create staging folder: [Errno 28]",
                    "x.cbz holds y.cbz, which is already in staging", "there's no library folder to file a new series into",
                    "the issue isn't in the catalogue", "filing failed: PermissionError", "a.cbz is damaged; unrar isn't installed, so b.cbr can't be checked"):
            self.assertFalse(release_fault(why), why)


class FakeSlots:
    """The download manager as the retrier sees it."""
    def __init__(self):
        self.cleared = []

    def clear_slot(self, iid):
        self.cleared.append(iid)


class FakeNext:
    def __init__(self, nxt):
        self.nxt, self.asked = nxt, []

    def next_result(self, job_id, issue_id, bad):
        self.asked.append((job_id, issue_id, sorted(bad)))
        return self.nxt


class FakeGateQ:
    def __init__(self, ok=True, error=None):
        self.ok, self.error, self.queued = ok, error, []

    def queue_hit(self, name, hit, iss, how):
        self.queued.append((hit.name, iss["issue_id"], how))
        return dict(rid=hit.rid, issue_id=iss["issue_id"], ok=self.ok, error=self.error)


class TestRetrier(GateCase):
    ITEM = dict(issue_id="i1", comic_id="A", annual=False, name="Series A 001 (bad).cbz", src="dc", job_id="j1",
                series="Series A", number="1")

    def retrier(self, nxt=None, gate=None):
        self.slots, self.nxt, self.gq, self.again = FakeSlots(), FakeNext(nxt), gate or FakeGateQ(), []
        return Retrier(self.cat, self.slots, self.nxt, self.gq, self.feed, wall=lambda: self.now,
                       search_again=lambda cid, iid, annual: self.again.append((cid, iid, annual)))

    def test_bad_release_recorded_slot_cleared_next_result_queued(self):
        nxt = ("dc", Hit("dc", "2:b", "Series A 001 (good).cbz", 1), iss("i1"))
        r = self.retrier(nxt)
        r.failed(dict(self.ITEM), "Series A 001 (bad).cbz is damaged")
        self.assertEqual(self.cat.bad_releases("i1", False), {"series a 001 (bad).cbz": "Series A 001 (bad).cbz is damaged"})
        self.assertEqual(self.slots.cleared, ["i1"])
        self.assertEqual(self.nxt.asked, [("j1", "i1", ["series a 001 (bad).cbz"])])
        self.assertEqual(self.gq.queued, [("Series A 001 (good).cbz", "i1", "retry")])
        self.assertEqual(self.again, [])

    def test_no_next_result_or_its_search_expired_searches_again(self):
        r = self.retrier(None)
        r.failed(dict(self.ITEM), "x is damaged")
        self.assertEqual(self.again, [("A", "i1", False)])
        nxt = ("dc", Hit("dc", "2:b", "Series A 001 (good).cbz", 1), iss("i1"))
        r = self.retrier(nxt, FakeGateQ(ok=False, error="Search expired — search this series again."))
        r.failed(dict(self.ITEM, issue_id="i2"), "x is damaged")
        self.assertEqual(self.again, [("A", "i2", False)])

    def test_three_retries_a_day_then_it_waits(self):
        r = self.retrier(None)
        for _ in range(4):
            r.failed(dict(self.ITEM), "x is damaged")
        self.assertEqual(len(self.again), 3)
        self.assertEqual(len(self.slots.cleared), 4)  # its slot is still cleared
        self.now += 86400
        r.failed(dict(self.ITEM), "x is damaged")
        self.assertEqual(len(self.again), 4)

    def test_a_stall_is_abandoned_without_marking_the_release(self):
        r = self.retrier(None)
        r.failed(dict(self.ITEM), "no progress for 12 hours", bad=False)
        self.assertEqual(self.cat.bad_releases("i1", False), {})
        self.assertEqual((self.slots.cleared, self.again), (["i1"], [("A", "i1", False)]))

    def test_a_download_with_no_job_searches_again(self):
        nxt = ("dc", Hit("dc", "2:b", "x", 1), iss("i1"))
        r = self.retrier(nxt)
        r.failed(dict(self.ITEM, job_id=None), "x is damaged")
        self.assertEqual((self.nxt.asked, self.again), ([], [("A", "i1", False)]))


if __name__ == "__main__":
    unittest.main()
