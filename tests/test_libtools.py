import os
import shutil
import tempfile
import threading
import time
import unittest
import zipfile
from unittest import mock

import catalogue
import comicinfo
import comicvine
import library_index
import store
import libtools as tools
import libtools
from activity import Activity
from journal import Journal
from tests.test_comicinfo import CV
from tests.test_filing import FakeLib, cbz

RAR = b"Rar!\x1a\x07\x00"


class Lib(FakeLib):
    def __init__(self, root):
        super().__init__(root)
        self.woken = 0

    def wake(self):
        self.woken += 1


class FakeCV:
    per_hour, api_key = 180, "K"

    def __init__(self):
        self.calls, self.fail = [], None

    def issue(self, issue_id, priority="filing"):
        self.calls.append((issue_id, priority))
        if self.fail:
            raise self.fail
        return dict(CV, id=int(issue_id[1:]) if issue_id[1:].isdigit() else 1)


class Crash(BaseException):
    """The app dying midway: nothing in the tool may catch it."""


class ToolsCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = self.tmp.name
        self.root = os.path.join(t, "lib")
        self.folder = os.path.join(self.root, "Image", "X", "V2011")
        os.makedirs(os.path.join(t, "bin"))
        self.binned = []

        def recycle(path):
            self.binned.append(os.path.basename(path))
            shutil.move(path, os.path.join(t, "bin", "%d-%s" % (len(self.binned), os.path.basename(path))))
        db = os.path.join(t, "app.db")
        self.cat = catalogue.Catalogue(db)
        c = store.open_db(db)
        with c:
            c.execute("insert into series (comic_id, name, year, publisher, location) values ('X', 'X', '2011', "
                      "'Image', null)")
            for n in (1, 2):
                c.execute("insert into issues (issue_id, comic_id, series_name, number, int_number, status, "
                          "issue_date, release_date, annual, deleted, source) values (?, 'X', 'X', ?, ?, 'Wanted', "
                          "'2011-06-01', '2011-04-20', 0, 0, 'mylar')", ("i%d" % n, str(n), n))
        c.close()
        self.lib, self.feed, self.cv = Lib(self.root), Activity(), FakeCV()
        self.journal = Journal(db, recycle=recycle, write_info=comicinfo.restore)
        self.lock, self.position, self.free = threading.Lock(), 3, 10 ** 12
        self.converted = []

        def to_cbz(path, workdir, **kw):
            self.converted.append(os.path.basename(path))
            return cbz(os.path.splitext(path)[0] + ".cbz", pages=2)
        p = mock.patch.object(tools.convert, "to_cbz", to_cbz)
        p.start()
        self.addCleanup(p.stop)
        self.tools = tools.LibraryTools(self.cat, self.lib, self.journal, self.cv, self.lock, lambda: self.position,
                                        feed=self.feed, recycle=recycle, free_bytes=lambda p: self.free,
                                        clock=lambda: 1000.0, inline=True)

    def tearDown(self):
        self.tmp.cleanup()

    def cbr(self, n):
        p = os.path.join(self.folder, "X %03d (2011).cbr" % n)
        os.makedirs(self.folder, exist_ok=True)
        with open(p, "wb") as f:
            f.write(RAR + b"pages")
        self.lib.add(p, "i%d" % n, height=3056)
        return p

    def tagged_cbz(self, n, previous=b"<ComicInfo><Series>Old</Series></ComicInfo>"):
        p = cbz(os.path.join(self.folder, "X %03d (2011).cbz" % n), extra={"ComicInfo.xml": previous} if previous else None)
        self.lib.add(p, "i%d" % n, height=3056)
        return p

    def originals(self):
        o = os.path.join(self.root, tools.ORIGINALS)
        return sorted(os.path.relpath(os.path.join(b, f), o) for b, _, fs in os.walk(o) for f in fs)


