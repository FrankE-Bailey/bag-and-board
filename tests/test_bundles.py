import unittest

import bundles
from tests.test_catalogue import CatalogueCase, TODAY

CRISIS = "Rick and Morty - Crisis on C-137 - c%03d (OShot) - p%03d [dig] [Oni Press] [danke-Empire] {HQ}.jpg"


class TestRanges(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(bundles.parse("1-4"), [("1", "4")])
        self.assertEqual(bundles.parse(" 1 - 4 , 6 "), [("1", "4"), ("6", "6")])
        self.assertEqual(bundles.parse("#2"), [("2", "2")])
        self.assertEqual(bundles.parse(""), [])
        for bad in ("x", "4-1", "1-", "1-2000"):
            with self.assertRaises(ValueError, msg=bad):
                bundles.parse(bad)

    def test_covers(self):
        spans = bundles.parse("1-3, 5")
        self.assertEqual([n for n in ("1", "2", "3", "3.1", "4", "5", "05", "6") if bundles.covers(spans, n)],
                         ["1", "2", "3", "5", "05"])

    def test_suggest_from_chapters(self):
        pages = [CRISIS % (c, p) for c, p in ((1, 0), (1, 1), (2, 30), (3, 60), (4, 113))]
        self.assertEqual(bundles.suggest("Rick and Morty Crisis on C-137 001 (2022).cbz", pages), "1-4")

    def test_suggest_from_the_name(self):
        self.assertEqual(bundles.suggest("Saga 001-006 (2012).cbz", []), "1-6")
        self.assertEqual(bundles.suggest("Saga #7-12 (2013).cbr", []), "7-12")

    def test_no_suggestion(self):
        self.assertIsNone(bundles.suggest("Rick and Morty Crisis on C-137 001 (2022).cbz", ["p001.jpg", "p002.jpg"]))
        self.assertIsNone(bundles.suggest("X-Men 1991-2001 Omnibus.cbz", ["c001 p1.jpg"]))  # years, one chapter


class TestParts(unittest.TestCase):
    def test_chapters_numbered_as_the_issues(self):
        pages = [CRISIS % (c, p) for c, p in ((1, 0), (1, 1), (1, 2), (2, 3), (2, 4), (3, 5), (4, 6), (4, 7))]
        self.assertEqual(bundles.parts(pages, ["1", "2", "3", "4"]), [(0, 3), (3, 5), (5, 6), (6, 8)])

    def test_chapters_in_order_when_numbered_from_one(self):
        pages = ["X c001 p1.jpg", "X c001 p2.jpg", "X c002 p1.jpg", "X c003 p1.jpg"]
        self.assertEqual(bundles.parts(pages, ["7", "8", "9"]), [(0, 2), (2, 3), (3, 4)])

    def test_no_parts_when_chapters_dont_fit(self):
        self.assertIsNone(bundles.parts(["X c001 p1.jpg", "X c002 p1.jpg"], ["1", "2", "3"]))
        self.assertIsNone(bundles.parts(["p1.jpg", "p2.jpg"], ["1", "2"]))
        self.assertIsNone(bundles.parts(["X c002 p1.jpg", "X c001 p1.jpg"], ["1", "2"]))  # out of order


class TestBundleCounts(CatalogueCase):
    def setUp(self):
        super().setUp()
        self.files = [dict(key="k1", path="q:\\x\\Series A 001.cbz", comic_id="A", issue_id="a1", annual=0,
                           how="number", kind="digital")]
        self.cat.replace_files(self.files, 1000.0)

    def missing(self, mode="all"):
        return {i["issue_id"]: i["status"] for i in self.cat.missing_issues("A", mode, True, TODAY)}

    def test_a_bundle_has_the_issues_it_covers(self):
        self.assertIn("a2", self.missing())
        self.assertEqual(self.cat.set_bundle("k1", "1-3"), {"covers": ["1", "2", "3"], "spec": "1-3"})
        self.assertEqual(self.missing(), {"a6": "Skipped", "aa1": "Wanted"})  # #6 and the annual aren't covered
        g = {i["issue_id"]: i for i in self.cat.gallery("A", TODAY, True)}
        self.assertEqual((g["a2"]["status"], g["a2"]["files"][0]["key"], g["a2"]["files"][0]["bundle"]),
                         ("Have digital", "k1", True))
        self.assertFalse(g["a1"]["files"][0].get("bundle"))
        self.assertEqual(self.cat.bundle_of("k1"), "1-3")

    def test_clearing_it(self):
        self.cat.set_bundle("k1", "1-3")
        self.assertEqual(self.cat.set_bundle("k1", ""), {"covers": [], "spec": ""})
        self.assertIn("a2", self.missing())
        self.assertIsNone(self.cat.bundle_of("k1"))

    def test_counts_only_while_the_file_is_there(self):
        self.cat.set_bundle("k1", "1-2")
        self.cat.replace_files([], 2000.0)
        self.assertEqual(self.missing()["a2"], "Wanted")
        self.cat.replace_files(self.files, 3000.0)
        self.assertNotIn("a2", self.missing())

    def test_dead_ends_and_series_counts(self):
        self.cat.record_searches("A", [("a2", False, False)], 1000.0)
        self.cat.record_searches("A", [("a2", False, False)], 2000.0)
        self.assertIn("a2", [i["issue_id"] for i in self.cat.dead_ends(TODAY, True, now=3000.0)])
        self.cat.set_bundle("k1", "1-2")
        self.assertNotIn("a2", [i["issue_id"] for i in self.cat.dead_ends(TODAY, True, now=3000.0)])
        got = {s["comic_id"]: s["wanted"] for s in self.cat.list_series("all", True, TODAY)}
        self.assertEqual(got["A"], 1)  # the annual

    def test_bad_ranges(self):
        with self.assertRaises(ValueError):
            self.cat.set_bundle("k1", "40-50")  # no such issues
        with self.assertRaises(KeyError):
            self.cat.set_bundle("nope", "1-2")


if __name__ == "__main__":
    unittest.main()
