import os
import threading
import time
from unittest import mock

import drop
import store
from filing import Outcome
from library_index import SeriesIndex
from tests.test_filing import FilerCase, cbz


class DropCase(FilerCase):
    """The filing fixture (series X (2011) with #1 = i1, Wanted) plus a second series also called X, from 2020,
    and a drop folder."""

    def setUp(self):
        super().setUp()
        c = store.open_db(self.cat.path)
        with c:
            c.execute("insert into series (comic_id, name, year, publisher, location) values ('Y', 'X', '2020', 'Image', null)")
            c.execute("insert into issues (issue_id, comic_id, series_name, number, int_number, status, issue_date, "
                      "release_date, annual, deleted, source) values ('y1', 'Y', 'X', '1', 1, 'Wanted', '2020-02-01', "
                      "'2020-01-20', 0, 0, 'app'), ('i2', 'X', 'X', '2', 2, 'Wanted', '2011-07-01', null, 0, 0, 'app')")
        c.close()
        self.dropdir = os.path.join(self.tmp.name, "drop")
        os.makedirs(self.dropdir)
        self.now = [time.time()]
        self.box = drop.DropFolder(self.cat, self.filer, lambda: self.dropdir, feed=self.feed,
                                   clock=lambda: self.now[0], settle=60)

    def put(self, name, height=3056, age=600):
        p = cbz(os.path.join(self.dropdir, name), height)
        os.utime(p, (self.now[0] - age, self.now[0] - age))
        return p

    def later(self, s=120):
        self.now[0] += s


class TestPlace(DropCase):
    def place(self, name):
        rows = self.cat.index_inputs()
        info = self.cat.comics_info()
        series = {cid: {"name": i["name"], "year": i["year"], "publisher": i["publisher"], "location": None}
                  for cid, i in info.items()}
        return drop.place(name, SeriesIndex.build(*rows), series, self.box._issue_year)

    def test_series_by_name_and_year(self):
        self.assertEqual(self.place("X 001 (2011) (digital).cbz"), ("X", "i1", 0, None))
        self.assertEqual(self.place("X 001 (2020).cbz"), ("Y", "y1", 0, None))
        self.assertEqual(self.place("X 002.cbz"), ("X", "i2", 0, None))  # only one series has a #2

    def test_reasons(self):
        self.assertEqual(self.place("X 001.cbz")[3], "#1 is in 2 series called X: match it by hand")
        self.assertEqual(self.place("Nothing Like It 001 (2011).cbz")[3], "no series called Nothing Like It")
        self.assertEqual(self.place("X 009 (2011).cbz")[3], "no #9 in this series")


class TestFileLoose(DropCase):
    def test_files_from_anywhere(self):
        p = self.put("X 001 (2011) (digital).cbz")
        out = self.filer.file_loose(p, "X", "i1", False, source="drop folder")
        target = os.path.join(self.folder, "X 001 (2011) (digital).cbz")
        self.assertEqual((out.state, out.paths), ("filed", [target]))
        self.assertFalse(os.path.exists(p))
        [b] = self.journal.batches()
        self.assertEqual(b["entries"][-1]["op"], "move")  # undoable from Filing history

    def test_not_better_stays_put(self):
        have = cbz(os.path.join(self.folder, "X 001 (2011) (digital).cbz"), 3056)
        self.lib.have[("X", "i1", 0)] = [{"path": have, "kind": "digital", "height": 3056}]
        p = self.put("X 001 (2011).cbz", 1450)
        out = self.filer.file_loose(p, "X", "i1", False)
        self.assertEqual(out.state, "held")
        self.assertIn("not better than what you have", out.message)
        self.assertTrue(os.path.isfile(p))
        self.assertEqual(self.binned, [])  # a file of yours never goes to the Recycle Bin from here