class TestConvert(ToolsCase):
    def test_convert_batch_and_undo(self):
        a, b = self.cbr(1), self.cbr(2)
        self.assertTrue(self.tools.start("convert", "X"))
        self.assertEqual(sorted(os.listdir(self.folder)), ["X 001 (2011).cbz", "X 002 (2011).cbz"])
        batch = self.journal.batches()[0]
        self.assertEqual((batch["kind"], batch["title"]), ("convert", "Converted 2 files in X"))
        self.assertEqual(self.originals(), [os.path.join(batch["id"], "Image", "X", "V2011", n)
                                            for n in ("X 001 (2011).cbr", "X 002 (2011).cbr")])
        self.assertEqual([os.path.basename(n[1]) for n in self.lib.noted], ["X 001 (2011).cbz", "X 002 (2011).cbz"])
        self.assertEqual(self.journal.undo(batch["id"]), [])
        self.assertEqual(sorted(os.listdir(self.folder)), ["X 001 (2011).cbr", "X 002 (2011).cbr"])
        self.assertEqual(sorted(os.path.basename(p) for p in self.originals()), ["X 001 (2011).cbz", "X 002 (2011).cbz"])

    def test_existing_cbz_skipped(self):
        self.cbr(1)
        cbz(os.path.join(self.folder, "X 001 (2011).cbz"))
        self.tools.start("convert", "X")
        self.assertEqual(self.converted, [])
        self.assertEqual(self.journal.batches(), [])

    def test_low_space_stops(self):
        self.cbr(1)
        self.free = 5 * 10 ** 9
        self.tools.start("convert", "X")
        self.assertEqual(self.converted, [])
        self.assertIn("less than 20 GB free", self.tools.last["stopped"])

    def test_locked_file_skipped(self):
        self.cbr(1), self.cbr(2)
        real = self.journal.move

        def move(batch, src, dst):
            if src.endswith("X 001 (2011).cbr"):
                raise PermissionError(13, "The file is being used by another process")
            return real(batch, src, dst)
        self.journal.move = move
        self.tools.start("convert", "X")
        self.assertEqual(sorted(os.listdir(self.folder)), ["X 001 (2011).cbr", "X 002 (2011).cbz"])
        self.assertTrue(any("X 001 (2011).cbr" in p and "being used" in p for p in self.tools.last["problems"]))
        batch = self.journal.batches()[0]
        self.assertEqual(batch["title"], "Converted 1 file in X")
        self.journal.move = real
        self.assertEqual(self.journal.undo(batch["id"]), [])
        self.assertEqual(sorted(os.listdir(self.folder)), ["X 001 (2011).cbr", "X 002 (2011).cbr"])

    def test_crash_after_cbz_before_move_undoes_cleanly(self):
        self.cbr(1)

        def move(batch, src, dst):
            raise Crash()
        self.journal.move = move
        with self.assertRaises(Crash):
            self.tools.start("convert", "X")
        bid = self.journal.batches()[0]["id"]
        del self.journal.move
        self.assertEqual(self.journal.undo(bid), [])
        self.assertEqual(os.listdir(self.folder), ["X 001 (2011).cbr"])

    def test_long_original_path_flattened(self):
        deep = os.path.join(self.root, "Image", "Y" * 100, "V2011")
        p = os.path.join(deep, "Z" * 40 + ".cbr")
        os.makedirs(deep)
        open(p, "wb").write(RAR)
        self.lib.add(p, "i1", height=3056)
        with mock.patch.object(tools, "MAX_PATH", len(p) + 20):
            self.tools.start("convert", "X")
        bid = self.journal.batches()[0]["id"]
        self.assertEqual(self.originals(), [os.path.join(bid, "1-" + "Z" * 40 + ".cbr")])

    def test_waits_for_filer_lock(self):
        self.cbr(1)
        self.tools.inline = False
        self.lock.acquire()
        self.assertTrue(self.tools.start("convert", "X"))
        time.sleep(0.3)
        self.assertEqual(self.converted, [])
        self.lock.release()
        for _ in range(50):
            if self.tools.running is None and self.converted:
                break
            time.sleep(0.05)
        self.assertEqual(self.converted, ["X 001 (2011).cbr"])

    def test_one_run_at_a_time(self):
        self.cbr(1)
        self.tools.inline = False
        self.lock.acquire()
        self.assertTrue(self.tools.start("convert", "X"))
        self.assertFalse(self.tools.start("tag", "X"))
        self.lock.release()
        for _ in range(50):
            if self.tools.running is None:
                break
            time.sleep(0.05)

    def test_position_2_noop(self):
        self.position = 2
        self.cbr(1)
        with self.assertRaises(tools.NotAtPosition3):
            self.tools.start("convert", "X")
        self.cat.tag_later_add("X", "i1", 0, os.path.join(self.folder, "X 001 (2011).cbr"), 1.0)
        self.assertEqual(self.tools.tag_later_pass(), 0)
        self.assertEqual(self.tools.tidy_originals(10 ** 10), 0)

    def test_leftover_partials_removed(self):
        self.cbr(1)
        open(os.path.join(self.folder, "X 009.cbz.partial"), "wb").write(b"half")
        self.tools.start("convert", "X")
        self.assertNotIn("X 009.cbz.partial", os.listdir(self.folder))


