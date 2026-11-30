import os
import tempfile
import unittest

from airdcpp import AirDCError, Bundle
from downloads import DownloadManager
from mylar_api import MylarApiError
from tests.fakes import make_fixture_db


class FakeAir:
    def __init__(self):
        self.downloads = []
        self.bundle_list = []
        self.fail = None

    def download(self, inst, rid, target):
        if self.fail:
            raise self.fail
        self.downloads.append((inst, rid, target))

    def bundles(self):
        return list(self.bundle_list)


class FakeMylar:
    def __init__(self):
        self.calls = []
        self.fail_times = 0

    def force_process(self, folder, filename, issue_id, comic_id):
        if getattr(self, "reject", False):
            raise MylarApiError("Issue not found", unreachable=False)
        if self.fail_times:
            self.fail_times -= 1
            raise MylarApiError("Mylar not reachable", unreachable=True)
        self.calls.append((folder, filename, issue_id, comic_id))
        return "Successfully submitted request for post-processing for " + filename


class FakeRunner:
    def __init__(self):
        self.issue = dict(issue_id="a2", comic_id="A", series="Series A", number="2", year=2020,
                          status="Wanted", annual=False)
        self.names = {"1:R1": "Series A 002 (2020).cbz", "1:R2": "Series A 002 (2020) (alt).cbz"}

    def lookup(self, job, rid):
        if rid not in self.names:
            raise KeyError(rid)
        inst, res = rid.split(":")
        return int(inst), res, dict(self.issue, result_name=self.names[rid])


class TestDownloads(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.staging = os.path.join(self.tmp.name, "staging")
        os.makedirs(self.staging)
        self.db = os.path.join(self.tmp.name, "mylar.db")
        make_fixture_db(self.db)
        self.air, self.mylar, self.runner = FakeAir(), FakeMylar(), FakeRunner()
        self.dm = DownloadManager(self.air, self.mylar, self.runner, self.staging, self.db, poll=0.01)

    def tearDown(self):
        self.tmp.cleanup()

    def sub(self, iid="a2"):
        return os.path.join(self.staging, iid)

    def finish(self, iid="a2", name="Series A 002 (2020).cbz", state="finished", error=None):
        os.makedirs(self.sub(iid), exist_ok=True)
        if state == "finished":
            open(os.path.join(self.sub(iid), name), "wb").close()
        self.air.bundle_list = [Bundle(id=1, name=name, target=os.path.join(self.sub(iid), name), state=state,
                                       progress=1.0 if state == "finished" else 0.1, error=error)]

    def test_queue_targets_staging(self):
        res = self.dm.queue("j1", ["1:R1"])
        self.assertEqual(res, [dict(rid="1:R1", issue_id="a2", ok=True, error=None)])
        self.assertEqual(self.air.downloads, [(1, "R1", self.sub() + os.sep)])
        item = self.dm.items()[0]
        self.assertEqual((item["series"], item["number"], item["state"], item["filed"]),
                         ("Series A", "2", "queued", False))

    def test_finished_bundle_triggers_force_process_once(self):
        self.dm.queue("j1", ["1:R1"])
        self.air.bundle_list = [Bundle(id=1, name="x", target=os.path.join(self.sub(), "Series A 002 (2020).cbz"),
                                       state="queued", progress=0.0, error=None)]
        self.dm.tick()
        self.assertEqual(self.mylar.calls, [])
        self.finish()
        self.dm.tick()
        self.dm.tick()
        self.assertEqual(self.mylar.calls, [(self.sub(), "Series A 002 (2020).cbz", "a2", "A")])
        item = self.dm.items()[0]
        self.assertTrue(item["filed"])
        self.assertEqual(item["state"], "finished")

    def test_failed_bundle_reports_error(self):
        self.dm.queue("j1", ["1:R1"])
        self.finish(state="failed", error="Disk full")
        self.dm.tick()
        item = self.dm.items()[0]
        self.assertEqual((item["state"], item["error"]), ("failed", "Disk full"))
        self.assertEqual(self.mylar.calls, [])

    def test_mylar_down_retries(self):
        self.dm.queue("j1", ["1:R1"])
        self.finish()
        self.mylar.fail_times = 1
        self.dm.tick()
        item = self.dm.items()[0]
        self.assertFalse(item["filed"])
        self.assertIn("will retry", item["mylar_msg"])
        self.dm.tick()
        self.assertTrue(self.dm.items()[0]["filed"])
        self.assertEqual(len(self.mylar.calls), 1)

    def test_orphan_staging_processed_on_start(self):
        os.makedirs(self.sub("aa1"))
        open(os.path.join(self.sub("aa1"), "Series A Annual 001.cbz"), "wb").close()
        os.makedirs(self.sub("a3"))
        open(os.path.join(self.sub("a3"), "notes.txt"), "wb").close()
        self.dm.tick()
        self.assertEqual(self.mylar.calls, [(self.sub("aa1"), "Series A Annual 001.cbz", "aa1", "A")])
        self.dm.tick()
        self.assertEqual(len(self.mylar.calls), 1)

    def test_orphan_with_active_bundle_waits(self):
        os.makedirs(self.sub("a3"))
        open(os.path.join(self.sub("a3"), "Series A 003.cbz"), "wb").close()
        self.air.bundle_list = [Bundle(id=9, name="x", target=os.path.join(self.sub("a3"), "Series A 003.cbz"),
                                       state="downloading", progress=0.5, error=None)]
        self.dm.tick()
        self.assertEqual(self.mylar.calls, [])

    def test_download_expired_instance(self):
        self.air.fail = AirDCError("expired", "Search expired")
        res = self.dm.queue("j1", ["1:R1"])
        self.assertEqual(res[0]["ok"], False)
        self.assertEqual(res[0]["error"], "Search expired — search this series again.")

    def test_one_pick_per_issue(self):
        res = self.dm.queue("j1", ["1:R1", "1:R2"])
        self.assertEqual([r["ok"] for r in res], [True, False])
        self.assertIn("already queued", res[1]["error"])
        self.assertEqual(len(self.air.downloads), 1)
        res = self.dm.queue("j1", ["1:R2"])
        self.assertFalse(res[0]["ok"])

    def test_requeue_after_failure_allowed(self):
        self.dm.queue("j1", ["1:R1"])
        self.finish(state="failed", error="Disk full")
        self.dm.tick()
        self.assertTrue(self.dm.queue("j1", ["1:R2"])[0]["ok"])

    def test_mylar_rejection_not_retried(self):
        self.dm.queue("j1", ["1:R1"])
        self.finish()
        self.mylar.reject = True
        self.dm.tick()
        self.dm.tick()
        item = self.dm.items()[0]
        self.assertEqual(item["state"], "failed")
        self.assertIn("Issue not found", item["error"])
        self.assertFalse(item["filed"])

    def test_unknown_pick(self):
        res = self.dm.queue("j1", ["1:nope"])
        self.assertFalse(res[0]["ok"])
        self.assertEqual(self.air.downloads, [])

    def test_airdc_down_during_tick_keeps_items(self):
        self.dm.queue("j1", ["1:R1"])

        def boom():
            raise AirDCError("unreachable", "down")
        self.air.bundles = boom
        self.dm.tick()
        self.assertEqual(len(self.dm.items()), 1)


if __name__ == "__main__":
    unittest.main()
