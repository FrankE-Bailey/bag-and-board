import atexit
import functools
import os
import shutil
import sqlite3
import tempfile
import unittest

import collected
import gcd
import store
from catalogue import Catalogue


def dump(path):
    """A tiny copy with the Grand Comics Database's table shapes: Saga #1-4, its trades, and things that aren't one."""
    c = sqlite3.connect(path)
    with c:
        c.executescript("""
            create table gcd_publisher (id integer primary key, name text);
            create table gcd_series (id integer primary key, name text, year_began integer, issue_count integer, publisher_id integer,
                                     language_id integer, deleted integer);
            create table gcd_issue (id integer primary key, series_id integer, number text, title text, page_count real, key_date text,
                                    variant_of_id integer, variant_name text, deleted integer);
            create table gcd_story (id integer primary key, issue_id integer, type_id integer, page_count real, deleted integer);
            create table gcd_reprint (id integer primary key, origin_id integer, target_id integer, origin_issue_id integer, target_issue_id integer);
            insert into gcd_publisher values (1, 'Image');
            insert into gcd_series values (10, 'Saga', 2012, 60, 1, 25, 0), (20, 'Saga', 2012, 9, 1, 25, 0), (21, 'Saga auf Deutsch', 2013, 9, 1, 51, 0),
                (22, 'Saga, The Epic Collection', 2020, 2, 1, 25, 0), (23, 'The Walking Dead', 2003, 193, 1, 25, 0);
            insert into gcd_issue values (100, 10, '1', '', 44, '2012-03-00', null, '', 0), (101, 10, '1', '', 44, '2012-04-00', 100, 'Second Printing', 0),
                (102, 10, '2', '', 28, '2012-04-00', null, '', 0), (103, 10, '3', '', 28, '2012-05-00', null, '', 0), (104, 10, '4', '', 28, '2012-06-00', null, '', 0),
                (200, 20, '1', '', 160, '2012-10-00', null, '', 0), (201, 20, '1', '', 160, '2013-10-00', 200, 'Signed', 0),
                (210, 21, '1', '', 160, '2013-01-00', null, '', 0), (220, 22, '1', 'The M.O.D.O.K. Years', 500, '2020-05-00', null, '', 0),
                (230, 23, '63', '', 48, '2009-08-00', null, '', 0);
            insert into gcd_story values (1, 100, 19, 40, 0), (2, 100, 6, 1, 0), (3, 102, 19, 20, 0), (4, 102, 19, 8, 0), (5, 103, 19, 22, 0),
                (6, 104, 19, 22, 0), (7, 104, 19, 2, 0), (8, 104, 19, 30, 1);
            insert into gcd_reprint (origin_id, target_id, origin_issue_id, target_issue_id) values
                (1, null, 100, 200), (1, null, 100, 200), (1, null, 100, 201), (1, null, 100, 210), (1, null, 100, 230),
                (3, null, 102, 200), (3, null, 102, 220), (4, null, 102, 220), (5, null, 103, 220), (2, null, 100, 220), (6, null, 104, 220),
                (5, null, 103, 100);
        """)
    c.close()


@functools.lru_cache(None)
def ready():
    """An empty catalogue and the tiny copy, made once: a new database takes seconds, copying one doesn't."""
    d = tempfile.mkdtemp()
    atexit.register(shutil.rmtree, d, True)
    app, copy = os.path.join(d, "app.db"), os.path.join(d, "copy.db")
    Catalogue(app)
    c = store.open_db(app)
    c.execute("pragma wal_checkpoint(truncate)")
    c.close()
    dump(copy)
    return app, copy


class CollectedCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db, self.copy = os.path.join(self.tmp.name, "app.db"), os.path.join(self.tmp.name, "copy.db")
        for made, path in zip(ready(), (self.db, self.copy)):
            shutil.copyfile(made, path)
        self.cat = Catalogue(self.db)
        self.cat.settings_set(gcd.SETTING, self.copy)
        self.series("A", "Saga", "issues", 10, "1234")
        self.b = collected.Books(self.db, self.cat)

    def q(self, sql, args=()):
        c = store.open_db(self.db)
        try:
            with c:
                return c.execute(sql, args).fetchall()
        finally:
            c.close()

    def series(self, cid, name, fmt, gid, numbers, year="2012"):
        self.q("insert into series (comic_id, name, year, publisher, format) values (?, ?, ?, 'Image', ?)", (cid, name, year, fmt))
        for n in numbers:
            self.q("insert into issues (issue_id, comic_id, series_name, number, int_number, status, annual, deleted, source) "
                   "values (?, ?, ?, ?, 1, 'Wanted', 0, 0, 'mylar')", (cid + n, cid, name, n))
        self.q("insert into gcd_series (comic_id, gcd_id, dump, at) values (?, ?, 'x', 0)", (cid, gid))

    def file(self, cid, iid):
        self.q("insert into files (key, path, size, mtime, comic_id, issue_id, annual, kind, seen_at) values (?, ?, 1, 1, ?, ?, 0, 'digital', 0)",
               ("k" + iid, iid + ".cbz", cid, iid))

    def books(self, cid="A"):
        return {b["id"]: b for b in self.b.of(cid)["books"]}


