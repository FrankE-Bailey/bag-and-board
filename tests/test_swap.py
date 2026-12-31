import os
import sqlite3
import unittest

import swap
from editing import Editor
from journal import Journal
from tests.test_collected import CollectedCase


class Lib:
    """The library's file rows, straight from the catalogue."""
    def __init__(self, case):
        self.case, self.woken = case, 0

    def rows_for(self, cid):
        return [dict(zip(("key", "path", "size", "issue_id", "annual", "variant"), r)) for r in self.case.q(
            "select key, path, size, issue_id, annual, variant from files where comic_id = ? order by key", (cid,))]

    def forget(self, keys):
        for k in keys:
            self.case.q("delete from files where key = ?", (k,))

    def wake(self):
        self.woken += 1


class SwapCase(CollectedCase):
    def setUp(self):
        super().setUp()
        self.root = os.path.join(self.tmp.name, "Comics")
        os.makedirs(self.root)
        self.binned, self.bad, self.busy, self.stuck = [], set(), set(), set()
        self.lib = Lib(self)
        self.journal = Journal(self.db, recycle=self.bin)
        self.s = swap.Swapper(self.cat, self.lib, self.journal, lambda: [self.root], lambda cid: cid in self.busy, self.b,
                              Editor(self.cat, self.journal, lambda: [self.root]), damaged=lambda p: p in self.bad)
        self.gcd("update gcd_issue set page_count = 100 where id = 220")  # 72 of them from the single issues
        self.series("M", "Saga Epic Collection: The MODOK Years", "trade", None, "1", "2020")  # holds #2, #3 and #4
        self.b.run_once()

    def gcd(self, sql):
        c = sqlite3.connect(self.copy)
        with c:
            c.executescript(sql)
        c.close()

    def bin(self, path):
        if path in self.stuck:
            raise OSError("in use")
        self.binned.append(os.path.basename(path))
        os.remove(path)

    def put(self, cid, n, name=None, variant=None, pages=None):
        name = name or "%s%s.cbz" % (cid, n)
        path = os.path.join(self.root, name)
        with open(path, "wb") as f:
            f.write(b"x" * 10)
        self.q("insert into files (key, path, size, mtime, comic_id, issue_id, annual, kind, seen_at, variant) values (?, ?, 10, 1, ?, ?, 0, 'digital', 0, ?)",
               (name, path, cid, cid + n, variant))
        if pages:
            self.q("insert into page_counts (key, size, mtime, pages) values (?, 10, 1, ?)", (name, pages))
        return path

    def status(self, iid):
        return self.q("select status from issues where issue_id = ?", (iid,))[0][0]


class TestWithTrades(SwapCase):
    def test_what_would_go(self):
        self.put("M", "1")
        for n in "123":
            self.put("A", n)
        self.put("A", "2", "A2 variant.cbz", variant="Cover B")
        p = self.s.plan("A")
        self.assertEqual((p["way"], p["busy"]), ("trades", False))
        [b] = p["books"]
        self.assertEqual((b["have"]["comic_id"], [f["number"] for f in b["files"]], b["bytes"], b["problem"]), ("M", ["2", "3"], 20, None))
        self.assertEqual(p["kept"], ["1"])

    def test_the_files_go_and_arent_wanted_again(self):
        self.put("M", "1")
        self.put("A", "1"), self.put("A", "2"), self.put("A", "3")
        r = self.s.run("A", ["A2.cbz", "A3.cbz"])
        self.assertEqual((r["recycled"], r["bytes"], r["problems"]), (2, 20, []))
        self.assertEqual(self.binned, ["A2.cbz", "A3.cbz"])
        self.assertEqual([self.status("A" + n) for n in "1234"], ["Wanted", "Skipped", "Skipped", "Wanted"])
        self.assertEqual(self.journal.batches()[-1]["kind"], "replace")

    def test_only_what_was_shown_can_go(self):
        self.put("M", "1"), self.put("A", "1"), self.put("A", "2")
        for keys in (["A1.cbz"], ["M1.cbz"], ["nope"], []):
            with self.assertRaises(swap.SwapRefused):
                self.s.run("A", keys)
        self.assertEqual(self.binned, [])

    def test_a_trade_that_isnt_sound_replaces_nothing(self):
        path = self.put("M", "1", pages=40)  # the book has 100
        self.put("A", "2")
        self.assertIn("40 of about 100 pages", self.s.plan("A")["books"][0]["problem"])
        with self.assertRaises(swap.SwapRefused):
            self.s.run("A", ["A2.cbz"])
        self.q("update page_counts set pages = 90")
        self.assertIsNone(self.s.plan("A")["books"][0]["problem"])
        self.bad.add(path)
        self.assertIn("damaged", self.s.plan("A")["books"][0]["problem"])
        self.bad.clear()
        os.remove(path)
        self.assertIn("isn't there", self.s.plan("A")["books"][0]["problem"])

    def test_a_file_with_an_issue_the_trade_lacks_stays(self):
        self.put("M", "1"), self.put("A", "2")
        self.q("insert into bundles (key, comic_id, issue_id, annual) values ('A2.cbz', 'A', 'A1', 0), ('A2.cbz', 'A', 'A2', 0)")
        self.assertEqual(self.s.plan("A")["books"][0]["files"], [])

    def test_inside_another_comic_isnt_a_trade(self):
        self.series("W", "The Walking Dead", "issues", 23, ["63"])
        self.put("W", "63"), self.put("A", "1")
        self.b.run_once()
        self.assertEqual(self.s.plan("A")["books"], [])

    def test_nothing_while_a_download_is_on_its_way(self):
        self.put("M", "1"), self.put("A", "2")
        self.busy.add("A")
        self.assertTrue(self.s.plan("A")["busy"])
        with self.assertRaises(swap.SwapRefused):
            self.s.run("A", ["A2.cbz"])

    def test_one_that_cant_go_is_said_and_stays_wanted_as_it_was(self):
        self.put("M", "1")
        self.stuck.add(self.put("A", "2"))
        self.put("A", "3")
        r = self.s.run("A", ["A2.cbz", "A3.cbz"])
        self.assertEqual((r["recycled"], len(r["problems"])), (1, 1))
        self.assertEqual([self.status("A2"), self.status("A3")], ["Wanted", "Skipped"])


