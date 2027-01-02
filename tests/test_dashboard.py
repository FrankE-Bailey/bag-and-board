import unittest

import dashboard
import reader
from tests.test_opds import OpdsCase


class FakeLists:
    def __init__(self, nexts=None):
        self.nexts = nexts or {}

    def next_after(self, issue_id):
        return self.nexts.get(issue_id, [])


class TestContinueReading(OpdsCase):
    def setUp(self):
        super().setUp()
        self.now = [100.0]
        self.state = reader.ReadState(self.path, clock=lambda: self.now[0])

    def at(self, t):
        self.now[0] = t

    def keys(self, out):
        return [(x["kind"], x["key"]) for x in out]

    def test_nothing_read_yet(self):
        self.assertEqual(dashboard.continue_reading(self.state, self.shelf, FakeLists()), [])

    def test_part_read_issue_with_progress(self):
        self.state.save("10", "102", 0, 4, 20)
        out = dashboard.continue_reading(self.state, self.shelf, FakeLists())
        self.assertEqual(self.keys(out), [("progress", "k102")])
        self.assertEqual((out[0]["label"], out[0]["progress"], out[0]["comic_id"]), ("Saga #2", 0.25, "10"))

    def test_part_read_issue_inside_a_bundle(self):
        import sqlite3
        c = sqlite3.connect(self.path)
        with c:
            c.execute("insert into issues (issue_id, comic_id, series_name, number, int_number, status, annual, deleted, "
                      "source) values ('103', '10', 'Saga', '3', 3, 'Wanted', 0, 0, 'app')")
            c.execute("insert into bundles (key, comic_id, issue_id, annual) values ('k102', '10', '103', 0)")
        c.close()
        self.state.save("10", "103", 0, 4, 20)
        out = dashboard.continue_reading(self.state, self.shelf, FakeLists())
        self.assertEqual([(x["key"], x["issue_id"], x["label"]) for x in out], [("k102", "103", "Saga #3")])

    def test_finished_issue_offers_the_next_one(self):
        self.state.save("10", "101", 0, 19, 20)
        out = dashboard.continue_reading(self.state, self.shelf, FakeLists())
        self.assertEqual(self.keys(out), [("series", "k102")])
        self.assertIsNone(out[0]["progress"])

    def test_next_already_read_is_skipped(self):
        self.state.save("10", "102", 0, 19, 20)
        self.at(200.0)
        self.state.save("10", "101", 0, 19, 20)  # re-read #1 after finishing #2
        self.assertEqual(self.keys(dashboard.continue_reading(self.state, self.shelf, FakeLists())), [])

    def test_one_per_series_most_recent_first(self):
        self.state.save("10", "101", 0, 3, 20)
        self.at(200.0)
        self.state.save("20", "201", 0, 2, 20)
        self.at(300.0)
        self.state.save("10", "102", 0, 5, 20)
        out = dashboard.continue_reading(self.state, self.shelf, FakeLists())
        self.assertEqual(self.keys(out), [("progress", "k102"), ("progress", "k201")])

    def test_next_in_a_reading_list(self):
        lists = FakeLists({"301": [{"list_id": 7, "name": "Crossover", "next": {"issue_id": "201"}}]})
        self.state.save("30", "301", 0, 19, 20)
        out = dashboard.continue_reading(self.state, self.shelf, lists)
        self.assertEqual(self.keys(out), [("list", "k201")])
        self.assertEqual(out[0]["list"], "Crossover")

    def test_limit(self):
        for n, (cid, iid) in enumerate([("10", "101"), ("20", "201"), ("30", "301")]):
            self.at(100.0 + n)
            self.state.save(cid, iid, 0, 1, 20)
        self.assertEqual(len(dashboard.continue_reading(self.state, self.shelf, FakeLists(), limit=2)), 2)


class TestRecentlyAdded(OpdsCase):
    def test_newest_first_one_card_per_series(self):
        out = dashboard.recently_added(self.shelf, limit=3)
        self.assertEqual([(x["key"], x["count"]) for x in out], [("k201", 1), ("k110", 4), ("k301", 1)])
        self.assertEqual(set(out[0]), {"key", "label", "series", "comic_id", "issue_id", "annual", "added", "count"})


class TestRecentlyAddedAfterAPass(OpdsCase):
    def test_goes_by_the_date_added_not_the_last_pass(self):
        import store
        c = store.open_db(self.path)
        with c:
            c.execute("update files set seen_at = 500.0")  # what a pass leaves: one time for all of them
            c.executemany("insert into added (comic_id, issue_id, annual, at) values (?, ?, ?, ?)",
                          [("10", "101", 0, 1.0), ("10", "102", 0, 2.0), ("10", "110", 0, 3.0), ("10", "199", 1, 4.0),
                           ("20", "201", 0, 9.0), ("30", "301", 0, 20.0)])
        c.close()
        out = dashboard.recently_added(self.shelf)
        self.assertEqual([(x["key"], x["added"]) for x in out], [("k301", 20.0), ("k201", 9.0), ("k199", 4.0)])


class TestContinueInABundle(TestContinueReading):
    def setUp(self):
        super().setUp()
        import sqlite3
        c = sqlite3.connect(self.path)
        with c:  # #2's file holds #2 and #3; #4 is a file of its own
            for iid, n in (("103", 3), ("104", 4)):
                c.execute("insert into issues (issue_id, comic_id, series_name, number, int_number, status, annual, deleted, "
                          "source) values (?, '10', 'Saga', ?, ?, 'Wanted', 0, 0, 'app')", (iid, str(n), n))
            c.execute("insert into bundles (key, comic_id, issue_id, annual) values ('k102', '10', '103', 0)")
            row = dict(zip([d[0] for d in c.execute("select * from files where key = 'k102'").description],
                           c.execute("select * from files where key = 'k102'").fetchone()), key="k104", issue_id="104")
            c.execute("insert into files (%s) values (%s)" % (",".join(row), ",".join("?" * len(row))), list(row.values()))
        c.close()

    def after(self, issue_id):
        self.at(self.now[0] + 1)
        self.state.save("10", issue_id, 0, 19, 20)
        return [(x["kind"], x["key"], x["issue_id"], x["label"]) for x in
                dashboard.continue_reading(self.state, self.shelf, FakeLists())]

    def test_the_next_issue_inside_it_then_the_one_after_it(self):
        self.assertEqual(self.after("102"), [("series", "k102", "103", "Saga #3")])
        self.assertEqual(self.after("103"), [("series", "k104", "104", "Saga #4")])

    # these are about a series without a bundle
    test_part_read_issue_inside_a_bundle = test_next_already_read_is_skipped = None


if __name__ == "__main__":
    unittest.main()
