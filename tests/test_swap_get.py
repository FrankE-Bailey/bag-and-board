import sqlite3
import unittest

import comicvine
import swap
import swap_get
from tests.test_swap import SwapCase


def vol(i, name, year, issues, deck=None):
    return dict(volume_id=str(i), name=name, start_year=year, publisher="Image", issues=issues, cover_url=None, deck=deck)


class CV:
    api_key = "K"

    def __init__(self):
        self.found, self.asked, self.issues = [], [], {}

    def search_volumes(self, name, limit=20, priority="user"):
        self.asked.append(name)
        return [dict(v) for v in self.found]

    def volume(self, vid, priority="user"):
        return next(dict(v) for v in self.found if v["volume_id"] == vid)

    def volume_issues(self, vid, priority="user"):
        return [dict(issue_id=vid + "-" + n, number=n, name=None, cover_date="2015-01-01", store_date=None, cover_url=None) for n in self.issues[vid]]


class Runner:
    def __init__(self):
        self.jobs, self.sent = {}, []

    def submit(self, cid, name, issues, **how):
        self.sent.append((cid, [i["number"] for i in issues], how))
        return "j%d" % len(self.sent)


class GetCase(SwapCase):
    def setUp(self):
        super().setUp()
        self.cv, self.runner = CV(), Runner()
        self.q("update issues set issue_date = '2012-01-01'")
        self.g = swap_get.Getter(self.cat, self.cv, self.s.editor, self.runner, self.s, lambda: [self.root], today=lambda: "2026-12-31")


class TestPicking(unittest.TestCase):
    def test_the_exact_year_decides_between_editions(self):
        rip = dict(name="Batman: R.I.P.", number="", title="", year=2010)
        found = [vol(1, "Batman R.I.P.", "2009", 1, "Hardcover"), vol(2, "Batman: R.I.P.", "2010", 1, "Trade paperback"), vol(3, "Batman R.I.P.", "2013", 1, "Trade paperback")]
        self.assertEqual(swap_get.pick_trade(rip, found)["volume_id"], "2")
        self.assertIsNone(swap_get.pick_trade(rip, found + [vol(4, "Batman R.I.P.", "2010", 1, "Hardcover")]))
        self.assertEqual(swap_get.pick_series("Saga", 2012, [vol(1, "Saga", "2011", 5), vol(2, "Saga", "2012", 60)])["volume_id"], "2")


class TestTrades(GetCase):
    def setUp(self):
        super().setUp()
        self.put("A", "1")  # inside book 200, "Saga" Vol. 1 of 2012
        self.b.run_once()

    def test_one_thats_in_the_catalogue_already(self):
        self.put("A", "2")  # inside book 220, which M is
        r = self.g.get("A", 220)
        self.assertEqual((r["choose"], self.cv.asked), ([], []))
        self.assertEqual([(s["comic_id"], s["numbers"], s["job"]) for s in r["searching"]], [("M", ["1"], "j1")])
        self.assertEqual(self.runner.sent, [("M", ["1"], dict(auto=True, aside=True))])
        self.assertEqual(self.status("M1"), "Wanted")

    def test_added_from_comicvine_with_only_that_book_wanted(self):
        self.cv.found = [vol(7, "Saga", "2012", 60), vol(8, "Saga", "2012", 9, "Trade paperback collections"), vol(9, "Sagas", "2012", 9, "Trade paperbacks")]
        self.cv.issues["8"] = ["1", "2"]
        r = self.g.get("A", 200)
        self.assertEqual([(s["comic_id"], s["numbers"]) for s in r["searching"]], [("8", ["1"])])
        self.assertEqual(r["added"], ["Saga"])
        self.assertEqual((self.status("8-1"), self.status("8-2")), ("Wanted", "Skipped"))
        self.assertEqual(self.q("select format from series where comic_id = '8'"), [("trade",)])

    def test_when_several_could_be_it_the_person_picks(self):
        self.cv.found = [vol(7, "Saga", "2012", 60), vol(8, "Saga", "2012", 9, "Trade paperbacks"), vol(9, "Saga", "2013", 9, "Trade paperback")]
        self.cv.found[2]["start_year"] = "2012"
        self.cv.issues["9"] = ["1"]
        r = self.g.get("A", 200)
        self.assertEqual((r["searching"], r["added"]), ([], []))
        [c] = r["choose"]
        self.assertEqual([v["volume_id"] for v in c["options"]], ["8", "9", "7"])  # collected editions first
        self.assertEqual(self.q("select count(*) from series"), [(2,)])
        r = self.g.get("A", 200, {c["key"]: "9"})
        self.assertEqual([s["comic_id"] for s in r["searching"]], ["9"])

    def test_the_one_that_was_picked_is_known_when_it_arrives(self):
        self.cv.found = [vol(9, "A Name Nobody Would Guess", "2019", 1)]
        self.cv.issues["9"] = ["1"]
        c = self.g.get("A", 200)["choose"][0]
        self.g.get("A", 200, {c["key"]: "9"})
        self.assertEqual(self.s.ready(), [])
        self.put("9", "-1", "t.cbz")
        self.assertEqual([b["have"]["comic_id"] for b in self.s.plan("A")["books"]], ["9"])
        self.assertEqual(self.s.ready(), [dict(comic_id="A", name="Saga", way="trades")])
        self.s.run("A", ["A1.cbz"])
        self.assertEqual(self.s.ready(), [])

    def test_a_volume_without_that_number(self):
        self.cv.found = [vol(9, "Saga", "2012", 9, "Trade paperbacks")]
        self.cv.issues["9"] = ["5", "6"]
        r = self.g.get("A", 200)
        self.assertEqual(r["searching"], [])
        self.assertIn("has no #1", r["problems"][0])

    def test_what_cant_be_asked_for(self):
        with self.assertRaises(KeyError):
            self.g.get("nope", 200)
        with self.assertRaises(swap.SwapRefused):
            self.g.get("A", 999)
        self.cv.search_volumes = lambda *a, **k: (_ for _ in ()).throw(comicvine.ComicVineBusy("busy"))
        with self.assertRaises(swap.SwapRefused):
            self.g.get("A", 200)


