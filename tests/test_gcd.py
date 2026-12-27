import os
import sqlite3
import tempfile
import unittest

import gcd
import store
from catalogue import Catalogue


def dump(path):
    """A tiny copy with the Grand Comics Database's own table shapes."""
    c = sqlite3.connect(path)
    with c:
        c.executescript("""
            create table gcd_publisher (id integer primary key, name text);
            create table gcd_series (id integer primary key, name text, year_began integer, issue_count integer, publisher_id integer,
                                     language_id integer, deleted integer);
            create table gcd_issue (id integer primary key, series_id integer, number text, variant_of_id integer, variant_name text,
                                    deleted integer);
            insert into gcd_publisher values (1, 'Image'), (2, 'Panini');
            insert into gcd_series values (10, 'Saga', 2012, 60, 1, 25, 0), (11, 'Saga', 2012, 9, 1, 25, 0),
                                          (12, 'Saga', 2012, 60, 2, 51, 0), (13, 'Saga', 1990, 60, 1, 25, 0);
            insert into gcd_issue values (100, 10, '1', null, '', 0), (101, 10, '1', 100, 'Second Printing', 0),
                (102, 10, '1', 100, 'Cover B  Fiona Staples', 0), (103, 10, '1', 100, 'Newsstand', 0), (104, 10, '1', 100, '', 0),
                (105, 10, '1', 100, 'Gone', 1), (106, 10, '2', null, '', 0), (107, 11, '1', 100, 'Of the collection', 0);
        """)
    c.close()


class TestLikeness(unittest.TestCase):
    def same(self, a, b):
        self.assertGreater(gcd.likeness(a, b), 0, (a, b))

    def other(self, a, b):
        self.assertEqual(gcd.likeness(a, b), 0, (a, b))

    def test_same_cover(self):
        self.same("Cover C Hidalgo Variant", "Cover C by Carlos Hidalgo")
        self.same("2nd Printing Variant", "Second Printing")
        self.same("Francavilla Variant", "Cover C (1-in-10) Francesco Francavilla")
        self.same("Cover B Variant", "Cover B")
        self.same("Dan Panosian Variant Cover", "Dan Panosian")

    def test_another_cover(self):
        self.other("Cover C Hidalgo Variant", "Cover B Hidalgo")
        self.other("2nd Printing Variant", "Third Printing")
        self.other("Dan Panosian Variant", "Dan Panosian Second Printing")
        self.other("Artgerm Variant", "Alex Ross")
        self.other("Extra Cover 2 Variant", "Alex Ross")
        self.other("Variant", "Cover B")

    def test_pairs(self):
        held = ["Variant", "Ross Variant", "Cover B Cloonan Variant"]
        self.assertEqual(gcd.pair(held, ["Cover B by Becky Cloonan", "Alex Ross", "Second Printing"]), {1: 1, 2: 0})
        self.assertEqual(gcd.pair(["Alex Ross Variant"], ["Alex Ross Sketch", "Alex Ross Virgin"]), {})  # can't tell which


class TestBest(unittest.TestCase):
    def test_choice(self):
        me = {"year": 2012, "publisher": "Image", "total": 60}
        self.assertEqual(gcd.best(me, [(1, 2012, 9, "Image"), (2, 2012, 58, "Image"), (3, 1990, 60, "Image")]), 2)
        self.assertEqual(gcd.best(me, [(1, 2013, 60, "Image")]), 1)
        self.assertIsNone(gcd.best(me, [(1, 2012, 4, "Dynamite")]))
        self.assertEqual(gcd.best(me, [(1, 2012, 60, "Some imprint")]), 1)
        self.assertIsNone(gcd.best(dict(me, year=None), [(1, 2012, 60, "Image")]))


class TestCoverNames(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cat = Catalogue(os.path.join(self.tmp.name, "app.db"))
        self.dump = os.path.join(self.tmp.name, "gcd copy #1.db")
        dump(self.dump)
        self.add("A", "Saga")
        self.n = gcd.CoverNames(self.cat.path, self.cat)

    def tearDown(self):
        self.tmp.cleanup()

    def add(self, cid, name):
        c = store.open_db(self.cat.path)
        with c:
            c.execute("insert into series (comic_id, name, year, publisher, total) values (?, ?, '2012', 'Image', 60)", (cid, name))
        c.close()

    def test_nothing_without_a_copy(self):
        self.assertEqual((self.n.run_once(), self.n.names("A", "1")), (0, []))

    def test_read_once_and_only_whats_new_after(self):
        self.cat.settings_set("gcd_dump", self.dump)
        self.assertEqual(self.n.run_once(), 1)
        self.assertEqual(self.n.names("A", "001"), ["Second Printing", "Cover B Fiona Staples"])
        self.assertEqual(self.n.run_once(), 0)
        self.add("B", "Nothing Like It")
        self.assertEqual(self.n.run_once(), 1)
        s = self.n.status()
        self.assertEqual((s["looked"], s["matched"], s["names"], s["there"], s["running"]), (2, 1, 2, True, False))

    def test_the_names_stay_when_the_copy_goes(self):
        self.cat.settings_set("gcd_dump", self.dump)
        self.n.run_once()
        os.remove(self.dump)
        self.assertEqual((self.n.run_once(), len(self.n.names("A", "1")), self.n.status()["there"]), (0, 2, False))
        self.cat.remove_series("A")
        self.assertEqual(self.n.names("A", "1"), [])

    def test_the_copy_is_never_changed(self):
        before = (os.stat(self.dump).st_mtime_ns, open(self.dump, "rb").read())
        self.cat.settings_set("gcd_dump", self.dump)
        self.n.run_once()
        self.assertEqual((os.stat(self.dump).st_mtime_ns, open(self.dump, "rb").read()), before)

    def test_have_and_missing(self):
        self.cat.settings_set("gcd_dump", self.dump)
        self.n.run_once()
        got = self.n.covers("A", "1", [("k1", "Staples Variant"), ("k2", "Extra Cover 2 Variant")])
        self.assertEqual((got["named"], got["missing"], got["unnamed"], got["known"]),
                         ({"k1": "Cover B Fiona Staples"}, ["Second Printing"], 1, 2))

    def test_other_files_are_refused(self):
        other = os.path.join(self.tmp.name, "x.db")
        open(other, "wb").write(b"not a database at all, just text" * 40)
        for p in (other, "relative.db", os.path.join(self.tmp.name, "gone.db"), None, self.cat.path):
            with self.assertRaises(gcd.GcdError):
                gcd.check(p)
        self.assertEqual(gcd.check(self.dump), self.dump)


if __name__ == "__main__":
    unittest.main()
