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
        def rename(a, b):
            raise OSError(errno.EXDEV, "not same device")
        with mock.patch("journal.os.rename", rename):
            self.j.move(self.j.batch("file", "x"), self.src, self.dst)
        with open(self.dst, "rb") as f:
            self.assertEqual(f.read(), b"comic")
        self.assertFalse(os.path.exists(self.src))
        self.assertFalse(os.path.exists(self.dst + journal.PARTIAL))

    def test_cross_drive_failure_keeps_source(self):
        def rename(a, b):
            raise OSError(errno.EXDEV, "not same device")

        def copy(fsrc, fdst, length=0):
            fdst.write(fsrc.read(2))
            raise OSError(errno.ENOSPC, "disk full")
        with mock.patch("journal.os.rename", rename), mock.patch("journal.shutil.copyfileobj", copy):
            with self.assertRaises(OSError):
                self.j.move(self.j.batch("file", "x"), self.src, self.dst)
        with open(self.src, "rb") as f:
            self.assertEqual(f.read(), b"comic")
        self.assertFalse(os.path.exists(self.dst))
        self.assertFalse(os.path.exists(self.dst + journal.PARTIAL))

    def test_cross_drive_source_left_is_still_journalled(self):
        def rename(a, b):
            raise OSError(errno.EXDEV, "not same device")
        real_remove = os.remove

        def remove(p):
            if p == self.src:
                raise PermissionError(errno.EACCES, "in use")
            real_remove(p)
        b = self.j.batch("file", "x")
        with mock.patch("journal.os.rename", rename), mock.patch("journal.os.remove", remove):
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


class TestCreatedAndRetag(unittest.TestCase):
    """Spec 0b: convert and tag batches undo cleanly."""
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = self.tmp.name
        self.writes = []
        self.j = Journal(os.path.join(t, "app.db"), clock=lambda: 1000.0,
                         write_info=lambda path, data: self.writes.append((os.path.basename(path), data)))
        self.cbz = write(os.path.join(t, "lib", "X", "X 001.cbz"))
        self.park = os.path.join(t, "lib", ".bagboard-originals", "b1")

    def tearDown(self):
        self.tmp.cleanup()

    def test_new_kinds(self):
        for k in ("convert", "tag", "import"):
            self.j.batch(k, "x")

    def test_created_undo_parks_the_file(self):
        b = self.j.batch("convert", "Converted 1 file in X")
        self.j.created(b, self.cbz, self.park)
        self.assertEqual(self.j.undo(b), [])
        self.assertFalse(os.path.exists(self.cbz))
        self.assertTrue(os.path.isfile(os.path.join(self.park, "X 001.cbz")))

    def test_created_missing_file(self):
        b = self.j.batch("convert", "x")
        self.j.created(b, self.cbz, self.park)
        os.remove(self.cbz)
        self.assertEqual(self.j.undo(b), ["%s is no longer there; left as it is" % self.cbz])

    def test_retag_undo_writes_previous_back(self):
        b = self.j.batch("tag", "Tagged 2 files in X")
        self.j.retag(b, self.cbz, b"<ComicInfo>old</ComicInfo>")
        other = write(os.path.join(self.tmp.name, "lib", "X", "X 002.cbz"))
        self.j.retag(b, other, None)
        self.assertEqual(self.j.undo(b), [])
        self.assertEqual(sorted(self.writes), [("X 001.cbz", b"<ComicInfo>old</ComicInfo>"), ("X 002.cbz", None)])

    def test_retag_of_a_moved_file(self):
        b = self.j.batch("tag", "x")
        self.j.retag(b, self.cbz, None)
        os.remove(self.cbz)
        self.assertEqual(self.j.undo(b), ["%s was renamed, converted or removed since; its old ComicInfo.xml wasn't "
                                          "put back" % self.cbz])

    def test_batches_hold_no_blobs(self):
        import json
        b = self.j.batch("tag", "x")
        self.j.retag(b, self.cbz, os.urandom(50_000))
        self.assertLess(len(json.dumps(self.j.batches())), 2000)
        self.assertEqual([e["op"] for e in self.j.entries(b)], ["retag"])
        self.assertEqual(self.j.entries("nope"), [])