class TestIssues(GetCase):
    def setUp(self):
        super().setUp()
        self.put("M", "1"), self.put("A", "2")
        self.q("update issues set status = 'Skipped' where comic_id = 'A'")

    def test_the_ones_that_arent_here_are_searched_for(self):
        r = self.g.get("M", 220)
        self.assertEqual(self.runner.sent, [("A", ["3", "4"], dict(auto=True, aside=True))])
        self.assertEqual([s["name"] for s in r["searching"]], ["Saga"])
        self.assertEqual([self.status("A" + n) for n in "1234"], ["Skipped", "Skipped", "Wanted", "Wanted"])
        self.put("A", "3")
        self.assertEqual(self.s.ready(), [])
        self.put("A", "4")
        self.assertEqual([x["way"] for x in self.s.ready()], ["issues"])

    def test_a_series_that_isnt_here_is_added(self):
        self.gcd("""insert into gcd_series values (30, 'Saga Special', 2015, 1, 1, 25, 0);
                insert into gcd_issue values (300, 30, '1', '', 36, '2015-01-00', null, '', 0);
                insert into gcd_story values (30, 300, 19, 20, 0);
                insert into gcd_reprint (origin_id, target_id, origin_issue_id, target_issue_id) values (30, null, 300, 220);""")
        self.cv.found = [vol(5, "Saga Special", "2015", 3), vol(6, "Saga Special", "1990", 3), vol(7, "Saga Special", "2015", 1, "Trade paperback")]
        self.cv.issues["5"] = ["1", "2", "3"]
        r = self.g.get("M", 220)
        self.assertEqual([(s["comic_id"], s["numbers"]) for s in r["searching"]], [("A", ["3", "4"]), ("5", ["1"])])
        self.assertEqual((self.status("5-1"), self.status("5-2")), ("Wanted", "Skipped"))
        b = self.s.plan("M")["books"][0]
        self.assertIn("5", [i["comic_id"] for i in b["issues"]])  # known as the database's series from now on

    def test_one_thats_unsure_doesnt_hold_up_the_rest(self):
        self.gcd("""insert into gcd_series values (30, 'Saga Special', 2015, 1, 1, 25, 0);
                insert into gcd_issue values (300, 30, '1', '', 36, '2015-01-00', null, '', 0);
                insert into gcd_story values (30, 300, 19, 20, 0);
                insert into gcd_reprint (origin_id, target_id, origin_issue_id, target_issue_id) values (30, null, 300, 220);""")
        self.cv.found = [vol(5, "Saga Specials", "2015", 3)]
        r = self.g.get("M", 220)
        self.assertEqual([s["comic_id"] for s in r["searching"]], ["A"])
        self.assertEqual([(c["name"], c["year"], c["numbers"]) for c in r["choose"]], [("Saga Special", 2015, ["1"])])
        self.cv.issues["5"] = ["1"]
        r = self.g.get("M", 220, {r["choose"][0]["key"]: "5"})
        self.assertEqual([s["comic_id"] for s in r["searching"]], ["5"])  # the others are being searched for already

    def test_one_that_isnt_out_yet(self):
        self.q("update issues set issue_date = '2027-05-01' where issue_id = 'A4'")
        r = self.g.get("M", 220)
        self.assertEqual(self.runner.sent[0][1], ["3"])
        self.assertIn("#4", r["problems"][0])


if __name__ == "__main__":
    unittest.main()
