"""Page counts: every comic's pages counted once, in the background, an opened series first."""
import os
import tempfile
import unittest

import pagecounts
import store
from catalogue import Catalogue
from reader import Reader
from tests.test_filing import cbz


class TestPageCounter(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self.tmp.name, "app.db")
        c = store.open_db(self.db)
        with c:
            for s in "XY":
                c.execute("insert into series (comic_id, name, year) values (?, ?, '2011')", (s, s))
                c.execute("insert into issues (comic_id, issue_id, annual, number, status, source) "
                          "values (?, ?, 0, '1', 'Downloaded', 'cv')", (s, s + "1"))
        c.close()
        self.paths = {s: self.add(s) for s in "XY"}
        self.asked, self.slept, self.bad = [], [], set()

        def count(path):
            self.asked.append(os.path.basename(path)[0])
            if path in self.bad:
                raise ValueError("not a comic")
            return 24
        self.new = lambda count=count: pagecounts.PageCounter(self.db, count, sleep=self.slept.append)
        self.pc = self.new()

    def tearDown(self):
        self.tmp.cleanup()

    def add(self, s, size=None):
        p = cbz(os.path.join(self.tmp.name, "%s 001.cbz" % s), pages=3)
        c = store.open_db(self.db)
        with c:
            c.execute("insert or replace into files (key, path, size, mtime, comic_id, issue_id, annual, kind) "
                      "values (?, ?, ?, 5, ?, ?, 0, 'digital')", (os.path.normcase(p), p, size or 10, s, s + "1"))
        c.close()
        return p

    def shown(self, s):
        return Catalogue(self.db).gallery(s, "2026-01-01", True)[0]["best"]["pages"]

    def test_counted_once_and_shown(self):
        self.assertIsNone(self.shown("X"))
        self.assertEqual(self.pc.run_once(), 2)
        self.assertEqual((self.asked, len(self.slept)), (["X", "Y"], 2))
        self.assertEqual(self.shown("X"), 24)
        self.assertEqual(self.new().run_once(), 0)  # kept over a restart

    def test_a_changed_file_is_counted_again(self):
        self.pc.run_once()
        self.add("X", size=11)
        self.assertIsNone(self.shown("X"))  # never the old file's count
        self.assertEqual(self.pc.run_once(), 1)
        self.assertEqual(self.shown("X"), 24)

    def test_an_opened_series_goes_first(self):
        self.pc.first("Y")
        self.pc.run_once()
        self.assertEqual(self.asked, ["Y", "X"])
        self.assertEqual(len(self.slept), 1)  # somebody is looking at it: no resting

    def test_a_series_opened_during_a_run(self):
        pc = self.new(lambda p: (self.asked.append(os.path.basename(p)[0]), pc.first("Z"))[0] or 9)
        self.add("Z")
        pc.run_once()
        self.assertEqual(self.asked, ["X", "Z", "Y"])

    def test_one_that_cant_be_read(self):
        self.bad.add(self.paths["X"])
        os.remove(self.paths["Y"])
        self.assertEqual(self.pc.run_once(), 0)
        self.assertEqual(self.pc.run_once(), 0)
        self.assertEqual(self.asked, ["X"])  # tried once, till a restart; the missing one never
        self.assertIsNone(self.shown("X"))

    def test_the_readers_count(self):
        rdr = Reader(os.path.join(self.tmp.name, "cache"))
        self.assertEqual(rdr.count(self.paths["X"]), len(rdr.pages(self.paths["X"])))


if __name__ == "__main__":
    unittest.main()
