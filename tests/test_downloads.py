import os
import sqlite3
import tempfile
import threading
import unittest

from activity import Activity
from airdcpp import AirDCError, Bundle
from downloads import DownloadManager
from mylar_api import MylarApiError
from sources import DCSource, Hit, Progress, SourceError, folder_key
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
        self.rechecks = []

    def recheck_files(self, comic_id):
        self.rechecks.append(comic_id)
        return "null"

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
        src, _, hid = rid.partition(":") if rid.startswith(("easynews:", "usenet:")) else ("dc", "", rid)
        return src, Hit(src, hid, self.names[rid], 1), dict(self.issue, result_name=self.names[rid])


class FakeSource:
    def __init__(self, name):
        self.name, self.downloads, self.prog, self.fail_progress = name, [], {}, None

    def download(self, hit, target):
        self.downloads.append((hit.id, target))

    def progress(self):
        if self.fail_progress:
            raise self.fail_progress
        return dict(self.prog)

    def status(self):
        return "ok"


class Set:
    def __init__(self, *srcs):
        self.srcs = list(srcs)

    def enabled(self):
        return self.srcs

    def get(self, name):
        return next((s for s in self.srcs if s.name == name), None)


class TestDownloads(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.staging = os.path.join(self.tmp.name, "staging")
        os.makedirs(self.staging)
        self.db = os.path.join(self.tmp.name, "mylar.db")
        make_fixture_db(self.db)
        self.air, self.mylar, self.runner = FakeAir(), FakeMylar(), FakeRunner()
        self.now = 1000.0
        self.dm = DownloadManager(self.air, self.mylar, self.runner, self.staging, self.db, poll=0.01,
                                  clock=lambda: self.now)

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

    def test_row_records_when_it_last_changed(self):
        self.wall = 1_766_000_000.0
        self.dm.wall = lambda: self.wall
        self.dm.queue("j1", ["1:R1"])
        self.assertEqual(self.dm.items()[0]["since"], 1_766_000_000.0)
        self.wall += 90
        self.dm.tick()  # nothing changed: the time stays
        self.assertEqual(self.dm.items()[0]["since"], 1_766_000_000.0)
        self.finish()
        self.dm.tick()  # finished, then handed to Mylar
        self.assertEqual(self.dm.items()[0]["since"], 1_766_000_090.0)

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


    def file_it(self):
        """Queue #2, let it finish and be handed to Mylar, then Mylar moves the file out of staging."""
        self.dm.queue("j1", ["1:R1"])
        self.finish()
        self.dm.tick()
        self.assertTrue(self.dm.items()[0]["filed"])
        os.remove(os.path.join(self.sub(), "Series A 002 (2020).cbz"))
        self.air.bundle_list = []  # AirDC++ drops a finished bundle from its queue

    def test_filed_item_cleared_after_five_minutes(self):
        self.file_it()
        self.now += 299
        self.dm.tick()
        self.assertEqual(len(self.dm.items()), 1)
        self.now += 2
        self.dm.tick()
        self.assertEqual(self.dm.items(), [])
        self.assertFalse(os.path.exists(self.sub()))  # the empty staging folder goes too
        self.assertEqual(self.mylar.calls, [(self.sub(), "Series A 002 (2020).cbz", "a2", "A")])  # not re-filed

    def test_filed_item_kept_while_file_still_in_staging(self):
        # Mylar didn't move it: keep the row so the problem stays visible, and don't hand it over again
        self.dm.queue("j1", ["1:R1"])
        self.finish()
        self.dm.tick()
        self.now += 600
        self.dm.tick()
        self.assertEqual(len(self.dm.items()), 1)
        self.assertEqual(len(self.mylar.calls), 1)

    def test_failed_item_not_cleared(self):
        self.dm.queue("j1", ["1:R1"])
        self.finish(state="failed", error="Disk full")
        self.dm.tick()
        self.now += 600
        self.dm.tick()
        self.assertEqual([i["state"] for i in self.dm.items()], ["failed"])


    # --- workarounds for files Mylar won't take --------------------------
    def set_db(self, sql, *args):
        c = sqlite3.connect(self.db)
        c.execute(sql, args)
        c.commit()
        c.close()

    def test_dotted_date_tidied_before_handoff(self):
        # Mylar reads "(1990.06)" as the issue number; hand it "(1990)" instead
        self.dm.queue("j1", ["1:R1"])
        self.finish(name="Series A 002 (2020.06) (c2c).cbr")
        self.dm.tick()
        self.assertEqual(self.mylar.calls, [(self.sub(), "Series A 002 (2020) (c2c).cbr", "a2", "A")])
        self.assertEqual(os.listdir(self.sub()), ["Series A 002 (2020) (c2c).cbr"])

    def test_bare_date_tidied_before_handoff(self):
        # "Series A 002 - 202006" is read as series "Series A 002", issue #202006; hand it "(2020)" instead
        self.dm.queue("j1", ["1:R1"])
        self.finish(name="Series A 002 - 202006.cbz")
        self.dm.tick()
        self.assertEqual(self.mylar.calls, [(self.sub(), "Series A 002 (2020).cbz", "a2", "A")])
        self.assertEqual(os.listdir(self.sub()), ["Series A 002 (2020).cbz"])

    def test_bare_year_month_not_mistaken_inside_other_numbers(self):
        from downloads import _tidy
        for name in ("Series A 202006.cbz", "Series A 002 - 2020061.cbz", "2000 AD 002 - 198713.cbz"):
            open(os.path.join(self.tmp.name, name), "w").close()
            self.assertEqual(_tidy(self.tmp.name, name), name)

    def handed_over_but_not_taken(self):
        self.library = os.path.join(self.tmp.name, "library", "Series A")
        self.set_db("update comics set ComicLocation=? where ComicID='A'", self.library)
        self.dm.queue("j1", ["1:R1"])
        self.finish()
        self.dm.tick()
        self.air.bundle_list = []

    def test_rescan_fallback_when_mylar_leaves_the_file(self):
        self.handed_over_but_not_taken()
        self.now += 599
        self.dm.tick()
        self.assertEqual(self.mylar.rechecks, [])
        self.now += 2
        self.dm.tick()
        self.assertEqual(os.listdir(self.library), ["Series A 002 (2020).cbz"])
        self.assertEqual(self.mylar.rechecks, ["A"])
        self.assertFalse(os.path.exists(self.sub()))
        self.dm.tick()
        self.assertEqual(self.mylar.rechecks, ["A"])  # only once
        self.set_db("update issues set Status='Downloaded' where IssueID='a2'")
        self.now += 61
        self.dm.tick()
        self.assertEqual(self.dm.items(), [])  # filed by the rescan, so it clears

    def test_rescan_fallback_reads_folder_from_store(self):
        # with the app's catalogue, the series folder comes from it, not from a fresh look at Mylar's DB
        import catalogue
        self.library = os.path.join(self.tmp.name, "library", "Series A")
        self.set_db("update comics set ComicLocation=? where ComicID='A'", self.library)
        cat = catalogue.Catalogue(os.path.join(self.tmp.name, "app.db"))
        cat.sync_from_mylar(self.db)
        self.set_db("update comics set ComicLocation=? where ComicID='A'", os.path.join(self.tmp.name, "elsewhere"))
        self.dm = DownloadManager(self.air, self.mylar, self.runner, self.staging, self.db, poll=0.01,
                                  clock=lambda: self.now, store=cat)
        self.dm.queue("j1", ["1:R1"])
        self.finish()
        self.dm.tick()
        self.air.bundle_list = []
        self.now += 601
        self.dm.tick()
        self.assertEqual(os.listdir(self.library), ["Series A 002 (2020).cbz"])

    def test_rescan_fallback_not_recognised_shows_failed(self):
        self.handed_over_but_not_taken()
        self.now += 601
        self.dm.tick()
        self.now += 61
        self.dm.tick()
        item = self.dm.items()[0]
        self.assertEqual(item["state"], "failed")
        self.assertIn("rescan", item["error"])

    def test_rescan_fallback_never_overwrites(self):
        self.handed_over_but_not_taken()
        os.makedirs(self.library)
        with open(os.path.join(self.library, "Series A 002 (2020).cbz"), "wb") as f:
            f.write(b"a different scan")
        self.now += 601
        self.dm.tick()
        self.assertEqual(self.mylar.rechecks, [])
        self.assertEqual(os.listdir(self.sub()), ["Series A 002 (2020).cbz"])
        item = self.dm.items()[0]
        self.assertEqual(item["state"], "failed")
        self.assertIn("already", item["error"])

    def test_rescan_fallback_drops_an_identical_duplicate(self):
        # the same file was downloaded again; the series folder already holds it byte for byte
        self.handed_over_but_not_taken()
        os.makedirs(self.library)
        open(os.path.join(self.library, "Series A 002 (2020).cbz"), "wb").close()
        self.now += 601
        self.dm.tick()
        self.assertFalse(os.path.exists(self.sub()))  # staged copy removed
        self.assertEqual(os.listdir(self.library), ["Series A 002 (2020).cbz"])
        self.assertEqual(self.mylar.rechecks, ["A"])
        self.assertNotEqual(self.dm.items()[0]["state"], "failed")
        self.set_db("update issues set Status='Downloaded' where IssueID='a2'")
        self.now += 61
        self.dm.tick()
        self.assertEqual(self.dm.items(), [])


class TestUpgrade(unittest.TestCase):
    """Upgrade mode: a digital download replaces the scan in the series folder."""
    NEW = "Series A 002 (2020) (digital) (Zone-Empire).cbz"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.staging = os.path.join(self.tmp.name, "staging")
        self.library = os.path.join(self.tmp.name, "lib")
        os.makedirs(self.staging)
        os.makedirs(self.library)
        self.old = os.path.join(self.library, "Series A 002 (2020).cbz")
        with open(self.old, "wb") as f:
            f.write(b"the old scan")
        self.db = os.path.join(self.tmp.name, "mylar.db")
        make_fixture_db(self.db)
        self.air, self.mylar, self.runner = FakeAir(), FakeMylar(), FakeRunner()
        self.runner.issue = dict(self.runner.issue, status="Scan · 1400 px", upgrade_from=self.old)
        self.now, self.height, self.recycled, self.noted = 1000.0, 3056, [], []
        self.dm = self.manager()

    def manager(self):
        def recycle(path):
            self.recycled.append(path)
            os.remove(path)
        return DownloadManager(self.air, self.mylar, self.runner, self.staging, self.db, clock=lambda: self.now,
                               measure=lambda path: self.height, recycle=recycle,
                               on_upgrade=lambda *a: self.noted.append(a))

    def tearDown(self):
        self.tmp.cleanup()

    def sub(self):
        return os.path.join(self.staging, "a2")

    def finish(self):
        with open(os.path.join(self.sub(), self.NEW), "wb") as f:
            f.write(b"digital pages")
        self.air.bundle_list = [Bundle(id=1, name=self.NEW, target=os.path.join(self.sub(), self.NEW),
                                       state="finished", progress=1.0, error=None)]

    def test_digital_download_replaces_the_scan(self):
        self.dm.queue("j1", ["1:R1"])
        self.finish()
        self.dm.tick()
        new = os.path.join(self.library, self.NEW)
        self.assertEqual(self.recycled, [self.old])
        self.assertEqual(sorted(os.listdir(self.library)), [self.NEW])
        self.assertFalse(os.path.exists(self.sub()))
        self.assertEqual(self.mylar.calls, [])  # not handed to Mylar: its duplicate check could keep the scan
        self.assertEqual(self.mylar.rechecks, ["A"])
        self.assertEqual(self.noted, [("a2", new, 3056, self.runner.issue["comic_id"], False)])
        item = self.dm.items()[0]
        self.assertTrue(item["filed"])
        self.assertIn("replaced Series A 002 (2020).cbz", item["mylar_msg"])
        self.dm._clear_done()
        self.assertEqual(len(self.dm.items()), 1)  # waits for Mylar's rescan to be checked
        c = sqlite3.connect(self.db)
        c.execute("update issues set Status='Downloaded' where IssueID='a2'")
        c.commit()
        c.close()
        self.now += 301
        self.dm.tick()
        self.assertEqual(self.dm.items(), [])

    def test_a_download_that_is_not_digital_keeps_the_scan(self):
        self.height = 1437
        self.dm.queue("j1", ["1:R1"])
        self.finish()
        self.dm.tick()
        self.dm.tick()
        self.assertEqual(self.recycled, [])
        self.assertTrue(os.path.exists(self.old))
        self.assertTrue(os.path.exists(os.path.join(self.sub(), self.NEW)))  # kept to look at
        item = self.dm.items()[0]
        self.assertEqual(item["state"], "failed")
        self.assertIn("1437 px", item["error"])
        self.assertEqual((self.mylar.calls, self.mylar.rechecks), ([], []))

    def test_an_upgrade_left_in_staging_is_still_an_upgrade_after_a_restart(self):
        self.dm.queue("j1", ["1:R1"])
        self.finish()
        self.air.bundle_list = []
        self.dm = self.manager()  # the finder restarted: the queue is gone, the staging folder isn't
        self.dm.tick()
        self.assertEqual(self.recycled, [self.old])
        self.assertEqual(self.mylar.calls, [])
        self.assertEqual(sorted(os.listdir(self.library)), [self.NEW])


class TestWatchdog(unittest.TestCase):
    def setUp(self):
        self.now = 1000.0
        self.dm = DownloadManager(FakeAir(), FakeMylar(), FakeRunner(), "unused", "unused", clock=lambda: self.now,
                                  stall_after=120)
        self.release = threading.Event()

    def tearDown(self):
        self.release.set()

    def watcher(self, target):
        t = threading.Thread(target=target, daemon=True)
        t.start()
        self.dm._watcher = t
        self.dm.last_tick = self.now
        return t

    def test_quiet_while_passes_keep_finishing(self):
        def stuck_here():
            self.release.wait()
        self.watcher(stuck_here)
        self.now += 100
        self.assertIsNone(self.dm.check_stall())

    def test_stall_reports_watcher_stack_once_then_recovery(self):
        def stuck_here():
            self.release.wait()
        self.watcher(stuck_here)
        self.now += 200
        level, text = self.dm.check_stall()
        self.assertEqual(level, "error")
        self.assertIn("200 s", text)
        self.assertIn("stuck_here", text)  # the stack shows where it's stuck
        self.assertIsNone(self.dm.check_stall())  # once per stall
        self.dm.last_tick = self.now
        level, text = self.dm.check_stall()
        self.assertEqual(level, "info")
        self.assertIn("running again", text)

    def test_dead_watcher_reported(self):
        t = self.watcher(lambda: None)
        t.join()
        level, text = self.dm.check_stall()
        self.assertEqual(level, "error")
        self.assertIn("stopped", text)
        self.assertIsNone(self.dm.check_stall())


if __name__ == "__main__":
    unittest.main()


class TestDownloadsFromSources(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.staging = os.path.join(self.tmp.name, "staging")
        os.makedirs(self.staging)
        self.db = os.path.join(self.tmp.name, "mylar.db")
        make_fixture_db(self.db)
        self.air, self.mylar, self.runner = FakeAir(), FakeMylar(), FakeRunner()
        self.runner.names["easynews:h1"] = "Series A 002 (2020) (digital).cbz"
        self.runner.names["usenet:AltHub|g1"] = "Series A 002 (2020) (digital) (other).cbz"
        self.en, self.us, self.feed = FakeSource("easynews"), FakeSource("usenet"), Activity()
        self.dm = DownloadManager(self.air, self.mylar, self.runner, self.staging, self.db, poll=0.01,
                                  clock=lambda: 1000.0, feed=self.feed,
                                  sources=Set(DCSource(self.air, 0, 0), self.en, self.us))

    def tearDown(self):
        self.tmp.cleanup()

    def test_queue_uses_the_hits_source(self):
        out = self.dm.queue("j1", ["easynews:h1"])
        self.assertEqual([x["ok"] for x in out], [True])
        self.assertEqual(self.en.downloads, [("h1", os.path.join(self.staging, "a2") + os.sep)])
        self.assertEqual(self.air.downloads, [])

    def test_queue_reports_a_source_error(self):
        self.en.download = lambda hit, target: (_ for _ in ()).throw(SourceError("auth", "Easynews refused the login"))
        out = self.dm.queue("j1", ["easynews:h1"])
        self.assertEqual((out[0]["ok"], out[0]["error"]), (False, "Easynews refused the login"))

    def test_tick_reads_progress_from_every_source(self):
        self.dm.queue("j1", ["easynews:h1"])
        self.en.prog = {folder_key(os.path.join(self.staging, "a2")): Progress("downloading", 0.4)}
        self.dm.tick()
        item = self.dm.items()[0]
        self.assertEqual((item["state"], item["progress"]), ("downloading", 0.4))

    def test_source_progress_failure_skipped(self):
        self.dm.queue("j1", ["1:R1"])
        sub = os.path.join(self.staging, "a2")
        self.air.bundle_list = [Bundle(1, "x.cbz", os.path.join(sub, "x.cbz"), "downloading", 0.5, None)]
        self.en.fail_progress = SourceError("unreachable", "Easynews didn't answer")
        self.dm.tick()
        self.dm.tick()
        item = self.dm.items()[0]
        self.assertEqual((item["state"], item["progress"]), ("downloading", 0.5))
        said = [e for e in self.feed.since(0) if "Easynews didn't answer" in e["msg"]]
        self.assertEqual(len(said), 1)  # once per change, not every pass

    def test_row_shows_source(self):
        self.dm.queue("j1", ["easynews:h1"])
        self.assertEqual(self.dm.items()[0]["source"], "Easynews")


    def test_retry_on_another_source_follows_its_own_progress(self):
        key = folder_key(os.path.join(self.staging, "a2"))
        self.dm.queue("j1", ["easynews:h1"])
        self.en.prog = {key: Progress("failed", 0.2, "Gave up after 5 tries")}
        self.dm.tick()
        self.assertEqual(self.dm.items()[0]["state"], "failed")
        out = self.dm.queue("j1", ["usenet:AltHub|g1"])
        self.assertEqual([x["ok"] for x in out], [True])
        self.us.prog = {key: Progress("downloading", 0.5)}
        self.dm.tick()  # Easynews still remembers its failure for this folder
        item = self.dm.items()[0]
        self.assertEqual((item["state"], item["progress"], item["source"]), ("downloading", 0.5, "Usenet"))

class FakeFiler:
    """Files by emptying the staging folder (filed), or holds it the way the real one does."""
    def __init__(self, staging):
        self.staging, self.calls, self.hold = staging, [], None

    def file(self, issue_id, comic_id, annual, upgrade_from=None, source=""):
        import filing
        self.calls.append((issue_id, comic_id, annual, upgrade_from, source))
        sub = os.path.join(self.staging, issue_id)
        if self.hold:
            with open(os.path.join(sub, filing.HOLD_MARK), "w", encoding="utf-8") as f:
                f.write(self.hold)
            return filing.Outcome("held", self.hold, [])
        for n in os.listdir(sub):
            os.remove(os.path.join(sub, n))
        os.rmdir(sub)
        return filing.Outcome("filed", "filed as Series A 002 (2020).cbz in Pub A\\Series A", ["x"])


class TestFilingPositions(unittest.TestCase):
    tearDown, sub, finish = TestDownloads.tearDown, TestDownloads.sub, TestDownloads.finish

    def setUp(self):
        TestDownloads.setUp(self)
        self.position = 2
        self.filer = FakeFiler(self.staging)
        self.dm = DownloadManager(self.air, self.mylar, self.runner, self.staging, self.db, poll=0.01,
                                  clock=lambda: self.now, filer=self.filer, position=lambda: self.position)

    def test_position_1_unchanged(self):
        self.position = 1
        self.dm.queue("j1", ["1:R1"])
        self.finish()
        self.dm.tick()
        self.assertEqual(self.mylar.calls, [(self.sub(), "Series A 002 (2020).cbz", "a2", "A")])
        self.assertEqual(self.filer.calls, [])

    def test_position_2_files_through_filer(self):
        self.dm.queue("j1", ["1:R1"])
        self.finish()
        self.dm.tick()
        self.assertEqual(self.filer.calls, [("a2", "A", False, None, "dc")])
        self.assertEqual(self.mylar.calls, [])
        item = self.dm.items()[0]
        self.assertTrue(item["filed"])
        self.assertEqual(item["filed_by"], "app")
        self.assertEqual(item["mylar_msg"], "filed as Series A 002 (2020).cbz in Pub A\\Series A")
        self.now += 400
        self.dm.tick()
        self.assertEqual(self.dm.items(), [])  # cleared like any filed row

    def test_held_outcome_fails_the_row(self):
        self.filer.hold = "the name doesn't match Series A #2"
        self.dm.queue("j1", ["1:R1"])
        self.finish()
        self.dm.tick()
        item = self.dm.items()[0]
        self.assertEqual((item["state"], item["error"]), ("failed", "the name doesn't match Series A #2"))
        self.assertTrue(item["held"])
        self.dm.tick()
        self.dm.tick()
        self.assertEqual(len(self.filer.calls), 1)

    def test_rar_only_folder_counts_as_finished_at_position_2(self):
        self.dm.queue("j1", ["1:R1"])
        os.makedirs(self.sub(), exist_ok=True)
        open(os.path.join(self.sub(), "x.part1.rar"), "wb").close()
        self.dm.tick()
        self.assertEqual(self.dm.items()[0]["state"], "finished")
        self.assertEqual(len(self.filer.calls), 1)

    def test_held_folder_not_refiled(self):
        import filing
        for pos in (1, 2, 3):
            self.position = pos
            os.makedirs(self.sub("aa1"), exist_ok=True)
            open(os.path.join(self.sub("aa1"), "Series A Annual 001.cbz"), "wb").close()
            with open(os.path.join(self.sub("aa1"), filing.HOLD_MARK), "w") as f:
                f.write("path too long")
            self.dm.tick()
            self.dm.tick()
            self.assertEqual((self.filer.calls, self.mylar.calls), ([], []), pos)

    def test_held_folder_after_restart_shows_held(self):
        import filing
        os.makedirs(self.sub("a3"))
        open(os.path.join(self.sub("a3"), "Series A 003 (2020).cbz"), "wb").close()
        with open(os.path.join(self.sub("a3"), filing.HOLD_MARK), "w", encoding="utf-8") as f:
            f.write("path too long")
        self.dm.tick()
        [item] = self.dm.items()
        self.assertEqual((item["issue_id"], item["state"], item["held"], item["error"]), ("a3", "failed", True, "path too long"))
        self.assertEqual(self.filer.calls, [])
        self.assertTrue(self.dm.retry("a3"))
        self.dm.tick()
        self.assertEqual(len(self.filer.calls), 1)

    def test_filer_crash_holds_the_row(self):
        def boom(*a, **k):
            raise RuntimeError("unexpected")
        self.filer.file = boom
        self.dm.queue("j1", ["1:R1"])
        self.finish()
        self.dm.tick()  # never raises out of the watcher
        item = self.dm.items()[0]
        self.assertEqual((item["state"], item["held"]), ("failed", True))
        self.assertIn("unexpected", item["error"])

    def test_orphan_at_position_2_goes_through_filer(self):
        os.makedirs(self.sub("a3"))
        open(os.path.join(self.sub("a3"), "Series A 003 (2020).cbz"), "wb").close()
        self.dm.tick()
        self.assertEqual(self.filer.calls, [("a3", "A", False, None, "")])
        self.assertEqual(self.mylar.calls, [])

    def test_position_read_when_filing(self):
        self.position = 1
        self.dm.queue("j1", ["1:R1"])
        self.dm.tick()
        self.position = 2
        self.finish()
        self.dm.tick()
        self.assertEqual(len(self.filer.calls), 1)
        self.assertEqual(self.mylar.calls, [])

    def test_retry_clears_hold(self):
        import filing
        self.filer.hold = "path too long"
        self.dm.queue("j1", ["1:R1"])
        self.finish()
        self.dm.tick()
        self.filer.hold = None
        self.assertTrue(self.dm.retry("a2"))
        self.assertFalse(os.path.exists(os.path.join(self.sub(), filing.HOLD_MARK)))
        item = self.dm.items()[0]
        self.assertEqual((item["state"], item["error"], item["filed"], item["held"]), ("finished", None, False, False))
        self.dm.tick()
        self.assertEqual(len(self.filer.calls), 2)
        self.assertTrue(self.dm.items()[0]["filed"])
        self.assertFalse(self.dm.retry("nope"))

    def test_undone_filing_shows_held(self):
        import filing
        self.dm.queue("j1", ["1:R1"])
        self.finish()
        self.dm.tick()
        self.assertTrue(self.dm.items()[0]["filed"])
        self.finish()  # Undo in Filing history put it back in staging, held
        with open(os.path.join(self.sub(), filing.HOLD_MARK), "w", encoding="utf-8") as f:
            f.write("undone")
        self.dm.tick()
        item = self.dm.items()[0]
        self.assertEqual((item["state"], item["error"], item["held"]), ("failed", "undone", True))
        self.assertEqual(len(self.filer.calls), 1)

    def test_retry_of_a_held_folder_with_no_row(self):
        import filing
        os.makedirs(self.sub("aa1"))
        open(os.path.join(self.sub("aa1"), "Series A Annual 001.cbz"), "wb").close()
        open(os.path.join(self.sub("aa1"), filing.HOLD_MARK), "w").close()
        self.assertTrue(self.dm.retry("aa1"))
        self.dm.tick()
        self.assertEqual(len(self.filer.calls), 1)

    def test_rescan_stuck_only_at_position_1(self):
        self.position = 1
        self.dm.queue("j1", ["1:R1"])
        self.finish()
        self.dm.tick()  # handed to Mylar, which leaves it
        self.position = 2
        self.now += 700
        self.dm.tick()
        self.assertEqual(self.mylar.rechecks, [])
        self.assertTrue(os.path.exists(os.path.join(self.sub(), "Series A 002 (2020).cbz")))


class TestRecycle(unittest.TestCase):
    def test_recycle_picks_file_or_folder(self):
        import downloads
        calls, real = [], downloads.subprocess.run
        downloads.subprocess.run = lambda args, **kw: calls.append(args[-1])
        try:
            with tempfile.TemporaryDirectory() as d:
                f = os.path.join(d, "x.cbz")
                open(f, "w").close()
                with self.assertRaises(OSError):  # the fake run leaves it there
                    downloads.recycle(f)
                with self.assertRaises(OSError):
                    downloads.recycle(d)
        finally:
            downloads.subprocess.run = real
        self.assertIn("DeleteFile(", calls[0])
        self.assertIn("DeleteDirectory(", calls[1])



class TestRestoredRowsKeepTheirTitles(TestFilingPositions):
    """After a restart, a row rebuilt from the staging folder shows its series and number."""
    def setUp(self):
        TestFilingPositions.setUp(self)
        import catalogue
        cat = catalogue.Catalogue(os.path.join(self.tmp.name, "app.db"))
        cat.sync_from_mylar(self.db)
        self.dm = DownloadManager(self.air, self.mylar, self.runner, self.staging, self.db, poll=0.01,
                                  clock=lambda: self.now, filer=self.filer, position=lambda: self.position, store=cat)

    def test_held_row(self):
        import filing
        os.makedirs(self.sub("a3"))
        open(os.path.join(self.sub("a3"), "Series A 003 (2020).cbz"), "wb").close()
        with open(os.path.join(self.sub("a3"), filing.HOLD_MARK), "w", encoding="utf-8") as f:
            f.write("path too long")
        self.dm.tick()
        [item] = self.dm.items()
        self.assertEqual((item["series"], item["number"]), ("Series A", "3"))

    def test_left_in_staging_row(self):
        os.makedirs(self.sub("a3"))
        open(os.path.join(self.sub("a3"), "Series A 003 (2020).cbz"), "wb").close()
        self.dm.tick()
        [item] = self.dm.items()
        self.assertEqual((item["series"], item["number"]), ("Series A", "3"))


class TestOnQueued(TestDownloads):
    """Spec 2c: ComicVine's details are fetched when a download is queued, not when it is filed."""
    def test_called_once_per_queued_issue(self):
        got = []
        self.dm = DownloadManager(self.air, self.mylar, self.runner, self.staging, self.db, poll=0.01,
                                  clock=lambda: self.now, on_queued=got.append)
        self.dm.queue("j1", ["1:R1"])
        self.dm.queue("j1", ["1:R1"])  # already queued: refused, not fetched again
        self.assertEqual(got, ["a2"])

    def test_a_failing_hook_never_stops_the_queue(self):
        def boom(iid):
            raise RuntimeError("no")
        self.dm = DownloadManager(self.air, self.mylar, self.runner, self.staging, self.db, poll=0.01,
                                  clock=lambda: self.now, on_queued=boom)
        self.assertTrue(self.dm.queue("j1", ["1:R1"])[0]["ok"])
