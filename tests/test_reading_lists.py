import os
import tempfile
import unittest

import catalogue
import cvdb
import store
from reading_lists import ListError, ReadingLists


class ListsCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "app.db")
        self.cat = catalogue.Catalogue(self.path)
        self.cvdb = cvdb.CvStore(self.path)
        self.now = [1000.0]
        self.rl = ReadingLists(self.path, self.cvdb, clock=lambda: self.now[0])
        c = store.open_db(self.path)
        with c:
            c.executemany("insert into series (comic_id, name, year) values (?, ?, ?)",
                          [("10", "Saga", "2012"), ("20", "Paper Girls", "2015")])
            c.executemany(
                "insert into issues (issue_id, comic_id, series_name, number, int_number, status, location, "
                "issue_date, annual, deleted, source) values (?, ?, ?, ?, ?, ?, ?, ?, 0, 0, 'app')",
                [("101", "10", "Saga", "1", 1, "Downloaded", "Saga 001.cbz", "2012-03-01"),
                 ("102", "10", "Saga", "2", 2, "Wanted", None, "2012-04-01"),
                 ("103", "10", "Saga", "3", 3, "Skipped", None, "2012-05-01"),
                 ("201", "20", "Paper Girls", "1", 1, "Downloaded", "PG 001.cbz", "2015-10-01")])
        c.close()

    def tearDown(self):
        self.tmp.cleanup()

    def items(self, list_id):
        return [(i["issue_id"], i["group"]) for i in self.rl.view(list_id)["items"]]


class TestHandLists(ListsCase):
    def test_create_add_and_view_in_order(self):
        lid = self.rl.create("  Summer reading ")
        self.assertEqual(self.rl.add(lid, ["201", "101", "102", "101"]), 3)  # the repeat is ignored
        v = self.rl.view(lid)
        self.assertEqual((v["list"]["name"], v["list"]["arc_id"]), ("Summer reading", None))
        self.assertEqual(self.items(lid), [("201", "have"), ("101", "have"), ("102", "wanted")])
        self.assertEqual(v["items"][0]["series"], "Paper Girls")
        self.assertEqual(self.rl.add(lid, ["101", "103"]), 1)  # added at the end, the one there stays put
        self.assertEqual([i for i, _ in self.items(lid)], ["201", "101", "102", "103"])

    def test_move_and_remove(self):
        lid = self.rl.create("L")
        self.rl.add(lid, ["101", "102", "103", "201"])
        self.rl.move(lid, "201", 0)
        self.assertEqual([i for i, _ in self.items(lid)], ["201", "101", "102", "103"])
        self.rl.move(lid, "201", 99)  # past the end: last
        self.assertEqual([i for i, _ in self.items(lid)], ["101", "102", "103", "201"])
        self.rl.move(lid, "101", 2)
        self.assertEqual([i for i, _ in self.items(lid)], ["102", "103", "101", "201"])
        self.rl.remove(lid, "103")
        self.assertEqual([i for i, _ in self.items(lid)], ["102", "101", "201"])
        self.rl.add(lid, ["103"])
        self.assertEqual([i for i, _ in self.items(lid)], ["102", "101", "201", "103"])

    def test_lists_summary_rename_delete(self):
        a = self.rl.create("B list")
        b = self.rl.create("A list")
        self.rl.add(a, ["101", "102"])
        got = self.rl.lists()
        self.assertEqual([(l["name"], l["count"], l["have"]) for l in got], [("A list", 0, 0), ("B list", 2, 1)])
        self.rl.rename(b, "C list")
        self.assertEqual([l["name"] for l in self.rl.lists()], ["B list", "C list"])
        self.rl.delete(a)
        self.assertEqual([l["name"] for l in self.rl.lists()], ["C list"])
        with self.assertRaises(ListError) as e:
            self.rl.view(a)
        self.assertEqual(e.exception.status, 404)

    def test_bad_input(self):
        for name in ("", "   ", "x" * 101, None, 5):
            with self.assertRaises(ListError, msg=repr(name)):
                self.rl.create(name)
        lid = self.rl.create("L")
        with self.assertRaises(ListError):
            self.rl.add(lid, ["abc"])  # not a ComicVine id
        with self.assertRaises(ListError):
            self.rl.add(lid, ["999"])  # not in the catalogue
        with self.assertRaises(ListError):
            self.rl.move(lid, "101", 0)  # not on the list

    def test_lists_holding_an_issue(self):
        a, b = self.rl.create("A"), self.rl.create("B")
        self.rl.add(a, ["101"])
        self.assertEqual([l["list_id"] for l in self.rl.holding("101")], [a])
        self.assertEqual(self.rl.holding("102"), [])
        self.assertIsNotNone(b)


