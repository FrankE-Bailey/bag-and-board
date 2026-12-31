import datetime
import os
import tempfile
import unittest

import catalogue
import reader
import reads
import store

DAY = 86400


def at(y, m, d, h=12):
    return datetime.datetime(y, m, d, h).timestamp()


class ReadsCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = os.path.join(self.tmp.name, "app.db")
        catalogue.Catalogue(self.db)
        c = store.open_db(self.db)
        with c:
            for cid, name in (("10", "Saga"), ("20", "Hellboy")):
                c.execute("insert into series (comic_id, name, year, publisher) values (?, ?, '2012', 'Image')", (cid, name))
            for iid, cid, n in (("101", "10", "1"), ("102", "10", "2"), ("201", "20", "5")):
                c.execute("insert into issues (issue_id, comic_id, series_name, number, int_number, status, annual, deleted, source) "
                          "values (?, ?, 'x', ?, 1, 'Downloaded', 0, 0, 'mylar')", (iid, cid, n))
            c.execute("insert into cv_entity (kind, entity_id, name) values ('person', 'p1', 'Fiona Staples')")
            c.execute("insert into cv_issue_credit (issue_id, kind, entity_id, role) values ('101', 'person', 'p1', 'artist')")
            c.execute("insert into cv_issue_credit (issue_id, kind, entity_id, role) values ('101', 'person', 'p1', 'cover')")
        c.close()
        self.now = at(2026, 3, 1)
        self.s = reader.ReadState(self.db, clock=lambda: self.now)
        self.h = reads.History(self.db, clock=lambda: self.now)

    def read(self, iid, when, cid="10", pages=20):
        for p in (0, 5, pages - 1):
            self.now = when + p * 60
            self.s.save(cid, iid, 0, p, pages)

    def rows(self, **kw):
        return self.h.year(**kw)["reads"]


class TestRecording(ReadsCase):
    def test_each_read_is_kept_with_its_dates(self):
        self.read("101", at(2026, 3, 1))
        self.read("101", at(2026, 5, 1))
        got = self.rows()
        self.assertEqual([(r["issue_id"], r["started"], r["finished"], r["time"]) for r in got],
                         [("101", at(2026, 5, 1), at(2026, 5, 1) + 19 * 60, 2), ("101", at(2026, 3, 1), at(2026, 3, 1) + 19 * 60, 1)])
        self.assertEqual((got[0]["series"], got[0]["number"], got[0]["pages"], got[0]["by"]), ("Saga", "1", 20, "reader"))

    def test_looking_back_straight_after_isnt_another_read(self):
        self.read("101", at(2026, 3, 1))
        self.read("101", at(2026, 3, 1, 14))
        self.assertEqual(len(self.rows()), 1)

    def test_one_left_part_way_isnt_a_read_yet(self):
        self.s.save("10", "101", 0, 3, 20)
        self.assertEqual(self.rows(), [])
        self.now += 30 * DAY
        self.s.save("10", "101", 0, 19, 20)
        self.assertEqual([(r["started"], r["finished"]) for r in self.rows()], [(at(2026, 3, 1), at(2026, 3, 1) + 30 * DAY)])

    def test_reset_and_unread_leave_the_history(self):
        self.read("101", at(2026, 3, 1))
        self.now += 40 * DAY
        self.s.mark("10", "101", 0, False)
        self.read("102", self.now)
        self.s.reset("10")
        self.assertEqual(len(self.rows()), 2)

    def test_starting_again_after_a_reset_is_a_new_read(self):
        self.s.save("10", "101", 0, 3, 20)
        self.s.reset("10")
        self.read("101", at(2026, 6, 1))
        self.assertEqual([r["started"] for r in self.rows()], [at(2026, 6, 1)])

    def test_marked_by_hand_and_a_slip_taken_back(self):
        self.s.mark("10", "101", 0, True)
        self.s.mark("10", "101", 0, True)  # twice is once
        self.assertEqual([r["by"] for r in self.rows()], ["hand"])
        self.s.mark("10", "101", 0, False)
        self.assertEqual(self.rows(), [])
        self.s.mark("10", "101", 0, True)
        self.now += 3 * DAY
        self.s.mark("10", "101", 0, False)  # not a slip any more
        self.assertEqual(len(self.rows()), 1)

    def test_marking_one_left_part_way_finishes_it(self):
        self.s.save("10", "101", 0, 3, 20)
        self.now += 60
        self.s.mark("10", "101", 0, True)
        self.assertEqual([(r["by"], r["started"]) for r in self.rows()], [("hand", at(2026, 3, 1))])

    def test_how_often_shows_on_the_series(self):
        self.read("101", at(2026, 3, 1))
        self.read("101", at(2026, 5, 1))
        self.s.save("10", "102", 0, 3, 20)
        got = self.s.series("10")
        self.assertEqual((got["101:0"]["times"], got["102:0"]["times"]), (2, 0))