class TestTag(ToolsCase):
    def test_tag_batch_and_undo(self):
        a = self.tagged_cbz(1)
        b = self.tagged_cbz(2, previous=None)
        self.tools.start("tag", "X")
        self.assertTrue(comicinfo.ours(comicinfo.read(a)) and comicinfo.ours(comicinfo.read(b)))
        self.assertEqual([c[1] for c in self.cv.calls], ["bulk", "bulk"])
        batch = self.journal.batches()[0]
        self.assertEqual((batch["kind"], batch["title"]), ("tag", "Tagged 2 files in X"))
        self.assertEqual(self.journal.undo(batch["id"]), [])
        self.assertEqual(comicinfo.read(a), b"<ComicInfo><Series>Old</Series></ComicInfo>")
        self.assertIsNone(comicinfo.read(b))

    def test_already_ours_skipped(self):
        self.tagged_cbz(1, previous=b"<ComicInfo><Notes>[CVDBi1]</Notes></ComicInfo>")
        self.tools.start("tag", "X")
        self.assertEqual((self.cv.calls, self.journal.batches()), ([], []))

    def test_tag_stops_on_budget(self):
        a = self.tagged_cbz(1)
        self.cv.fail = comicvine.ComicVineBusy("budget kept")
        self.tools.start("tag", "X")
        self.assertIn("ComicVine budget", self.tools.last["stopped"])
        self.assertEqual(comicinfo.read(a), b"<ComicInfo><Series>Old</Series></ComicInfo>")

    def test_tag_later_pass(self):
        a = self.tagged_cbz(1, previous=None)
        self.cat.tag_later_add("X", "i1", 0, a, 1.0)
        self.cat.tag_later_add("X", "i2", 0, os.path.join(self.folder, "gone.cbz"), 1.0)
        self.assertEqual(self.tools.tag_later_pass(), 1)
        self.assertTrue(comicinfo.ours(comicinfo.read(a)))
        self.assertEqual(self.cat.tag_later_take(5), [])

    def test_summary_estimate(self):
        self.cbr(1)
        self.tagged_cbz(2)
        s = self.tools.summary()
        self.assertEqual(s["convert"], [dict(comic_id="X", series="X", count=1)])
        self.assertEqual(s["tag"], [dict(comic_id="X", series="X", count=1)])
        self.assertAlmostEqual(s["estimate_hours"], 1 / 100)
        self.assertIsNone(s["running"])


class TestTidy(ToolsCase):
    def test_tidy_originals_age(self):
        o = os.path.join(self.root, tools.ORIGINALS)
        for name, age in (("old", 31), ("new", 5)):
            os.makedirs(os.path.join(o, name))
            open(os.path.join(o, name, "a.cbr"), "wb").close()
            t = 1000.0 + 40 * 86400 - age * 86400
            os.utime(os.path.join(o, name), (t, t))
        self.assertEqual(self.tools.tidy_originals(1000.0 + 40 * 86400), 1)
        self.assertEqual(os.listdir(o), ["new"])
        self.assertEqual(self.binned, ["old"])