class TestArcLists(ListsCase):
    def arc(self):
        self.cvdb.save_arc({"arc_id": "55", "name": "Saga Arc", "issue_count": 4,
                            "issue_ids": ["103", "901", "101", "201"]}, 500.0)
        self.cvdb.save_stubs([{"issue_id": "901", "volume_id": "30", "volume_name": "Elsewhere", "number": "4",
                               "int_number": 4, "cover_date": "2013-01-01"}], 500.0)

    def test_keep_arc_follows_comicvine_order(self):
        self.arc()
        lid = self.rl.keep_arc("55")
        self.assertEqual(self.rl.keep_arc("55"), lid)  # once
        v = self.rl.view(lid)
        self.assertEqual((v["list"]["name"], v["list"]["arc_id"]), ("Saga Arc", "55"))
        self.assertEqual(self.items(lid), [("103", "skipped"), ("901", "missing"), ("101", "have"), ("201", "have")])
        self.assertEqual(v["items"][1]["volume_id"], "30")
        self.assertEqual([(l["name"], l["count"], l["have"]) for l in self.rl.lists()], [("Saga Arc", 4, 2)])

    def test_arc_lists_are_not_hand_edited(self):
        self.arc()
        lid = self.rl.keep_arc("55")
        for f in (lambda: self.rl.add(lid, ["102"]), lambda: self.rl.move(lid, "101", 0),
                  lambda: self.rl.remove(lid, "101")):
            with self.assertRaises(ListError):
                f()

    def test_unknown_arc(self):
        with self.assertRaises(ListError) as e:
            self.rl.keep_arc("77")
        self.assertEqual(e.exception.status, 404)

    def test_stale_arcs(self):
        self.arc()
        self.rl.keep_arc("55")
        self.now[0] = 500.0 + 29 * 86400
        self.assertEqual(self.rl.stale_arcs(), [])
        self.now[0] = 500.0 + 31 * 86400
        self.assertEqual(self.rl.stale_arcs(), ["55"])


