import datetime
import os
import tempfile
import unittest

import catalogue
from activity import Activity
from autosearch import Gate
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


if __name__ == "__main__":
    unittest.main()