class TestDropFolder(DropCase):
    def test_settled_files_are_filed(self):
        p = self.put("X 001 (2011) (digital).cbz")
        self.assertEqual(self.box.scan()["filed"], 0)  # seen once: it may still be copying
        self.later()
        self.assertEqual(self.box.scan()["filed"], 1)
        self.assertFalse(os.path.exists(p))
        self.assertTrue(os.path.isfile(os.path.join(self.folder, "X 001 (2011) (digital).cbz")))

    def test_a_growing_file_waits(self):
        p = self.put("X 001 (2011) (digital).cbz")
        self.box.scan()
        with open(p, "ab") as f:
            f.write(b"more")
        self.later()
        self.assertEqual(self.box.scan()["filed"], 0)
        self.later()
        self.assertEqual(self.box.scan()["filed"], 1)

    def test_unmatched_files_wait_with_a_reason(self):
        p = self.put("X 001.cbz")
        os.makedirs(os.path.join(self.dropdir, "sub"))
        with open(os.path.join(self.dropdir, "sub", "notes.txt"), "w") as f:
            f.write("not a comic")
        self.box.scan()
        self.later()
        self.box.scan()
        self.later()
        self.box.scan()
        self.assertTrue(os.path.isfile(p))
        self.assertEqual([(w["name"], w["reason"]) for w in self.box.waiting()],
                         [("X 001.cbz", "#1 is in 2 series called X: match it by hand")])
        said = [m for m in self.said() if "drop folder" in m]
        self.assertEqual(len(said), 1)  # said once, not every scan

    def test_match_by_hand(self):
        p = self.put("X 001.cbz")
        self.box.scan()
        self.later()
        self.box.scan()
        out = self.box.assign(p, "Y", "y1", False)
        self.assertEqual(out["state"], "filed")
        self.assertEqual(self.box.waiting(), [])
        with self.assertRaises(drop.DropError) as e:
            self.box.assign(os.path.join(self.tmp.name, "lib", "elsewhere.cbz"), "Y", "y1", False)
        self.assertEqual(e.exception.status, 400)

    def test_a_hand_match_trusts_you_over_the_name(self):
        p = self.put("Something Else 001 (2011).cbz")
        out = self.box.assign(p, "X", "i1", False)
        self.assertEqual((out["state"], out["paths"]), ("filed", [os.path.join(self.folder, "X 001 (2011).cbz")]))
        self.assertFalse(os.path.exists(p))

    def test_gone_files_and_no_folder(self):
        p = self.put("X 001.cbz")
        self.box.scan()
        self.later()
        self.box.scan()
        os.remove(p)
        self.box.scan()
        self.assertEqual(self.box.waiting(), [])
        self.box.folder_fn = lambda: None
        self.assertEqual(self.box.scan(), {"filed": 0, "waiting": 0})


class TestCheckFolder(DropCase):
    def test_folder_rules(self):
        self.assertEqual(drop.check_folder("", [self.root], self.staging), "")
        self.assertEqual(drop.check_folder(" " + self.dropdir + " ", [self.root], self.staging), self.dropdir)
        for bad in ("relative\\path", os.path.join(self.root, "Inbox"), self.root, self.tmp.name,
                    os.path.join(self.tmp.name, "missing")):
            with self.assertRaises(ValueError, msg=bad):
                drop.check_folder(bad, [self.root], self.staging)