class TestReading(CollectedCase):
    def test_whole_issues_only(self):
        self.assertEqual(self.b.run_once(), 1)
        got = {i: sorted(b["issues"]) for i, b in self.books().items()}
        # 1 is in the trade; 2 lacks its 8-page second story there, not in the Epic; 3 is whole there; 4 lacks only two of 24 pages
        self.assertEqual(got, {200: ["A1"], 220: ["A2", "A3", "A4"], 230: ["A1"]})

    def test_what_a_book_is_called(self):
        self.b.run_once()
        b = self.books()[220]
        self.assertEqual([b[k] for k in ("name", "number", "title", "pages", "year", "have")],
                         ["Saga, The Epic Collection", "1", "The M.O.D.O.K. Years", 500, 2020, None])

    def test_only_read_again_when_something_changed(self):
        self.assertEqual((self.b.run_once(), self.b.run_once()), (1, 0))
        self.q("insert into issues (issue_id, comic_id, series_name, number, int_number, status, annual, deleted, source) "
               "values ('A5', 'A', 'Saga', '5', 5, 'Wanted', 0, 0, 'mylar')")
        self.assertEqual(self.b.run_once(), 1)

    def test_no_copy_or_not_a_copy(self):
        self.cat.settings_set(gcd.SETTING, "")
        self.assertEqual(self.b.run_once(), 0)
        self.cat.settings_set(gcd.SETTING, os.path.join(self.tmp.name, "gone.db"))
        self.assertEqual(self.b.run_once(), 0)
        self.assertEqual(self.b.of("A")["books"], [])

    def test_a_removed_series_takes_its_rows_along(self):
        self.b.run_once()
        self.cat.remove_series("A")
        self.assertEqual(self.q("select count(*) from gcd_inside"), [(0,)])


class TestHeld(CollectedCase):
    def test_a_book_matched_to_the_database(self):
        self.series("T", "Saga", "trade", 20, "12")
        self.b.run_once()
        self.assertIsNone(self.books()[200]["have"])  # in the catalogue, but there's no file
        self.file("T", "T1")
        self.assertEqual(self.books()[200]["have"], {"comic_id": "T", "issue_id": "T1", "key": "kT1", "name": "Saga", "number": "1", "format": "trade"})

    def test_a_trade_the_database_calls_something_else(self):
        self.series("M", "The Saga Epic Collection: The MODOK Years", "trade", None, "1", "2021")
        self.file("M", "M1")
        self.b.run_once()
        self.assertEqual(self.books()[220]["have"]["comic_id"], "M")
        self.q("update series set year = '2015' where comic_id = 'M'")
        self.assertIsNone(self.books()[220]["have"])  # another book of that name

    def test_a_one_shot_isnt_the_book_of_a_series_with_its_own_name(self):
        self.series("O", "Saga Epic Collection: MODOK Years", "oneshot", None, "1", "2020")
        self.file("O", "O1")
        self.b.run_once()
        self.assertEqual(self.books()[220]["have"]["comic_id"], "O")
        self.q("update series set name = 'Saga: Epic Collection MODOK Years' where comic_id = 'A'")
        self.assertIsNone(self.books()[220]["have"])
        self.assertEqual(self.b.of("O")["collects"], [])
        for pages, is_it in ((30, False), (480, True)):  # unless it's as thick as the book: then it is the book
            self.q("insert or replace into page_counts (key, size, mtime, pages) values ('kO1', 1, 1, ?)", (pages,))
            self.assertEqual((self.books()[220]["have"] is not None, bool(self.b.of("O")["collects"])), (is_it, is_it))

    def test_inside_another_comic(self):
        self.series("W", "The Walking Dead", "issues", 23, ["63"])
        self.file("W", "W63")
        self.b.run_once()
        self.assertEqual(self.books()[230]["have"]["issue_id"], "W63")

    def test_what_a_trade_collects(self):
        self.series("M", "Saga Epic Collection: The MODOK Years", "trade", None, "1", "2020")
        self.b.run_once()
        self.file("A", "A2")
        self.assertEqual(self.b.of("M")["collects"], [{"comic_id": "A", "name": "Saga", "year": "2012", "numbers": ["2", "3", "4"], "have": 1}])
        self.assertEqual(self.b.of("A")["collects"], [])  # only for collected editions


if __name__ == "__main__":
    unittest.main()
