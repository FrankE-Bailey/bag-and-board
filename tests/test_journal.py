import errno
import os
import shutil
import tempfile
import unittest
from unittest import mock

import journal
from journal import Journal


class Bin:
    """A Recycle Bin stand-in: recycled files move into a temp folder."""
    def __init__(self, folder):
        self.folder, self.got = folder, []

    def __call__(self, path):
        self.got.append(path)
        shutil.move(path, os.path.join(self.folder, "%d-%s" % (len(self.got), os.path.basename(path))))


def write(path, data=b"comic"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)
    return path


class TestJournal(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = self.tmp.name
        os.makedirs(os.path.join(t, "bin"))
        self.bin = Bin(os.path.join(t, "bin"))
        self.j = Journal(os.path.join(t, "app.db"), recycle=self.bin, clock=lambda: 1000.0)
        self.src = write(os.path.join(t, "stage", "i1", "X 001.cbz"))
        self.dst = os.path.join(t, "lib", "Image", "X", "V2011", "X 001 (2011).cbz")

    def tearDown(self):
        self.tmp.cleanup()

    def test_move_records_and_undo_restores(self):
        b = self.j.batch("file", "Filed X #1")
        self.j.move(b, self.src, self.dst)
        self.assertTrue(os.path.isfile(self.dst) and not os.path.exists(self.src))
        [got] = self.j.batches()
        self.assertEqual((got["id"], got["kind"], got["title"], got["undone_at"]), (b, "file", "Filed X #1", None))
        self.assertEqual([e["op"] for e in got["entries"]], ["mkdir", "mkdir", "mkdir", "mkdir", "move"])
        self.assertEqual(self.j.undo(b), [])
        self.assertTrue(os.path.isfile(self.src))
        self.assertFalse(os.path.exists(os.path.join(self.tmp.name, "lib")))
        self.assertEqual(self.j.batches()[0]["undone_at"], 1000.0)

    def test_move_never_overwrites(self):
        write(self.dst, b"other")
        with self.assertRaises(FileExistsError):
            self.j.move(self.j.batch("file", "x"), self.src, self.dst)
        with open(self.dst, "rb") as f:
            self.assertEqual(f.read(), b"other")
        self.assertTrue(os.path.isfile(self.src))

    def test_cross_drive_move(self):
        def rename(a, b, real=journal.rename_new):
            if not a.endswith(journal.PARTIAL):  # the copy's own last step stays on one drive
                raise OSError(errno.EXDEV, "not same device")
            real(a, b)
        with mock.patch("journal.rename_new", rename):
            self.j.move(self.j.batch("file", "x"), self.src, self.dst)
        with open(self.dst, "rb") as f:
            self.assertEqual(f.read(), b"comic")
        self.assertFalse(os.path.exists(self.src))
        self.assertFalse(os.path.exists(self.dst + journal.PARTIAL))

    def test_cross_drive_failure_keeps_source(self):
        def rename(a, b, real=journal.rename_new):
            if not a.endswith(journal.PARTIAL):  # the copy's own last step stays on one drive
                raise OSError(errno.EXDEV, "not same device")
            real(a, b)

        def copy(fsrc, fdst, length=0):
            fdst.write(fsrc.read(2))
            raise OSError(errno.ENOSPC, "disk full")
        with mock.patch("journal.rename_new", rename), mock.patch("journal.shutil.copyfileobj", copy):
            with self.assertRaises(OSError):
                self.j.move(self.j.batch("file", "x"), self.src, self.dst)
        with open(self.src, "rb") as f:
            self.assertEqual(f.read(), b"comic")
        self.assertFalse(os.path.exists(self.dst))
        self.assertFalse(os.path.exists(self.dst + journal.PARTIAL))

    def test_cross_drive_source_left_is_still_journalled(self):
        def rename(a, b, real=journal.rename_new):
            if not a.endswith(journal.PARTIAL):  # the copy's own last step stays on one drive
                raise OSError(errno.EXDEV, "not same device")
            real(a, b)
        real_remove = os.remove

        def remove(p):
            if p == self.src:
                raise PermissionError(errno.EACCES, "in use")
            real_remove(p)
        b = self.j.batch("file", "x")
        with mock.patch("journal.rename_new", rename), mock.patch("journal.os.remove", remove):
            with self.assertRaises(journal.SourceKept):
                self.j.move(b, self.src, self.dst)
        self.assertTrue(os.path.isfile(self.dst))
        self.assertEqual(self.j.batches()[0]["entries"][-1], {"op": "move", "src": self.src, "dst": self.dst})

    def test_undo_skips_what_changed(self):
        b = self.j.batch("file", "x")
        self.j.move(b, self.src, self.dst)
        moved = self.dst + ".renamed"
        os.rename(self.dst, moved)
        problems = self.j.undo(b)
        self.assertEqual(len(problems), 1)
        self.assertIn(self.dst, problems[0])
        self.assertTrue(os.path.isfile(moved))
        # and a new file where the old one was: both are left alone
        b2 = self.j.batch("file", "y")
        src2 = write(os.path.join(self.tmp.name, "stage", "i2", "Y.cbz"))
        dst2 = os.path.join(self.tmp.name, "lib", "Y.cbz")
        self.j.move(b2, src2, dst2)
        write(src2, b"new")
        self.assertEqual(len(self.j.undo(b2)), 1)
        self.assertTrue(os.path.isfile(dst2))
        with open(src2, "rb") as f:
            self.assertEqual(f.read(), b"new")

    def test_recycle_entry_undo_names_the_path(self):
        b = self.j.batch("file", "x")
        self.j.recycle(b, self.src)
        self.assertEqual(self.bin.got, [self.src])
        self.assertEqual(self.j.undo(b), ["Restore %s from the Recycle Bin" % self.src])

    def test_undo_twice_raises(self):
        b = self.j.batch("file", "x")
        self.j.move(b, self.src, self.dst)
        self.j.undo(b)
        with self.assertRaises(ValueError):
            self.j.undo(b)



class TestImportEntries(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = self.tmp.name
        os.makedirs(os.path.join(t, "bin"))
        self.bin = Bin(os.path.join(t, "bin"))
        self.now = [1000.0]
        self.j = Journal(os.path.join(t, "app.db"), recycle=self.bin, clock=lambda: self.now[0])
        self.src = write(os.path.join(t, "elsewhere", "Saga", "Saga 001.cbz"), b"page" * 1000)
        self.dst = os.path.join(t, "lib", "Image", "Saga", "V2012", "Saga 001.cbz")
        self.removed = []
        self.j.unimport = lambda data: self.removed.append(data) or []

    def tearDown(self):
        self.tmp.cleanup()

    def test_many_series_go_in_one_call(self):  # an Import from Mylar batch: hundreds of series, one removal
        b = self.j.batch("import", "Imported 3 series from Mylar")
        self.j.imported_many(b, [("1", "q:\\a"), ("2", ""), ("3", "q:\\c")])
        many = []
        self.j.unimport_many = lambda datas: many.append(datas) or []
        self.assertEqual(self.j.undo(b), [])
        self.assertEqual([[d["comic_id"] for d in m] for m in many], [["3", "2", "1"]])
        self.assertEqual(self.removed, [])

    def test_copy_is_checked_and_keeps_the_original(self):
        b = self.j.batch("import", "Imported Saga")
        self.j.copy(b, self.src, self.dst)
        with open(self.dst, "rb") as f:
            self.assertEqual(f.read(), b"page" * 1000)
        self.assertTrue(os.path.isfile(self.src))
        self.assertFalse(os.path.exists(self.dst + journal.PARTIAL))
        self.assertEqual([e["op"] for e in self.j.entries(b)], ["mkdir"] * 4 + ["copy"])

    def test_copy_never_overwrites(self):
        write(self.dst, b"other")
        b = self.j.batch("import", "x")
        with self.assertRaises(FileExistsError):
            self.j.copy(b, self.src, self.dst)
        with open(self.dst, "rb") as f:
            self.assertEqual(f.read(), b"other")

    def test_copy_that_differs_is_thrown_away(self):
        b = self.j.batch("import", "x")
        with mock.patch.object(journal, "_same_bytes", return_value=False):
            with self.assertRaises(OSError):
                self.j.copy(b, self.src, self.dst)
        self.assertFalse(os.path.exists(self.dst))
        self.assertFalse(os.path.exists(self.dst + journal.PARTIAL))

    def test_undo_import_and_copies(self):
        b = self.j.batch("import", "Imported Saga")
        self.j.copy(b, self.src, self.dst)
        self.j.imported(b, "123", os.path.dirname(self.dst))
        self.assertEqual(self.j.undo(b), [])
        self.assertEqual(self.removed, [{"comic_id": "123", "folder": os.path.dirname(self.dst)}])
        self.assertEqual(self.bin.got, [self.dst])  # the copy goes; the original stays
        self.assertTrue(os.path.isfile(self.src))

    def test_undo_keeps_a_copy_whose_original_is_gone(self):
        b = self.j.batch("import", "x")
        self.j.copy(b, self.src, self.dst)
        self.j.recycle(b, self.src)
        problems = self.j.undo(b)
        self.assertTrue(os.path.isfile(self.dst))
        self.assertTrue(any("original" in p for p in problems), problems)

    def test_refused_undo_changes_nothing(self):
        b = self.j.batch("import", "x")
        self.j.imported(b, "123", "Q:\\lib\\Saga")
        self.j.check_undo = lambda batch_id, entries: "Saga has files filed into it since"
        with self.assertRaises(journal.UndoRefused) as e:
            self.j.undo(b)
        self.assertEqual(str(e.exception), "Saga has files filed into it since")
        self.assertEqual(self.removed, [])
        self.assertIsNone(self.j.batches()[0]["undone_at"])

    def test_filed_into(self):
        folder = os.path.dirname(self.dst)
        self.now[0] = 2000.0
        f = self.j.batch("file", "Filed Saga #2")
        self.j.move(f, write(os.path.join(self.tmp.name, "stage", "Saga 002.cbz")), os.path.join(folder, "Saga 002.cbz"))
        self.assertTrue(self.j.filed_into(folder, 1500.0))
        self.assertFalse(self.j.filed_into(folder, 2500.0))
        self.assertFalse(self.j.filed_into(os.path.join(self.tmp.name, "lib", "Other"), 1500.0))
        self.j.undo(f)
        self.assertFalse(self.j.filed_into(folder, 1500.0))

if __name__ == "__main__":
    unittest.main()


class TestEditEntries(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self.tmp.name, "app.db")

    def tearDown(self):
        self.tmp.cleanup()

    def test_edit_entries_undo_through_revert(self):
        calls = []
        j = Journal(self.db, revert=lambda chs: calls.append([c["new"] for c in chs]) or ["x changed", None])
        b = j.batch("edit", "Skipped 2 issues of X")
        j.edits(b, [{"kind": "issue", "new": "A", "old": "Wanted"}, {"kind": "issue", "new": "B", "old": "Wanted"}])
        self.assertEqual([e["change"]["new"] for e in j.batches()[0]["entries"]], ["A", "B"])
        self.assertEqual(j.undo(b), ["x changed"])
        self.assertEqual(calls, [["B", "A"]])  # one call, newest first
        self.assertEqual(j.kind_of(b), "edit")

    def test_a_failing_revert_leaves_the_batch_to_try_again(self):
        def revert(chs):
            raise RuntimeError("locked")
        j = Journal(self.db, revert=revert)
        b = j.batch("edit", "t")
        j.edits(b, [{"kind": "issue", "new": "A", "label": "X #1"}])
        self.assertEqual(j.undo(b), ["Couldn't undo the edits: locked. Nothing was changed; try again."])
        self.assertIsNone(j.batches()[0]["undone_at"])

    def test_no_revert_says_so(self):
        j = Journal(self.db)
        b = j.batch("edit", "t")
        j.edits(b, [{"kind": "issue", "new": "A"}])
        self.assertEqual(j.undo(b), ["Can't undo catalogue edits here"])


class TestKinds(unittest.TestCase):
    def test_import_kind_and_entries(self):
        with tempfile.TemporaryDirectory() as t:
            j = Journal(os.path.join(t, "app.db"))
            b = j.batch("import", "Imported X")
            self.assertEqual(j.entries(b), [])
            for gone in ("convert", "tag"):  # nothing alters a comic file, so these batches never exist
                with self.assertRaises(ValueError):
                    j.batch(gone, "x")
