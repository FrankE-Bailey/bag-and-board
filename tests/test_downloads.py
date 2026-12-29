import os
import shutil
import sqlite3
import tempfile
import threading
import unittest

from activity import Activity
from airdcpp import AirDCError, Bundle
from downloads import CancelError, DownloadManager
from sources import DCSource, Hit, Progress, SourceError, folder_key
from tests.fakes import make_fixture_db
from tests.fixture_catalogue import seed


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



class FakeRunner:
    def __init__(self):
        self.issue = dict(issue_id="a2", comic_id="A", series="Series A", number="2", year=2020,
                          status="Wanted", annual=False)
        self.names = {"1:R1": "Series A 002 (2020).cbz", "1:R2": "Series A 002 (2020) (alt).cbz",
                      "1:V1": "Series A 002 (2020) (Cover Only).cbz"}
        self.variant = {"1:V1": "Cover Only"}

    def lookup(self, job, rid):
        if rid not in self.names:
            raise KeyError(rid)
        src, _, hid = rid.partition(":") if rid.startswith(("easynews:", "usenet:")) else ("dc", "", rid)
        return src, Hit(src, hid, self.names[rid], 1), dict(self.issue, result_name=self.names[rid],
                                                            variant=self.variant.get(rid))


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


class FakeFiler:
    """Files by emptying the staging folder (filed), or holds it the way the real one does."""
    def __init__(self, staging):
        self.staging, self.calls, self.hold = staging, [], None

    def file(self, issue_id, comic_id, annual, upgrade_from=None, source="", sub=None):
        import filing
        self.calls.append((issue_id, comic_id, annual, upgrade_from, source) + ((sub,) if sub else ()))
        sub = os.path.join(self.staging, sub or issue_id)
        if self.hold:
            with open(os.path.join(sub, filing.HOLD_MARK), "w", encoding="utf-8") as f:
                f.write(self.hold)
            return filing.Outcome("held", self.hold, [])
        for n in os.listdir(sub):
            os.remove(os.path.join(sub, n))
        os.rmdir(sub)
        return filing.Outcome("filed", "filed as Series A 002 (2020).cbz in Pub A\\Series A", ["x"])