class TestIndexSkipsOriginals(unittest.TestCase):
    def test_skip_dir(self):
        self.assertTrue(library_index.skip_dir(tools.ORIGINALS))
        self.assertTrue(library_index.skip_dir("$RECYCLE.BIN"))
        self.assertFalse(library_index.skip_dir("V2011"))


class TestReviewFixes(ToolsCase):
    def test_undo_mid_run_stops_the_run(self):  # I1
        self.cbr(1), self.cbr(2)
        real = self.lib.note

        def note(*a, **k):
            real(*a, **k)
            if len(self.lib.noted) == 1:
                self.journal.undo(self.journal.batches()[0]["id"])
        self.lib.note = note
        self.tools.start("convert", "X")
        self.assertEqual(sorted(os.listdir(self.folder)), ["X 001 (2011).cbr", "X 002 (2011).cbr"])
        self.assertIn("undone", self.tools.last["stopped"])

    def test_tagging_keeps_the_page_height(self):  # I2
        self.tagged_cbz(1)
        self.tools.start("tag", "X")
        self.assertEqual(self.lib.noted[-1][2], 3056)
        p = self.tagged_cbz(2, previous=None)
        self.cat.tag_later_add("X", "i2", 0, p, 1.0)
        self.tools.tag_later_pass()
        self.assertEqual(self.lib.noted[-1][2], 3056)

    def test_odd_archive_errors_skip_one_file(self):  # I3
        a, b = self.tagged_cbz(1), self.tagged_cbz(2)
        real = comicinfo.read

        def read(p):
            if p == a:
                raise NotImplementedError("compression type 9 (deflate64)")
            return real(p)
        with mock.patch.object(libtools.comicinfo, "read", read):
            s = self.tools.summary()
            self.assertEqual(s["tag"], [dict(comic_id="X", series="X", count=1)])
            self.tools._ours.clear()
            self.tools.start("tag", "X")
        self.assertTrue(comicinfo.ours(comicinfo.read(b)))

    def test_odd_error_in_tag_later_drops_only_that_row(self):  # I3
        a, b = self.tagged_cbz(1, previous=None), self.tagged_cbz(2, previous=None)
        self.cat.tag_later_add("X", "i1", 0, a, 1.0)
        self.cat.tag_later_add("X", "i2", 0, b, 2.0)
        real = comicinfo.write

        def write(p, x):
            if p == a:
                raise RuntimeError("File is encrypted")
            return real(p, x)
        with mock.patch.object(libtools.comicinfo, "write", write):
            self.assertEqual(self.tools.tag_later_pass(), 1)

    def test_comicvine_failure_keeps_the_row(self):  # I4
        a = self.tagged_cbz(1, previous=None)
        self.cat.tag_later_add("X", "i1", 0, a, 1.0)
        self.cv.fail = comicvine.ComicVineError("ComicVine timed out")
        self.assertEqual(self.tools.tag_later_pass(), 0)
        self.assertEqual([r["issue_id"] for r in self.cat.tag_later_take(5)], ["i1"])

    def test_basic_tags_are_offered_for_full_tagging(self):  # I4
        import datetime
        info = self.cat.filing_info("X", "i1", 0)
        basic = comicinfo.build(info, None, None, 3, "issues", datetime.date(2026, 12, 24), "i1")
        self.assertFalse(comicinfo.ours(basic))
        self.tagged_cbz(1, previous=basic)
        self.assertEqual(self.tools.summary()["tag"], [dict(comic_id="X", series="X", count=1)])

    def test_summary_never_opens_zips_on_the_caller(self):  # I6
        self.tagged_cbz(1)
        self.tools.inline = False
        caller, seen = threading.current_thread(), []
        real = comicinfo.read

        def read(p):
            seen.append(threading.current_thread() is caller)
            return real(p)
        with mock.patch.object(libtools.comicinfo, "read", read):
            first = self.tools.summary()
            for _ in range(50):
                s = self.tools.summary()
                if not s["surveying"]:
                    break
                time.sleep(0.05)
        self.assertTrue(first["surveying"])
        self.assertNotIn(True, seen)
        self.assertEqual(s["tag"], [dict(comic_id="X", series="X", count=1)])