class TestWithIssues(SwapCase):
    def test_not_until_every_issue_is_here(self):
        self.put("M", "1"), self.put("A", "2"), self.put("A", "3")
        p = self.s.plan("M")
        self.assertEqual(p["way"], "issues")
        [b] = p["books"]
        self.assertEqual([(i["number"], i["here"]) for i in b["issues"]], [("2", True), ("3", True), ("4", False)])
        self.assertIn("1 issue", b["problem"])
        with self.assertRaises(swap.SwapRefused):
            self.s.run("M", ["M1.cbz"])
        self.put("A", "4")
        self.assertIsNone(self.s.plan("M")["books"][0]["problem"])
        self.assertEqual(self.s.run("M", ["M1.cbz"])["recycled"], 1)
        self.assertEqual((self.binned, self.status("M1")), (["M1.cbz"], "Skipped"))

    def test_an_issue_of_a_series_that_isnt_in_the_library(self):
        self.put("M", "1")
        for n in "234":
            self.put("A", n)
        self.gcd("""insert into gcd_series values (30, 'Saga Special', 2015, 1, 1, 25, 0);
                insert into gcd_issue values (300, 30, '1', '', 36, '2015-01-00', null, '', 0);
                insert into gcd_story values (30, 300, 19, 20, 0);
                insert into gcd_reprint (origin_id, target_id, origin_issue_id, target_issue_id) values (30, null, 300, 220);""")
        [b] = self.s.plan("M")["books"]
        self.assertEqual([(i["name"], i["number"], i["here"], i["comic_id"]) for i in b["issues"] if not i["here"]], [("Saga Special", "1", False, None)])
        self.assertIsNotNone(b["problem"])

    def test_a_book_the_database_knows_little_about(self):
        self.put("M", "1")
        for n in "234":
            self.put("A", n)
        self.gcd("update gcd_issue set page_count = 300 where id = 220")
        self.assertIn("only 72 of about 300 pages", self.s.plan("M")["books"][0]["problem"])
        with self.assertRaises(swap.SwapRefused):
            self.s.run("M", ["M1.cbz"])

    def test_an_issue_with_only_some_of_its_stories_in_the_trade_is_needed_too(self):
        self.put("M", "1")
        for n in "34":
            self.put("A", n)
        self.gcd("delete from gcd_reprint where origin_id = 4")  # of #2, its long story alone
        self.assertEqual([(i["number"], i["here"]) for i in self.s.plan("M")["books"][0]["issues"]], [("2", False), ("3", True), ("4", True)])

    def test_a_story_made_for_the_trade(self):
        self.put("M", "1")
        for n in "234":
            self.put("A", n)
        self.gcd("insert into gcd_story values (50, 220, 19, 10, 0), (51, 220, 19, 72, 0), (52, 220, 19, 1, 0); "
                 "insert into gcd_reprint (origin_id, target_id, origin_issue_id, target_issue_id) values (5, 51, 103, 220)")
        self.assertIn("10 pages of comics", self.s.plan("M")["books"][0]["problem"])

    def test_a_damaged_issue_doesnt_count(self):
        self.put("M", "1"), self.put("A", "2"), self.put("A", "3")
        self.bad.add(self.put("A", "4"))
        self.assertIsNotNone(self.s.plan("M")["books"][0]["problem"])

    def test_no_copy_no_way_to_tell(self):
        self.put("M", "1")
        self.cat.settings_set("gcd_dump", "")
        self.assertEqual(self.s.plan("M")["books"], [])


if __name__ == "__main__":
    unittest.main()