class TestYear(ReadsCase):
    def test_a_year_in_numbers(self):
        self.read("101", at(2025, 12, 31, 20))
        self.read("101", at(2026, 1, 2))
        self.read("102", at(2026, 1, 3), pages=30)
        self.read("201", at(2026, 4, 1), cid="20")
        self.s.mark("10", "101", 1, True)  # an annual the catalogue doesn't know: by hand, so not in the numbers
        y = self.h.year(2026)
        self.assertEqual(y["years"], [{"year": 2026, "reads": 3, "hand": 1}, {"year": 2025, "reads": 1, "hand": 0}])
        self.assertEqual(y["totals"], {"reads": 3, "pages": 70, "series": 2, "again": 1, "hand": 1})
        self.assertEqual(y["months"], [2, 0, 0, 1] + [0] * 8)
        self.assertEqual([(s["name"], s["year"], s["reads"]) for s in y["top_series"]], [("Saga", "2012", 2), ("Hellboy", "2012", 1)])
        self.assertEqual([(p["name"], p["reads"]) for p in y["top_people"]], [("Fiona Staples", 1)])  # once an issue, however many jobs
        self.assertEqual(self.h.year()["year"], 2026)  # the latest with any
        self.assertEqual(self.h.year(1999)["reads"], [])

    def test_nothing_read(self):
        y = self.h.year()
        self.assertEqual((y["years"], y["reads"], y["totals"]["reads"]), ([], [], 0))

    def test_a_series_removed_since_keeps_its_name(self):
        self.read("101", at(2026, 3, 1))
        c = store.open_db(self.db)
        with c:
            c.execute("delete from issues where comic_id = '10'")
            c.execute("delete from series where comic_id = '10'")
        c.close()
        [r] = self.rows()
        self.assertEqual((r["series"], r["number"], r["here"]), ("Saga", "1", False))

    def test_removing_one(self):
        self.read("101", at(2026, 3, 1))
        [r] = self.rows()
        self.assertTrue(self.h.remove(r["id"]))
        self.assertFalse(self.h.remove(r["id"]))
        self.assertEqual(self.rows(), [])
        self.assertTrue(self.s.get("10", "101", 0)["finished"])  # still read


class TestMigration(unittest.TestCase):
    def test_what_was_read_before_is_kept(self):
        with tempfile.TemporaryDirectory() as d:
            db = os.path.join(d, "app.db")
            c = store.sqlite3.connect(db)
            for i, m in enumerate(store.MIGRATIONS[:40]):
                c.executescript("begin;" + m + "pragma user_version = %d; commit;" % (i + 1))
            c.execute("insert into series (comic_id, name) values ('10', 'Saga')")
            c.execute("insert into issues (issue_id, comic_id, series_name, number, int_number, status, annual, deleted, source) "
                      "values ('101', '10', 'Saga', '1', 1, 'Downloaded', 0, 0, 'mylar')")
            for iid, page, pages, done in (("101", 19, 20, 1), ("102", 0, 1, 1), ("103", 4, 20, 0)):
                c.execute("insert into reading values ('10', ?, 0, ?, ?, ?, ?)", (iid, page, pages, done, at(2026, 2, 1)))
            c.commit()
            c.close()
            got = reads.History(db).year()["reads"]
            self.assertEqual(sorted((r["issue_id"], r["by"], r["series"], r["number"], r["started"]) for r in got),
                             [("101", "reader", "Saga", "1", None), ("102", "hand", "Saga", None, None)])
            s = reader.ReadState(db, clock=lambda: at(2026, 3, 1))
            s.save("10", "103", 0, 19, 20)  # the one left part-way carries on
            self.assertEqual(len(reads.History(db).year()["reads"]), 3)


if __name__ == "__main__":
    unittest.main()