class TestMemory(DropCase):
    """What was learned about a file is kept, and it is only tried again when something about it changed."""

    def setUp(self):
        super().setUp()
        self.placed, self.tried = [], []
        real_place, real_file = drop.place, self.filer.file_loose

        def place(name, *a):
            self.placed.append(name)
            return real_place(name, *a)

        def file_loose(path, *a, **kw):
            self.tried.append(os.path.basename(path))
            return real_file(path, *a, **kw)
        p = mock.patch.object(drop, "place", place)
        p.start()
        self.addCleanup(p.stop)
        self.filer.file_loose = file_loose

    def settle(self):
        self.box.scan()
        self.later()
        return self.box.scan()

    def again(self):
        self.placed.clear()
        self.tried.clear()
        self.later()
        return self.box.scan()

    def restart(self):
        self.box = drop.DropFolder(self.cat, self.filer, lambda: self.dropdir, feed=self.feed,
                                   clock=lambda: self.now[0], settle=60)

    def sql(self, q, *a):
        c = store.open_db(self.cat.path)
        with c:
            c.execute(q, a)
        c.close()

    def kinds(self):
        return {w["name"]: w["kind"] for w in self.box.waiting()}

    def duplicate(self):
        have = cbz(os.path.join(self.folder, "X 001 (2011) (digital).cbz"), 3056)
        self.lib.have[("X", "i1", 0)] = [{"path": have, "kind": "digital", "height": 3056}]
        return have, self.put("X 001 (2011).cbz", 1450)

    def test_unmatched_is_looked_up_once(self):
        self.put("Nothing 001 (2011).cbz")
        self.settle()
        self.assertEqual(self.kinds(), {"Nothing 001 (2011).cbz": "unmatched"})
        self.again()
        self.assertEqual(self.placed, [])

    def test_remembered_over_a_restart(self):
        self.put("Nothing 001 (2011).cbz")
        self.duplicate()
        self.settle()
        before = self.box.waiting()
        said = len(self.said())
        self.restart()
        self.assertEqual(self.box.waiting(), before)  # shown at once, before any look
        self.again()
        self.again()
        self.assertEqual((self.placed, self.tried, len(self.said())), ([], [], said))

    def test_a_new_series_gets_unmatched_files_tried_again(self):
        self.put("Nothing 001 (2011).cbz")
        self.settle()
        self.sql("insert into series (comic_id, name, year, publisher) values ('N', 'Nothing', '2011', 'Image')")
        self.again()
        self.assertEqual(self.box.waiting()[0]["reason"], "no #1 in this series")
        self.sql("insert into issues (issue_id, comic_id, series_name, number, int_number, status, issue_date, annual, "
                 "deleted, source) values ('n1', 'N', 'Nothing', '1', 1, 'Wanted', '2011-06-01', 0, 0, 'app')")
        self.assertEqual(self.again()["filed"], 1)
        self.assertEqual(self.box.waiting(), [])

    def test_a_changed_file_is_tried_again(self):
        p = self.put("Nothing 001 (2011).cbz")
        self.settle()
        cbz(p, 1450, pages=9)
        self.box.scan()
        self.again()
        self.assertEqual(self.placed, ["Nothing 001 (2011).cbz"])

    def test_a_duplicate_is_tried_again_when_your_copy_goes(self):
        have, _p = self.duplicate()
        self.settle()
        self.assertEqual(self.kinds(), {"X 001 (2011).cbz": "duplicate"})
        self.sql("insert into series (comic_id, name, year) values ('N', 'Nothing', '2011')")
        self.again()
        self.assertEqual((self.placed, self.tried), ([], []))  # a new series says nothing about a duplicate
        os.remove(have)
        self.assertEqual(self.again()["filed"], 1)

    def test_a_damaged_file_is_left_until_replaced(self):
        p = os.path.join(self.dropdir, "X 001 (2011).cbz")
        with open(p, "wb") as f:
            f.write(b"PK\x03\x04 cut short")
        os.utime(p, (1e9, 1e9))
        self.settle()
        self.assertEqual(self.kinds(), {"X 001 (2011).cbz": "damaged"})
        self.sql("insert into series (comic_id, name, year) values ('N', 'Nothing', '2011')")
        self.later(30 * 86400)
        self.again()
        self.assertEqual(self.tried, [])
        cbz(p)
        self.box.scan()
        self.assertEqual(self.again()["filed"], 1)

    def test_a_name_that_disagrees_is_not_checked_again_for_the_same_issue(self):
        p = cbz(os.path.join(self.dropdir, "X 001 (2011).cbz"),
                extra={"ComicInfo.xml": "<ComicInfo><Series>Other</Series><Number>7</Number></ComicInfo>"})
        os.utime(p, (1e9, 1e9))
        self.settle()
        self.assertEqual(self.kinds(), {"X 001 (2011).cbz": "mismatch"})
        self.sql("insert into series (comic_id, name, year) values ('N', 'Nothing', '2011')")
        self.again()
        self.assertEqual((len(self.placed), self.tried), (1, []))  # its name is looked up, the archive isn't read
        self.again()
        self.assertEqual(self.placed, [])

    def test_a_passing_problem_is_tried_again_later(self):
        p = self.put("X 001 (2011).cbz")
        real, self.filer.file_loose = self.filer.file_loose, lambda *a, **kw: Outcome("held", "it's locked", [])
        self.settle()
        self.assertEqual(self.kinds(), {"X 001 (2011).cbz": "problem"})
        self.filer.file_loose = real
        self.assertEqual(self.again()["filed"], 0)
        self.later(drop.RETRY_PROBLEM)
        self.assertEqual(self.box.scan()["filed"], 1)
        self.assertFalse(os.path.exists(p))

    def test_try_again(self):
        a, _b = self.put("Nothing 001 (2011).cbz"), self.put("Nope 001 (2011).cbz")
        self.settle()
        self.assertEqual(self.box.retry([a]), {"trying": 1})
        self.assertEqual({w["name"]: w["trying"] for w in self.box.waiting()},
                         {"Nothing 001 (2011).cbz": True, "Nope 001 (2011).cbz": False})
        self.again()
        self.assertEqual(self.placed, ["Nothing 001 (2011).cbz"])
        self.assertFalse(any(w["trying"] for w in self.box.waiting()))
        self.assertEqual(self.box.retry(None), {"trying": 2})
        self.again()
        self.assertEqual(len(self.placed), 2)

    def test_the_list_doesnt_wait_for_a_scan(self):
        self.put("Nothing 001 (2011).cbz")
        self.settle()
        got = []
        with self.box.lock:  # a scan that is busy with a big file
            t = threading.Thread(target=lambda: got.append(self.box.waiting()))
            t.start()
            t.join(5)
        self.assertEqual(len(got), 1)

    def test_a_zip_named_cbr_is_filed_under_its_real_type(self):
        p = self.put("X 001 (2011) (digital).cbr")
        self.assertEqual(self.settle()["filed"], 1)
        self.assertFalse(os.path.exists(p))
        self.assertTrue(os.path.isfile(os.path.join(self.folder, "X 001 (2011) (digital).cbz")))


