import os
import time

import drop
import store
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