class TestDownloads(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.staging = os.path.join(self.tmp.name, "staging")
        os.makedirs(self.staging)
        self.db = os.path.join(self.tmp.name, "fixture.db")
        make_fixture_db(self.db)
        self.air, self.runner = FakeAir(), FakeRunner()
        import catalogue
        self.cat = catalogue.Catalogue(os.path.join(self.tmp.name, "app.db"))
        seed(self.cat, self.db)
        self.filer = FakeFiler(self.staging)
        self.now = 1000.0
        self.dm = DownloadManager(self.air, self.runner, self.staging, poll=0.01, clock=lambda: self.now,
                                  filer=self.filer, store=self.cat)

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

    def test_queue_hit_without_a_job(self):
        iss = dict(self.runner.issue, result_name="Series A 002 (2020).cbz")
        res = self.dm.queue_hit("dc", Hit("dc", "1:R1", "Series A 002 (2020).cbz", 1), iss)
        self.assertEqual(res, dict(rid="dc:1:R1", issue_id="a2", ok=True, error=None))
        self.assertEqual(self.air.downloads, [(1, "R1", self.sub() + os.sep)])
        self.assertEqual((self.dm.items()[0]["job_id"], self.dm.items()[0]["rid"]), (None, "dc:1:R1"))

    def test_rows_remember_their_job_and_result(self):
        self.dm.queue("j1", ["1:R1"])
        self.assertEqual((self.dm.items()[0]["job_id"], self.dm.items()[0]["rid"]), ("j1", "1:R1"))

    def test_in_pipeline(self):
        self.assertFalse(self.dm.in_pipeline("a2"))
        self.dm.queue("j1", ["1:R1"])
        self.assertTrue(self.dm.in_pipeline("a2"))
        self.dm.items_by_issue["a2"]["state"] = "failed"
        self.assertFalse(self.dm.in_pipeline("a2"))  # failed, and its staging folder is empty
        open(os.path.join(self.sub(), "x.cbz"), "wb").close()
        self.assertTrue(self.dm.in_pipeline("a2"))  # but a file waiting in staging (held, or no row yet) is
        self.assertFalse(self.dm.in_pipeline("a9"))

    def test_queue_targets_staging(self):
        res = self.dm.queue("j1", ["1:R1"])
        self.assertEqual(res, [dict(rid="1:R1", issue_id="a2", ok=True, error=None)])
        self.assertEqual(self.air.downloads, [(1, "R1", self.sub() + os.sep)])
        item = self.dm.items()[0]
        self.assertEqual((item["series"], item["number"], item["state"], item["filed"]),
                         ("Series A", "2", "queued", False))

    def test_finished_bundle_filed_once(self):
        self.dm.queue("j1", ["1:R1"])
        self.air.bundle_list = [Bundle(id=1, name="x", target=os.path.join(self.sub(), "Series A 002 (2020).cbz"),
                                       state="queued", progress=0.0, error=None)]
        self.dm.tick()
        self.assertEqual(self.filer.calls, [])
        self.finish()
        self.dm.tick()
        self.dm.tick()
        self.assertEqual(self.filer.calls, [("a2", "A", False, None, "dc")])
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
        self.dm.tick()  # finished, then filed
        self.assertEqual(self.dm.items()[0]["since"], 1_766_000_090.0)

    def test_failed_bundle_reports_error(self):
        self.dm.queue("j1", ["1:R1"])
        self.finish(state="failed", error="Disk full")
        self.dm.tick()
        item = self.dm.items()[0]
        self.assertEqual((item["state"], item["error"]), ("failed", "Disk full"))
        self.assertEqual(self.filer.calls, [])
        self.assertTrue(any(e["event"] == "failed" and "Disk full" in e["msg"] for e in self.dm.feed.since(0)))

    def test_orphan_staging_processed_on_start(self):
        os.makedirs(self.sub("aa1"))
        open(os.path.join(self.sub("aa1"), "Series A Annual 001.cbz"), "wb").close()
        os.makedirs(self.sub("a3"))
        open(os.path.join(self.sub("a3"), "notes.txt"), "wb").close()
        self.dm.tick()
        self.assertEqual(self.filer.calls, [("aa1", "A", True, None, "")])
        self.dm.tick()
        self.assertEqual(len(self.filer.calls), 1)

    def test_orphan_with_active_bundle_waits(self):
        os.makedirs(self.sub("a3"))
        open(os.path.join(self.sub("a3"), "Series A 003.cbz"), "wb").close()
        self.air.bundle_list = [Bundle(id=9, name="x", target=os.path.join(self.sub("a3"), "Series A 003.cbz"),
                                       state="downloading", progress=0.5, error=None)]
        self.dm.tick()
        self.assertEqual(self.filer.calls, [])

    def test_a_download_still_coming_after_a_restart_has_its_row_again(self):
        os.makedirs(self.sub("a3"))
        b = Bundle(id=9, name="Series A 003.cbz", target=os.path.join(self.sub("a3"), "Series A 003.cbz"),
                   state="queued", progress=0.0, error=None)
        self.air.bundle_list = [b]
        self.dm.tick()
        self.assertEqual(self.dm.items(), [])  # one pass could be looking at a download just cancelled
        self.dm.tick()
        i, = self.dm.items()
        self.assertEqual((i["issue_id"], i["series"], i["number"], i["name"], i["state"], i["src"], i["source"], i["filed"]),
                         ("a3", "Series A", "3", "Series A 003.cbz", "queued", "dc", "DC", False))
        open(os.path.join(self.sub("a3"), "Series A 003.cbz"), "wb").close()
        self.air.bundle_list = [Bundle(id=9, name=b.name, target=b.target, state="finished", progress=1.0, error=None)]
        self.dm.tick()
        self.assertEqual(self.filer.calls, [("a3", "A", False, None, "dc")])

    def test_a_long_queue_found_before_the_row_is_back_is_still_searched_for(self):
        os.makedirs(self.sub("a3"))
        slow = []
        self.dm.on_slow = lambda rows: slow.append([(i["issue_id"], i["comic_id"], why) for i, why in rows])
        p = Progress("failed", 0.0, "Soulseek: 500 ahead", slow="500 ahead")
        self.dm._progress = lambda: ({"soulseek": {folder_key(self.sub("a3")): p}}, {})
        for _ in range(3):
            self.dm.tick()
        self.assertEqual(slow, [[("a3", "A", "500 ahead")]])

    def test_a_row_back_after_a_restart_can_be_cancelled(self):
        os.makedirs(self.sub("a3"))
        self.air.bundle_list = [Bundle(id=9, name="Series A 003.cbz", target=os.path.join(self.sub("a3"), "x.cbz"),
                                       state="queued", progress=0.0, error=None)]
        self.dm.tick()
        self.dm.tick()
        forgot = []
        self.air.forget, self.dm.recycle = forgot.append, shutil.rmtree
        self.assertEqual(self.dm.cancel("a3"), 1)
        self.assertEqual((forgot, os.path.isdir(self.sub("a3"))), ([self.sub("a3")], False))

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
        """Queue #2, let it finish and be filed (the filer empties the staging folder)."""
        self.dm.queue("j1", ["1:R1"])
        self.finish()
        self.dm.tick()
        self.assertTrue(self.dm.items()[0]["filed"])
        self.air.bundle_list = []  # AirDC++ drops a finished bundle from its queue

    def test_filed_item_cleared_after_five_minutes(self):
        self.file_it()
        self.now += 299
        self.dm.tick()
        self.assertEqual(len(self.dm.items()), 1)
        self.now += 2
        self.dm.tick()
        self.assertEqual(self.dm.items(), [])
        self.assertFalse(os.path.exists(self.sub()))
        self.assertEqual(len(self.filer.calls), 1)  # not re-filed

    def test_failed_item_not_cleared(self):
        self.dm.queue("j1", ["1:R1"])
        self.finish(state="failed", error="Disk full")
        self.dm.tick()
        self.now += 600
        self.dm.tick()
        self.assertEqual([i["state"] for i in self.dm.items()], ["failed"])



class TestWatchdog(unittest.TestCase):
    def setUp(self):
        self.now = 1000.0
        self.dm = DownloadManager(FakeAir(), FakeRunner(), "unused", clock=lambda: self.now,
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
        self.db = os.path.join(self.tmp.name, "fixture.db")
        make_fixture_db(self.db)
        self.air, self.runner = FakeAir(), FakeRunner()
        self.runner.names["easynews:h1"] = "Series A 002 (2020) (digital).cbz"
        self.runner.names["usenet:AltHub|g1"] = "Series A 002 (2020) (digital) (other).cbz"
        self.en, self.us, self.feed = FakeSource("easynews"), FakeSource("usenet"), Activity()
        self.dm = DownloadManager(self.air, self.runner, self.staging, poll=0.01, clock=lambda: 1000.0, feed=self.feed,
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

    def test_a_row_carries_its_place_in_line(self):
        item = self.dm.items_by_issue["PLACED"] = dict(issue_id="PLACED", comic_id="1", series="Die", number="3", name="x.cbz",
                                                       state="queued", progress=0.0, error=None, filed=False, msg=None,
                                                       src="soulseek", source="Soulseek", since=0)
        for place in ((12, "bob"), (7, "bob"), None):
            p = Progress("queued", 0.0, place=place)
            self.dm._progress = lambda p=p: ({"soulseek": {folder_key(self.dm._sub("PLACED")): p}}, {})
            self.dm.tick()
            self.assertEqual(item["place"], place)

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
        self.assertEqual(said[0]["event"], "source_down:easynews")  # notifications say it after an hour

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


PACK = "Series A 001-006 (2020) (digital).zip"


class PackRunner(FakeRunner):
    """A search of Series A #2 and #4 whose result gc:5-0 is a pack of #1-6."""

    def __init__(self):
        super().__init__()
        self.four = dict(self.issue, issue_id="a4", number="4")

    def lookup(self, job, rid):
        if rid != "getcomics:5-0":
            return super().lookup(job, rid)
        return "getcomics", Hit("getcomics", "5-0", PACK, 300, key="5-0", pack=(1, 6)), \
            dict(self.issue, result_name=PACK, variant=None)

    def pack_cover(self, job, rid):
        return [dict(self.issue), dict(self.four)] if rid == "getcomics:5-0" else []


class TestPackDownloads(unittest.TestCase):
    def setUp(self):
        import packs
        self.tmp = tempfile.TemporaryDirectory()
        self.staging = os.path.join(self.tmp.name, "staging")
        os.makedirs(self.staging)
        self.db = os.path.join(self.tmp.name, "fixture.db")
        make_fixture_db(self.db)
        import catalogue
        self.cat = catalogue.Catalogue(os.path.join(self.tmp.name, "app.db"))
        seed(self.cat, self.db)
        self.air, self.runner, self.feed = FakeAir(), PackRunner(), Activity()
        self.gc = FakeSource("getcomics")
        self.filer = FakeFiler(self.staging)
        self.binned = []
        self.dm = self.make()
        self.pdir = os.path.join(self.staging, packs.folder_name("getcomics", "5-0"))

    def make(self):
        dm = DownloadManager(self.air, self.runner, self.staging, poll=0.01, clock=lambda: 1000.0, feed=self.feed,
                             sources=Set(DCSource(self.air, 0, 0), self.gc), filer=self.filer, store=self.cat)
        dm.recycle = self.bin
        return dm

    def bin(self, path):
        self.binned.append(os.path.basename(path))
        os.remove(path)

    def tearDown(self):
        self.tmp.cleanup()

    def land(self, names):
        import zipfile
        with zipfile.ZipFile(os.path.join(self.pdir, PACK), "w") as z:
            for n in names:
                z.writestr(n, b"PK\x03\x04" + n.encode())
        self.gc.prog = {folder_key(self.pdir): Progress("finished", 1.0)}

    def test_one_download_one_row_per_covered_issue(self):
        import packs
        out = self.dm.queue("j1", ["getcomics:5-0"])
        self.assertEqual([x["ok"] for x in out], [True])
        self.assertEqual(self.gc.downloads, [("5-0", self.pdir + os.sep)])
        rows = sorted(self.dm.items(), key=lambda i: i["issue_id"])
        self.assertEqual([(r["issue_id"], r["pack_name"], r["source"]) for r in rows],
                         [("a2", PACK, "GetComics"), ("a4", PACK, "GetComics")])
        m = packs.read_manifest(self.pdir)
        self.assertEqual(([i["issue_id"] for i in m["issues"]], m["comic_id"]), (["a2", "a4"], "A"))

    def test_cancelling_one_row_cancels_the_whole_pack(self):
        forgot, binned = [], []
        self.gc.forget = forgot.append
        self.dm.recycle = lambda p: (binned.append(p), shutil.rmtree(p))
        self.dm.queue("j1", ["getcomics:5-0"])
        self.assertEqual(self.dm.cancel("a4"), 2)
        self.assertEqual((self.dm.items(), forgot, binned), ([], [self.pdir], [self.pdir]))

    def test_rows_follow_the_packs_progress(self):
        self.dm.queue("j1", ["getcomics:5-0"])
        self.gc.prog = {folder_key(self.pdir): Progress("downloading", 0.3)}
        self.dm.tick()
        self.assertEqual({(i["state"], i["progress"]) for i in self.dm.items()}, {("downloading", 0.3)})

    def test_same_pack_again_is_ok_and_not_downloaded_twice(self):
        self.dm.queue("j1", ["getcomics:5-0"])
        out = self.dm.queue("j1", ["getcomics:5-0"])
        self.assertEqual([(x["ok"], x["error"]) for x in out], [(True, None)])
        self.assertEqual(len(self.gc.downloads), 1)

    def test_issue_already_queued_keeps_its_own_download(self):
        self.dm.queue("j1", ["1:R1"])  # #2 from DC
        out = self.dm.queue("j1", ["getcomics:5-0"])  # picked for #2: #2 is busy, so it fails, and nothing starts
        self.assertEqual(out[0]["ok"], False)
        self.assertEqual(self.gc.downloads, [])

    def test_finished_pack_is_split_and_filed(self):
        self.dm.queue("j1", ["getcomics:5-0"])
        self.land(["Series A 00%d (2020) (digital).cbz" % n for n in range(1, 7)])
        self.dm.tick()
        self.assertEqual(sorted(c[0] for c in self.filer.calls), ["a2", "a4"])
        self.assertTrue(all(i["filed"] and i["state"] == "finished" for i in self.dm.items()))
        self.assertFalse(os.path.exists(self.pdir))
        self.assertIn(PACK, self.binned)
        self.assertIn("Series A 001 (2020) (digital).cbz", self.binned)

    def test_issue_not_in_the_pack_fails(self):
        self.dm.queue("j1", ["getcomics:5-0"])
        self.land(["Series A 002 (2020) (digital).cbz"])
        self.dm.tick()
        rows = {i["issue_id"]: i for i in self.dm.items()}
        self.assertEqual(rows["a2"]["filed"], True)
        self.assertEqual((rows["a4"]["state"], rows["a4"]["error"]), ("failed", "#4 isn't in the pack"))

    def test_split_failure_holds_the_pack(self):
        import filing
        self.dm.queue("j1", ["getcomics:5-0"])
        with open(os.path.join(self.pdir, PACK), "wb") as f:
            f.write(b"broken")
        self.gc.prog = {folder_key(self.pdir): Progress("finished", 1.0)}
        self.dm.tick()
        self.assertTrue(all(i["state"] == "failed" and "can't be opened" in i["error"] for i in self.dm.items()))
        self.assertTrue(os.path.exists(os.path.join(self.pdir, filing.HOLD_MARK)))

    def test_failed_pack_fails_every_row(self):
        self.dm.queue("j1", ["getcomics:5-0"])
        self.gc.prog = {folder_key(self.pdir): Progress("failed", 0.0, "Gave up on every GetComics link")}
        self.dm.tick()
        self.assertEqual({i["state"] for i in self.dm.items()}, {"failed"})

    def test_rows_exist_before_the_download_starts(self):
        # a source that lands the file at once must never meet a watcher pass that takes the pack for a leftover
        seen = []
        self.gc.download = lambda hit, target: seen.append(sorted(i["issue_id"] for i in self.dm.items()))
        self.dm.queue("j1", ["getcomics:5-0"])
        self.assertEqual(seen, [["a2", "a4"]])

    def test_rows_removed_when_the_download_cant_start(self):
        def refuse(hit, target):
            raise SourceError("other", "nope")
        self.gc.download = refuse
        out = self.dm.queue("j1", ["getcomics:5-0"])
        self.assertEqual((out[0]["ok"], out[0]["error"], self.dm.items()), (False, "nope", []))

    def test_a_pack_still_coming_after_a_restart_has_its_rows_again(self):
        self.dm.queue("j1", ["getcomics:5-0"])
        self.gc.prog = {folder_key(self.pdir): Progress("downloading", 0.4)}
        dm = self.make()
        dm.tick()
        dm.tick()
        self.assertEqual([(i["issue_id"], i["state"], i["progress"], i["src"]) for i in dm.items()],
                         [("a2", "downloading", 0.4, "getcomics"), ("a4", "downloading", 0.4, "getcomics")])
        self.land(["Series A 002 (2020).cbz", "Series A 004 (2020).cbz"])
        dm.tick()
        self.assertEqual(sorted(c[0] for c in self.filer.calls), ["a2", "a4"])

    def test_a_finished_pack_left_after_a_restart_is_split(self):
        self.dm.queue("j1", ["getcomics:5-0"])
        self.land(["Series A 002 (2020).cbz", "Series A 004 (2020).cbz"])
        self.gc.prog = {}
        dm = self.make()  # a restart: no rows, the pack folder still there
        dm.tick()
        dm.tick()
        self.assertEqual(sorted(c[0] for c in self.filer.calls), ["a2", "a4"])


class TestFiling(unittest.TestCase):
    tearDown, sub, finish = TestDownloads.tearDown, TestDownloads.sub, TestDownloads.finish

    def setUp(self):
        TestDownloads.setUp(self)

    def test_files_through_filer(self):
        self.dm.queue("j1", ["1:R1"])
        self.finish()
        self.dm.tick()
        self.assertEqual(self.filer.calls, [("a2", "A", False, None, "dc")])
        item = self.dm.items()[0]
        self.assertTrue(item["filed"])
        self.assertEqual(item["filed_by"], "app")
        self.assertEqual(item["msg"], "filed as Series A 002 (2020).cbz in Pub A\\Series A")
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

    def test_rar_only_folder_counts_as_finished(self):
        self.dm.queue("j1", ["1:R1"])
        os.makedirs(self.sub(), exist_ok=True)
        open(os.path.join(self.sub(), "x.part1.rar"), "wb").close()
        self.dm.tick()
        self.assertEqual(self.dm.items()[0]["state"], "finished")
        self.assertEqual(len(self.filer.calls), 1)

    def test_held_folder_not_refiled(self):
        import filing
        os.makedirs(self.sub("aa1"), exist_ok=True)
        open(os.path.join(self.sub("aa1"), "Series A Annual 001.cbz"), "wb").close()
        with open(os.path.join(self.sub("aa1"), filing.HOLD_MARK), "w") as f:
            f.write("path too long")
        self.dm.tick()
        self.dm.tick()
        self.assertEqual(self.filer.calls, [])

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

    def held(self):
        self.filer.hold = "ComicInfo.xml says #3"
        self.dm.queue("j1", ["1:R1"])
        self.finish()
        self.dm.tick()
        self.dm.tick()
        self.assertTrue(self.dm.items()[0]["held"])

    def test_held_row_goes_with_its_folder(self):
        self.held()
        shutil.rmtree(self.sub())  # filed by hand
        self.dm.tick()
        self.assertEqual(self.dm.items(), [])

    def test_held_row_goes_when_only_its_mark_is_left(self):
        self.held()
        os.remove(os.path.join(self.sub(), "Series A 002 (2020).cbz"))
        self.dm.tick()
        self.dm.tick()
        self.assertEqual(self.dm.items(), [])
        self.assertFalse(os.path.exists(self.sub()))

    def test_held_row_stays_while_the_staging_drive_is_away(self):
        self.held()
        os.rename(self.staging, self.staging + "-away")
        self.dm.tick()
        self.assertTrue(self.dm.items()[0]["held"])
        os.rename(self.staging + "-away", self.staging)
        self.dm.tick()
        self.assertTrue(self.dm.items()[0]["held"])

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

    def test_upgrade_pick_hands_the_old_file_to_the_filer(self):
        import downloads
        old = "q:\\lib\\Series A 002 (2020).cbr"
        self.runner.issue = dict(self.runner.issue, upgrade_from=old)
        self.filer.hold = "path too long"  # held, so the staging folder (and its mark) stays to look at
        self.dm.queue("j1", ["1:R1"])
        with open(os.path.join(self.sub(), downloads.UPGRADE_MARK), encoding="utf-8") as f:
            self.assertEqual(f.read(), old)
        self.finish()
        self.dm.tick()
        self.assertEqual(self.filer.calls, [("a2", "A", False, old, "dc")])

    def test_filed_row_kept_while_a_comic_is_still_in_staging(self):
        import filing
        leave = self.filer.file

        def filed_but_left(issue_id, *a, **k):  # reports filed, yet the comic stays behind
            self.filer.calls.append((issue_id,) + a)
            return filing.Outcome("filed", "filed", ["x"])
        self.filer.file = filed_but_left
        self.dm.queue("j1", ["1:R1"])
        self.finish()
        self.dm.tick()
        self.air.bundle_list = []
        self.now += 10_000
        self.dm.tick()
        self.assertEqual([i["issue_id"] for i in self.dm.items()], ["a2"])  # the left-over file still shows
        os.remove(os.path.join(self.sub(), "Series A 002 (2020).cbz"))
        self.dm.tick()
        self.assertEqual(self.dm.items(), [])
        self.filer.file = leave

    def test_variant_queued_beside_the_issue(self):
        import filing
        res = self.dm.queue("j1", ["1:R1", "1:V1"])
        self.assertEqual([(r["issue_id"], r["ok"]) for r in res], [("a2", True), ("a2", True)])
        rows = {i["name"]: i for i in self.dm.items()}
        v = rows["Series A 002 (2020) (Cover Only).cbz"]
        self.assertRegex(v["issue_id"], r"^a2\.v[0-9a-f]{8}$")
        self.assertEqual((v["of_issue"], v["variant"]), ("a2", "Cover Only"))
        self.assertEqual(self.air.downloads[1], (1, "V1", self.sub(v["issue_id"]) + os.sep))
        with open(os.path.join(self.sub(v["issue_id"]), filing.VARIANT_MARK), encoding="utf-8") as f:
            self.assertEqual(f.read(), "Cover Only")

    def test_same_variant_twice_is_refused(self):
        self.dm.queue("j1", ["1:V1"])
        [r] = self.dm.queue("j1", ["1:V1"])
        self.assertFalse(r["ok"])
        self.assertIn("already queued", r["error"])

    def test_variant_filed_from_its_own_folder(self):
        self.dm.queue("j1", ["1:V1"])
        vsub = self.dm.items()[0]["issue_id"]
        self.finish(vsub, "Series A 002 (2020) (Cover Only).cbz")
        self.dm.tick()
        self.assertEqual(self.filer.calls, [("a2", "A", False, None, "dc", vsub)])

    def test_variant_left_in_staging_is_filed_after_a_restart(self):
        import filing
        os.makedirs(self.sub("a2.v0badc0de"))
        open(os.path.join(self.sub("a2.v0badc0de"), "Series A 002 (2020) (Cover Only).cbz"), "wb").close()
        with open(os.path.join(self.sub("a2.v0badc0de"), filing.VARIANT_MARK), "w", encoding="utf-8") as f:
            f.write("Cover Only")
        self.dm.tick()
        self.assertEqual(self.filer.calls, [("a2", "A", False, None, "", "a2.v0badc0de")])
        self.assertEqual(self.dm.items()[0]["series"], "Series A")

    def test_orphan_goes_through_filer(self):
        os.makedirs(self.sub("a3"))
        open(os.path.join(self.sub("a3"), "Series A 003 (2020).cbz"), "wb").close()
        self.dm.tick()
        self.assertEqual(self.filer.calls, [("a3", "A", False, None, "")])

    def test_an_upgrade_left_in_staging_is_still_an_upgrade_after_a_restart(self):
        import downloads
        os.makedirs(self.sub("a3"))
        open(os.path.join(self.sub("a3"), "Series A 003 (2020) (digital).cbz"), "wb").close()
        with open(os.path.join(self.sub("a3"), downloads.UPGRADE_MARK), "w", encoding="utf-8") as f:
            f.write("q:\\lib\\Series A 003 (2020).cbr")
        self.dm.tick()
        self.assertEqual(self.filer.calls, [("a3", "A", False, "q:\\lib\\Series A 003 (2020).cbr", "")])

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

class TestRestoredRowsKeepTheirTitles(TestFiling):
    """After a restart, a row rebuilt from the staging folder shows its series and number."""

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
        self.dm = DownloadManager(self.air, self.runner, self.staging, poll=0.01,
                                  clock=lambda: self.now, on_queued=got.append)
        self.dm.queue("j1", ["1:R1"])
        self.dm.queue("j1", ["1:R1"])  # already queued: refused, not fetched again
        self.assertEqual(got, ["a2"])

    def test_a_failing_hook_never_stops_the_queue(self):
        def boom(iid):
            raise RuntimeError("no")
        self.dm = DownloadManager(self.air, self.runner, self.staging, poll=0.01,
                                  clock=lambda: self.now, on_queued=boom)
        self.assertTrue(self.dm.queue("j1", ["1:R1"])[0]["ok"])


class TestFailedReleases(unittest.TestCase):
    """A failed download goes to on_failed(item, why, bad) once; clear_slot empties its slot."""
    tearDown, sub, finish = TestDownloads.tearDown, TestDownloads.sub, TestDownloads.finish

    def setUp(self):
        TestDownloads.setUp(self)
        self.calls, self.recycled, self.forgot = [], [], []
        self.dm.on_failed = lambda item, why, bad: self.calls.append((item["issue_id"], why, bad))
        self.dm.recycle = lambda p: (self.recycled.append(p), __import__('shutil').rmtree(p))
        self.air.forget = self.forgot.append

    def test_a_source_failure_is_the_releases_fault(self):
        self.dm.queue("j1", ["1:R1"])
        self.finish(state="failed", error="Disk full")
        self.dm.tick()
        self.dm.tick()
        self.assertEqual(self.calls, [("a2", "Disk full", True)])

    def long_queue(self, **row):
        self.dm.queue("j1", ["1:R1"])
        self.dm.items_by_issue["a2"].update(row)
        why = "500 others are ahead in bob's queue"
        self.dm._progress = lambda: ({"dc": {folder_key(self.sub("a2")): Progress("failed", 0.0, "Soulseek: " + why, slow=why)}}, {})
        self.dm.tick()
        return why

    def test_a_long_queue_is_handed_over(self):
        slow = []
        self.dm.on_slow = lambda rows: slow.append([(i["issue_id"], why) for i, why in rows])
        why = self.long_queue()
        self.assertEqual((slow, self.calls), ([[("a2", why)]], []))
        self.dm.tick()  # still there: whoever took it over couldn't, so it's a failed download like any other
        self.assertEqual((len(slow), [c[0] for c in self.calls]), (1, ["a2"]))

    def test_a_variants_long_queue_is_a_failure_to_see(self):
        self.dm.on_slow = lambda rows: self.fail("variant covers are left for you")
        why = self.long_queue(of_issue="a1", variant="Cover B")
        row = self.dm.items()[0]
        self.assertEqual((row["state"], row["error"], self.calls), ("failed", "Soulseek: " + why, []))

    def test_a_damaged_file_is_the_releases_fault(self):
        self.filer.hold = "Series A 002 (2020).cbz is damaged"
        self.dm.queue("j1", ["1:R1"])
        self.finish()
        self.dm.tick()
        self.assertEqual(self.calls, [("a2", "Series A 002 (2020).cbz is damaged", True)])

    def test_held_for_another_reason_waits_for_you(self):
        self.filer.hold = "the name doesn't match Series A #2"
        self.dm.queue("j1", ["1:R1"])
        self.finish()
        self.dm.tick()
        self.assertEqual(self.calls, [])

    def test_no_progress_for_stall_hours_is_abandoned_not_bad(self):
        self.dm.stall_for = lambda: 12 * 3600
        self.wall = 5000.0
        self.dm.wall = lambda: self.wall
        self.dm.queue("j1", ["1:R1"])
        self.air.bundle_list = [Bundle(id=1, name="x", target=os.path.join(self.sub(), "x"), state="downloading",
                                       progress=0.3, error=None)]
        self.dm.tick()
        self.wall += 11 * 3600
        self.dm.tick()
        self.assertEqual(self.calls, [])
        self.wall += 2 * 3600
        self.dm.tick()
        self.assertEqual(self.calls, [("a2", "no progress for 12 hours", False)])

    def test_progress_resets_the_stall_clock(self):
        self.dm.stall_for = lambda: 12 * 3600
        self.wall = 5000.0
        self.dm.wall = lambda: self.wall
        self.dm.queue("j1", ["1:R1"])
        for p in (0.1, 0.2):
            self.air.bundle_list = [Bundle(id=1, name="x", target=os.path.join(self.sub(), "x"), state="downloading",
                                           progress=p, error=None)]
            self.dm.tick()
            self.wall += 8 * 3600
        self.dm.tick()
        self.assertEqual(self.calls, [])

    def test_clear_slot(self):
        self.dm.queue("j1", ["1:R1"])
        self.finish(state="failed", error="Disk full")
        open(os.path.join(self.sub(), "part.cbz"), "wb").close()
        self.dm.tick()
        self.dm.clear_slot("a2")
        self.assertEqual(self.dm.items(), [])
        self.assertEqual(self.recycled, [self.sub()])
        self.assertEqual(self.forgot, [self.sub()])
        self.assertFalse(self.dm.in_pipeline("a2"))

    # --- cancelled by a person
    def test_cancel_stops_it_and_empties_its_slot(self):
        self.dm.queue("j1", ["1:R1"])
        self.finish(state="downloading")
        self.dm.tick()
        self.assertEqual(self.dm.cancel("a2"), 1)
        self.assertEqual((self.dm.items(), self.forgot, self.recycled), ([], [self.sub()], [self.sub()]))
        self.assertEqual(self.calls, [])  # not a failure: nothing is retried or marked bad
        self.assertTrue(self.dm.queue("j1", ["1:R1"])[0]["ok"])

    def test_cancel_keeps_the_row_when_the_source_cant_be_told(self):
        def away(folder):
            raise AirDCError("unreachable")
        self.air.forget = away
        self.dm.queue("j1", ["1:R1"])
        with self.assertRaises(CancelError):
            self.dm.cancel("a2")
        self.assertEqual(([i["state"] for i in self.dm.items()], self.recycled), (["queued"], []))

    def test_only_downloads_under_way_can_be_cancelled(self):
        self.dm.queue("j1", ["1:R1"])
        for change in (dict(state="finished"), dict(filed=True), dict(state="failed", held=True)):
            row = self.dm.items_by_issue["a2"]
            was = dict(row)
            row.update(change)
            with self.assertRaises(CancelError):
                self.dm.cancel("a2")
            row.clear()
            row.update(was)
        with self.assertRaises(CancelError):
            self.dm.cancel("nope")
        self.assertEqual((self.forgot, self.recycled), ([], []))

    def test_finishing_while_being_cancelled_keeps_the_comic(self):
        self.dm.queue("j1", ["1:R1"])
        self.air.forget = lambda folder: self.dm.items_by_issue["a2"].update(state="finished")
        with self.assertRaises(CancelError):
            self.dm.cancel("a2")
        self.assertEqual((len(self.dm.items()), self.recycled), (1, []))

    def test_a_pass_under_way_never_files_a_cancelled_one(self):
        self.dm.queue("j1", ["1:R1"])
        self.finish()
        real = self.dm._packs

        def packs_then_cancel(*a):
            real(*a)
            tracked = list(self.dm.items_by_issue.values())
            self.dm.items_by_issue = Vanishing(tracked)
        self.dm._packs = packs_then_cancel
        self.dm._orphans = lambda per_source: None
        self.dm.tick()
        self.assertEqual(self.filer.calls, [])


class Vanishing(dict):
    """Rows as the watcher listed them, each cancelled right after."""
    def __init__(self, rows):
        super().__init__()
        self.rows = rows

    def values(self):
        rows, self.rows = self.rows, []
        return rows


class TestSweep(unittest.TestCase):
    def test_only_what_is_over_goes(self):
        with tempfile.TemporaryDirectory() as staging:
            feed = Activity()
            dm = DownloadManager(FakeAir(), FakeRunner(), staging, feed=feed)
            rows = {"going": ("downloading", False, False), "waiting": ("queued", False, False), "filing": ("finished", False, False),
                    "filed": ("finished", True, False), "failed": ("failed", False, False), "held": ("failed", True, True),
                    "kept": ("failed", False, False)}
            for iid, (state, filed, held) in rows.items():
                dm.items_by_issue[iid] = dict(issue_id=iid, state=state, filed=filed, held=held, series="S", number="1")
                os.makedirs(os.path.join(staging, iid))
            with open(os.path.join(staging, "kept", "a.cbz"), "wb"):
                pass  # failed, but its file is still there
            self.assertEqual(dm.sweep(), 2)
            self.assertEqual([i["issue_id"] for i in dm.items()], ["going", "waiting", "filing", "held", "kept"])
            self.assertEqual(feed.since(0)[-1]["msg"], "Swept 2 finished rows from the queue")
            self.assertEqual(dm.sweep(), 0)
