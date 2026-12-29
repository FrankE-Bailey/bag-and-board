import datetime
import os
import tempfile
import unittest

import catalogue
from activity import Activity
from autosearch import DEFAULTS, AutoSearch, Gate, Retrier, choose, release_fault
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

    queued, again, ok = (), (), True

    def queue_hit(self, name, hit, iss, job_id=None, rid=None):
        self.queued += ((name, hit.name, iss["issue_id"], job_id),)
        return dict(ok=self.ok, error=None if self.ok else "it's turned off")

    def queue(self, job_id, rids):
        self.again += ((job_id, rids),)


class FakeNext:
    def __init__(self, nxt):
        self.nxt, self.asked = nxt, []

    def next_result(self, job_id, issue_id, bad, skip=()):
        self.asked.append((job_id, issue_id, sorted(bad)) + ((sorted(skip),) if skip else ()))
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
        r = self.retrier(nxt, FakeGateQ(ok=False, error="Everyone sharing it is banned for asking to be paid or verified: search again"))
        r.failed(dict(self.ITEM, issue_id="i3"), "Soulseek: bob: refused")
        self.assertEqual(self.again, [("A", "i3", False)])

    def test_three_retries_a_day_then_it_waits(self):
        r = self.retrier(None)
        for _ in range(4):
            r.failed(dict(self.ITEM), "x is damaged")
        self.assertEqual(len(self.again), 3)
        self.assertEqual(len(self.slots.cleared), 4)  # its slot is still cleared
        self.now += 86400
        r.failed(dict(self.ITEM), "x is damaged")
        self.assertEqual(len(self.again), 4)

    def test_a_soulseek_user_going_offline_isnt_the_releases_fault(self):
        r = self.retrier(None)
        r.failed(dict(self.ITEM, src="soulseek"), "Soulseek: bob: they're offline")
        self.assertEqual(self.cat.bad_releases("i1", False), {})
        self.assertEqual(self.nxt.asked, [("j1", "i1", [], [("soulseek", "series a 001 (bad).cbz")])])  # not from there again; elsewhere is fine
        r.failed(dict(self.ITEM, src="soulseek"), "Series A 001 (bad).cbz is damaged")
        self.assertEqual(list(self.cat.bad_releases("i1", False)), ["series a 001 (bad).cbz"])

    LONG = dict(ITEM, src="soulseek", rid="r1")

    def test_a_long_queue_is_left_for_another_source(self):
        r = self.retrier(("easynews", Hit("easynews", "e", "Series A 001 (bad).cbz", 1), iss("i1")))
        self.assertTrue(r.slow(dict(self.LONG), "500 others are ahead in bob's queue"))
        self.assertEqual(self.nxt.asked, [("j1", "i1", [], [("soulseek", "series a 001 (bad).cbz")])])
        self.assertEqual((self.slots.cleared, self.slots.queued), (["i1"], (("easynews", "Series A 001 (bad).cbz", "i1", "j1"),)))
        self.assertEqual((self.cat.bad_releases("i1", False), self.again), ({}, []))

    def test_with_nowhere_else_it_keeps_its_place(self):
        r = self.retrier(None)
        self.assertFalse(r.slow(dict(self.LONG), "500 others are ahead in bob's queue"))
        self.assertFalse(r.slow(dict(self.LONG, job_id=None), "500 others are ahead in bob's queue"))
        self.assertEqual((self.slots.cleared, self.slots.queued, self.again), ([], (), []))

    def test_a_scan_isnt_taken_for_a_digital_copy(self):
        r = self.retrier(("dc", Hit("dc", "d", "Series A 001 (2020) (c2c).cbz", 1), iss("i1")))
        self.assertFalse(r.slow(dict(self.LONG, name="Series A 001 (2020) (digital).cbz"), "500 others are ahead in bob's queue"))
        self.assertEqual(self.slots.cleared, [])

    def test_two_long_queues_are_never_swapped_back_and_forth(self):
        r = self.retrier(("soulseek", Hit("soulseek", "s", "Series A 001 (other).cbz", 1), iss("i1")))
        r.slow(dict(self.LONG), "500 others are ahead in bob's queue")
        r.slow(dict(self.LONG, name="Series A 001 (other).cbz"), "90 others are ahead in ann's queue")
        self.assertEqual(self.nxt.asked[1][3], [("soulseek", "series a 001 (bad).cbz"), ("soulseek", "series a 001 (other).cbz")])

    def test_a_source_that_wont_take_it_gives_the_place_back(self):
        r = self.retrier(("easynews", Hit("easynews", "e", "Series A 001 (bad).cbz", 1), iss("i1")))
        self.slots.ok = False
        self.assertFalse(r.slow(dict(self.LONG), "500 others are ahead in bob's queue"))
        self.assertEqual(self.slots.again, (("j1", ["r1"]),))

    def pick_from(self, *results):
        """A job with these results, offering the first not set aside, as the real one does."""
        def nxt(job, iid, bad, skip=()):
            return next(((n, Hit(n, "x", name, 1), iss("i1")) for n, name in results if (n, name.lower()) not in skip), None)
        self.nxt.next_result = nxt

    def test_an_expired_result_is_never_tried_again_in_a_loop(self):
        r = self.retrier(None)
        self.pick_from(("dc", "Series A 001 (2020).cbz"))
        self.slots.ok = False
        self.assertFalse(r.slow(dict(self.LONG), "500 others are ahead in bob's queue"))
        self.assertFalse(r.slow(dict(self.LONG), "500 others are ahead in bob's queue"))  # given its place back: a new row
        self.assertEqual((self.slots.cleared, len(self.slots.queued), self.slots.again), (["i1"], 1, (("j1", ["r1"]),)))

    def test_after_one_that_wont_take_it_the_next_is_tried(self):
        r = self.retrier(None)
        self.pick_from(("dc", "Series A 001 (2020).cbz"), ("easynews", "Series A 001 (2020).cbz"))
        take, tried = self.slots.queue_hit, []

        def queue_hit(name, *a, **k):
            tried.append(name)
            self.slots.ok = name == "easynews"
            return take(name, *a, **k)
        self.slots.queue_hit = queue_hit
        self.assertTrue(r.slow(dict(self.LONG), "500 others are ahead in bob's queue"))
        self.assertEqual((tried, self.slots.cleared, self.slots.again), (["dc", "easynews"], ["i1"], ()))

    def test_a_new_search_may_offer_the_same_name_again(self):
        r = self.retrier(None)
        self.pick_from(("dc", "Series A 001 (2020).cbz"))
        self.slots.ok = False
        r.slow(dict(self.LONG), "500 others are ahead in bob's queue")
        self.slots.ok = True
        self.assertTrue(r.slow(dict(self.LONG, job_id="j2"), "500 others are ahead in bob's queue"))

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