class TestSetAside(DropCase):
    def settle(self):
        self.box.scan()
        self.later()
        self.box.scan()

    def test_moves_out_of_sight_and_undoes(self):
        os.makedirs(os.path.join(self.dropdir, "sub"))
        a, b = self.put("Nothing 001.cbz"), self.put(os.path.join("sub", "Nothing 001.cbz"))
        self.settle()
        out = self.box.set_aside([a, b])
        away = os.path.join(self.dropdir, drop.ASIDE)
        self.assertEqual((out["moved"], out["problems"]), (2, []))
        self.assertEqual(sorted(os.listdir(away)), ["Nothing 001 (2).cbz", "Nothing 001.cbz"])
        self.assertEqual((self.box.waiting(), self.binned), ([], []))
        self.settle()
        self.assertEqual(self.box.waiting(), [])  # never looked at in there
        [batch] = self.journal.batches()
        self.assertEqual(batch["title"], "Set 2 files aside from the drop folder")
        self.assertEqual(self.journal.undo(batch["id"]), [])
        self.assertTrue(os.path.isfile(a) and os.path.isfile(b))
        self.assertFalse(os.path.exists(away))
        self.settle()
        self.assertEqual(len(self.box.waiting()), 2)

    def test_only_comics_in_the_drop_folder(self):
        lib = cbz(os.path.join(self.root, "X 001.cbz"))
        for paths in ([lib], [os.path.join(self.dropdir, "gone.cbz")], [], [3]):
            with self.assertRaises(drop.DropError):
                self.box.set_aside(paths)
        p = self.put("Nothing 001.cbz")
        self.box.set_aside([p])
        with self.assertRaises(drop.DropError):
            self.box.set_aside([os.path.join(self.dropdir, drop.ASIDE, "Nothing 001.cbz")])
        self.assertTrue(os.path.isfile(lib))