class TestFranchiseLists(ListsCase):
    """A list that follows a franchise: every issue of its series by cover date, worked out each time."""

    def setUp(self):
        super().setUp()
        self.sql("insert into franchises (id, name, given_name, kind, source) values ('bkv', 'BKV', 'Vaughan', 'franchise', 'own')")
        self.sql("insert into franchise_series (franchise_id, comic_id, how) values ('bkv', '10', 'auto')")
        self.sql("insert into franchise_series (franchise_id, comic_id, how) values ('bkv', '20', 'added')")

    def sql(self, q, *args):
        c = store.open_db(self.path)
        try:
            with c:
                return c.execute(q, args).fetchall()
        finally:
            c.close()

    def issue(self, iid, cid, number, date, release=None, **more):
        row = dict(dict(issue_id=iid, comic_id=cid, series_name="S" + cid, number=str(number), int_number=number, status="Skipped",
                   issue_date=date, release_date=release, annual=0, deleted=0, source="app"), **more)
        self.sql("insert into issues (%s) values (%s)" % (", ".join(row), ", ".join("?" * len(row))), *row.values())

    def ids(self, lid):
        return [i for i, _ in self.items(lid)]

    def test_every_issue_by_cover_date(self):
        lid = self.rl.keep_franchise("bkv")
        self.assertEqual(self.rl.keep_franchise("bkv"), lid)  # once
        v = self.rl.view(lid)["list"]
        self.assertEqual((v["name"], v["franchise_id"], v["franchise"], v["arc_id"]), ("Vaughan", "bkv", "on", None))
        self.assertEqual(self.items(lid), [("101", "have"), ("102", "wanted"), ("103", "skipped"), ("201", "have")])
        self.assertEqual([(l["name"], l["count"], l["have"]) for l in self.rl.lists()], [("Vaughan", 4, 2)])

    def test_new_issues_and_series_join(self):
        lid = self.rl.keep_franchise("bkv")
        self.issue("104", "10", 4, "2015-11-01")
        self.sql("insert into series (comic_id, name) values ('30', 'Y')")
        self.issue("301", "30", 1, "2002-09-01")
        self.assertEqual(self.ids(lid), ["101", "102", "103", "201", "104"])
        self.sql("insert into franchise_series (franchise_id, comic_id, how) values ('bkv', '30', 'auto')")
        self.assertEqual(self.ids(lid)[0], "301")
        self.sql("update franchise_series set how = 'removed' where comic_id = '10'")
        self.assertEqual(self.ids(lid), ["301", "201"])

    def test_missing_dates_go_last_and_ties_by_series_then_number(self):
        lid = self.rl.keep_franchise("bkv")
        self.issue("110", "10", 10, "0000-00-00", "0000-00-00")
        self.issue("111", "10", 11, None)
        self.issue("112", "10", 12, "0000-00-00", "2012-03-15")  # no cover date: the day it came out
        self.issue("202", "20", 2, "2012-03-01")
        self.issue("100", "10", 0, "2012-03-01")
        self.assertEqual(self.ids(lid), ["202", "100", "101", "112", "102", "103", "201", "110", "111"])

    def test_annuals_are_in_unless_deleted(self):
        lid = self.rl.keep_franchise("bkv")
        self.issue("190", "10", 1, "2012-03-02", annual=1)
        self.assertEqual(self.ids(lid), ["101", "190", "102", "103", "201"])
        self.sql("update issues set deleted = 1 where issue_id = '190'")  # an annual taken out of its series
        self.assertEqual(self.ids(lid), ["101", "102", "103", "201"])

    def test_switched_off_or_gone(self):
        lid = self.rl.keep_franchise("bkv")
        self.sql("update franchises set switched = 0")
        self.assertEqual((self.rl.view(lid)["list"]["franchise"], self.items(lid)), ("off", []))
        self.assertEqual(self.rl.next_after("101"), [])
        self.sql("delete from franchises")
        self.assertEqual((self.rl.view(lid)["list"]["franchise"], self.items(lid)), ("gone", []))
        self.assertEqual(self.rl.lists()[0]["count"], 0)
        self.rl.delete(lid)
        with self.assertRaises(ListError) as e:
            self.rl.keep_franchise("bkv")
        self.assertEqual(e.exception.status, 404)

    def test_not_edited_by_hand_but_can_be_renamed(self):
        lid = self.rl.keep_franchise("bkv")
        for f in (lambda: self.rl.add(lid, ["102"]), lambda: self.rl.move(lid, "101", 0), lambda: self.rl.remove(lid, "101")):
            with self.assertRaises(ListError):
                f()
        self.rl.rename(lid, "Brian K.")
        self.assertEqual(self.rl.view(lid)["list"]["name"], "Brian K.")

    def test_next_held_issue(self):
        lid = self.rl.keep_franchise("bkv")
        self.assertEqual([(n["list_id"], n["next"]["issue_id"]) for n in self.rl.next_after("101")], [(lid, "201")])


class TestNextInList(ListsCase):
    def test_next_held_issue_after_this_one(self):
        lid = self.rl.create("Order")
        self.rl.add(lid, ["101", "102", "103", "201"])
        nxt = self.rl.next_after("101")
        self.assertEqual([(n["list_id"], n["next"]["issue_id"]) for n in nxt], [(lid, "201")])  # skips unheld
        self.assertEqual(self.rl.next_after("201"), [])  # the last one


if __name__ == "__main__":
    unittest.main()