def scan(cid, n, year=2010, path=None):
    return dict(issue_id="%s%d" % (cid, n), comic_id=cid, series="Series " + cid, number=str(n), year=year, annual=False,
                status="Downloaded", path=path or "Q:\\c\\%s %03d.cbr" % (cid, n), height=1500)


class TestUpgrades(GateCase):
    def setUp(self):
        super().setUp()
        self.jobs, self.has = FakeJobs(), [scan("A", 1, 1990), scan("A", 2, 1991), scan("B", 1, 2024), scan("C", 1, 2005)]
        self.cat.settings_set("auto_upgrade", True)
        self.fc = FakeCat(self.cat, [cand("Z", 1)])
        self.fc.series_volume = lambda cid: None
        self.fc.series_shape = lambda cid: {"format": "issues", "count": 9, "name": None}
        self.fc.not_to_upgrade = lambda: ({"C"}, set())
        self.auto = AutoSearch(self.fc, self.jobs, self.feed, wall=lambda: self.now,
                               scans=lambda cid=None: [s for s in self.has if cid in (None, s["comic_id"])])

    def picked(self):
        return [(cid, [i["issue_id"] for i in g]) for cid, g in self.auto.pick_upgrades()]

    def test_off_until_turned_on(self):
        self.assertIs(DEFAULTS["auto_upgrade"], False)
        self.cat.settings_set("auto_upgrade", False)
        self.auto.run_once()
        self.assertEqual([s[0] for s in self.jobs.submitted], ["Z"])

    def test_newest_series_first_paused_and_bundles_left_alone(self):
        self.assertEqual(self.picked(), [("B", ["B1"]), ("A", ["A1", "A2"])])
        import library_index
        self.fc.not_to_upgrade = lambda: (set(), {library_index._key(self.has[0]["path"])})
        self.assertEqual(self.picked(), [("B", ["B1"]), ("C", ["C1"]), ("A", ["A2"])])

    def test_batch_wait_and_daily_limit(self):
        self.cat.settings_set("auto_upgrade_batch", 1)
        self.assertEqual(self.picked(), [("B", ["B1"])])
        self.cat.record_upgrade_searches([("B1", False)], self.now)
        self.assertEqual(self.picked(), [("A", ["A1"])])
        self.now += 31 * 86400
        self.cat.settings_set("auto_upgrade_batch", 9)
        self.assertEqual(self.picked(), [("A", ["A1", "A2"]), ("B", ["B1"])])
        self.cat.settings_set("auto_upgrade_daily", 1)
        self.cat.record_auto_download(self.now, "A1", "dc", "upgrade")
        self.assertEqual(self.picked(), [])

    def test_upgrades_alone(self):
        self.cat.settings_set("auto_search", False)
        self.assertTrue(self.auto.on())
        self.auto.run_once()
        self.assertEqual([(s[0], s[3].get("upgrade")) for s in self.jobs.submitted], [("B", True), ("A", True)])
        self.assertEqual(self.auto.status()["preview"], [])

    def test_a_failed_upgrade_is_looked_for_again_as_one(self):
        self.auto.search_one("A", "A2", False)
        [(cid, _, ids, kw)] = self.jobs.submitted
        self.assertEqual((cid, ids, kw["upgrade"]), ("A", ["A2"], True))

    def test_the_gate_counts_them_by_themselves(self):
        self.cat.settings_set("auto_upgrade_daily", 1)
        self.cat.settings_set("auto_daily_downloads", 1)
        for r in ("r1", "r2"):
            self.runner.issues[r]["upgrade_from"] = "Q:\\old.cbr"
        self.assertEqual([x["ok"] for x in self.gate.queue("j", ["r1", "r2", "r3", "r4"])], [True, False, True, False])
        self.assertEqual((self.gate.upgrades_today(), self.gate.today_count()), (1, 1))

    # --- the report
    def finish(self, results, **kw):
        """Every job done: results is issue_id -> rows."""
        for (cid, name, ids, opts), j in zip(self.jobs.submitted, self.jobs.jobs.values()):
            j.update(state="done", settled=True, upgrade=opts.get("upgrade", False), issues=[
                dict(issue=dict(issue_id=i, series=name, number=i[1:], annual=False), results=results.get(i, [])) for i in ids])
            j.update(kw)

    def test_one_report_when_everything_is_done(self):
        self.auto.run_once()
        self.assertIsNone(self.auto.report())
        self.finish({"A1": [{"best": True}]}, settled=False)
        self.assertIsNone(self.auto.report())  # done, but its picks aren't queued yet
        self.finish({"A1": [{"best": True}]})
        self.cat.record_auto_download(self.now, "Z1", "dc", "auto")
        self.cat.record_auto_download(self.now, "B1", "dc", "upgrade")
        self.assertEqual(self.auto.report(), "Automatic search is done. Downloading 1: Series Z #1. Digital copies for 1 scan: "
                         "Series B #1. Found but not downloaded (already on its way, or a limit was reached): Series A #1. "
                         "Not found: Series A #2 (digital).")
        self.assertEqual(self.feed.since(0)[-1]["event"], "auto_report")
        self.assertIsNone(self.auto.report())
        self.assertEqual(self.picked(), [])  # all three were looked for just now

    def test_a_failed_search_says_nothing_about_what_exists(self):
        self.auto.run_once()
        self.finish({}, errored=True)
        self.assertEqual(self.auto.report(), "Automatic search is done. Nothing new to download. 4 couldn't be searched properly.")
        self.assertEqual(len(self.picked()), 2)

    def test_a_restart_mid_run_says_nothing(self):
        self.auto.run_once()
        self.jobs.jobs.clear()
        self.assertIsNone(self.auto.report())
        self.assertIsNone(self.auto.report())


if __name__ == "__main__":
    unittest.main()
