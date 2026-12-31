import os
import sqlite3
import tempfile
import unittest

import autolog
import catalogue
import store


def row(at, num, cid="A", series="Series A", how="auto", session=None, annual=False, iid=None, year="2020"):
    return dict(at=at, issue_id=iid or "%s%s%s" % (cid, "x" if annual else "", num), how=how, session=session, comic_id=cid,
                series=series, year=year, number=num, annual=annual)


class TestNumbers(unittest.TestCase):
    def test_runs_and_loose_ones(self):
        for nums, want in ((["17", "18", "19", "27", "99"], "#17-19, #27, #99"), (["3", "1", "2"], "#1-3"), (["1", "2"], "#1-2"),
                           (["5"], "#5"), (["0", "1", "1.5", "2", "3"], "#0-1, #1.5, #2-3"), (["1", "½", "2.MU"], "#1, #2.MU, #½"),
                           (["-1", "0"], "#-1, #0"), ([], "")):
            self.assertEqual(autolog.ranges(nums), want)


class TestSessions(unittest.TestCase):
    def test_newest_session_first_series_by_name(self):
        got = autolog.sessions([row(105, "1", session=100), row(110, "2", session=100), row(111, "4", "B", "Batman", session=100),
                                row(9000, "3", session=8900)])
        self.assertEqual([(s["at"], s["issues"], [(x["series"], x["numbers"], x["count"]) for x in s["series"]]) for s in got],
                         [(8900, 1, [("Series A", "#3", 1)]), (100, 3, [("Batman", "#4", 1), ("Series A", "#1-2", 2)])])

    def test_annuals_have_their_own_numbers(self):
        s = autolog.sessions([row(1, "1", session=1), row(2, "1", session=1, annual=True), row(3, "2", session=1, annual=True)])[0]
        self.assertEqual([(x["numbers"], x["annuals"], x["count"]) for x in s["series"]], [("#1", "#1-2", 3)])

    def test_the_same_issue_twice_counts_once(self):
        s = autolog.sessions([row(1, "1", session=1), row(9, "1", session=1)])[0]
        self.assertEqual((s["issues"], s["series"][0]["numbers"]), (1, "#1"))

    def test_older_rows_without_a_session_are_split_by_a_long_gap(self):
        got = autolog.sessions([row(100, "1"), row(700, "2"), row(100 + 7200, "3")])
        self.assertEqual([(s["at"], s["issues"]) for s in got], [(7300, 1), (100, 2)])

    def test_the_rss_watch_and_digital_copies_are_told_apart_and_retries_left_out(self):
        got = autolog.sessions([row(100, "1", session=100), row(101, "2", how="upgrade", session=100), row(102, "3", how="rss"),
                                row(103, "4", how="retry")])
        self.assertEqual(sorted((s["kind"], s["series"][0]["how"], s["series"][0]["numbers"]) for s in got if s["issues"] == 1),
                         [("rss", "rss", "#3")])
        self.assertEqual([(x["how"], x["numbers"]) for s in got if s["kind"] == "auto" for x in s["series"]],
                         [("auto", "#1"), ("upgrade", "#2")])

    def test_a_series_nobody_recorded(self):
        s = autolog.sessions([row(1, None, None, None, iid="77", session=1), row(1, None, None, None, iid="78", session=1)])[0]
        self.assertEqual([(x["comic_id"], x["series"], x["numbers"], x["count"]) for x in s["series"]], [(None, None, "", 2)])


class TestKept(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "app.db")

    def tearDown(self):
        self.tmp.cleanup()

    def add(self):
        c = sqlite3.connect(self.path)
        with c:
            c.execute("insert into series (comic_id, name, year) values ('A', 'Series A', '2020')")
            c.executemany("insert into issues (issue_id, comic_id, series_name, number, int_number, status, release_date, annual, "
                          "source) values (?, 'A', 'Series A', ?, ?, ?, '2020-01-01', ?, 'cv')",
                          [("a1", "1", 1000, "Wanted", 0), ("a2", "2", 2000, "Wanted", 0), ("a3", "3", 3000, "Skipped", 0),
                           ("a9", "1", 1000, "Wanted", 1)])
        c.close()

    def test_a_removed_series_keeps_its_name(self):
        cat = catalogue.Catalogue(self.path)
        self.add()
        cat.record_auto_download(50.0, "a1", "dc", "auto", dict(comic_id="A", series="Series A", number="1", annual=False), 40.0)
        cat.remove_series("A")
        rows, wanted = cat.auto_log(True, "2026-12-31")
        self.assertEqual(rows, [row(50.0, "1", session=40.0, iid="a1")])
        self.assertEqual(wanted, {})

    def test_what_a_series_still_wants(self):
        cat = catalogue.Catalogue(self.path)
        self.add()
        cat.record_auto_download(50.0, "a1", "dc", "auto", dict(comic_id="A", series="Series A", number="1", annual=False), 40.0)
        self.assertEqual({k: sorted(v) for k, v in cat.auto_log(True, "2026-12-31")[1].items()}, {"A": ["a1", "a2", "a9"]})
        self.assertEqual({k: sorted(v) for k, v in cat.auto_log(False, "2026-12-31")[1].items()}, {"A": ["a1", "a2"]})

    def test_migration_38_names_what_was_already_recorded(self):
        c = sqlite3.connect(self.path)
        for i, m in enumerate(store.MIGRATIONS[:37]):
            c.executescript("begin;" + m + "pragma user_version = %d; commit;" % (i + 1))
        c.close()
        self.add()
        c = sqlite3.connect(self.path)
        with c:
            c.executemany("insert into auto_downloads (at, issue_id, source, how) values (?, ?, 'dc', 'auto')",
                          [(1.0, "a2"), (2.0, "a9"), (3.0, "gone")])
        c.close()
        rows, _ = catalogue.Catalogue(self.path).auto_log(True, "2026-12-31")
        self.assertEqual(rows, [row(1.0, "2", iid="a2"), row(2.0, "1", iid="a9", annual=True),
                                row(3.0, None, None, None, iid="gone", year=None)])


if __name__ == "__main__":
    unittest.main()
