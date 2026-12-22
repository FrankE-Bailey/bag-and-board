"""The library index: files on disk matched to catalogue issues and described."""
import unittest

import library_index as li

SERIES = [("A", "Series A", r"q:\L\A"), ("T", "The Terrifics Annual", r"q:\L\T"), ("B", "Batman", "q:/L/B")]
ISSUES = [
    # comic_id, issue_id, annual, number, issue_date, release_date, location (Mylar's filename)
    ("A", "a1", 0, "1", "2020-01-01", "2019-11-20", "Series A 001 (2020).cbz"),
    ("A", "a2", 0, "2", "2020-02-01", "2019-12-18", None),
    ("A", "aa1", 1, "1", "2020-08-01", "2020-07-01", None),
    ("A", "ab1", 1, "1", "2021-08-01", "2021-07-01", None),
    ("A", "a05", 0, "0.5", "2019-06-01", None, None),
    ("T", "t1", 0, "1", "2018-03-01", None, None),
    ("B", "b616", 0, "616a", "2003-01-01", None, "Batman 616A (2003).cbr"),
]


def index(assignments=None):
    return li.SeriesIndex.build(SERIES, ISSUES, assignments or {})


class TestMatchFile(unittest.TestCase):
    def test_key(self):
        self.assertEqual(li._key("q:/L/A/x.cbz"), li._key(r"Q:\L\A\X.CBZ"))

    def test_mylar_name_first(self):
        self.assertEqual(li.match_file(r"q:\L\B\Batman 616A (2003).cbr", index()), ("B", "b616", 0, "mylar", None))
        self.assertEqual(li.match_file(r"q:\L\A\series a 001 (2020).CBZ", index()), ("A", "a1", 0, "mylar", None))

    def test_number_match(self):
        self.assertEqual(li.match_file(r"q:\L\A\Series A 002 (2020).cbz", index()), ("A", "a2", 0, "number", None))
        self.assertEqual(li.match_file(r"q:\L\A\Series A 000.5 (2019).cbr", index()), ("A", "a05", 0, "number", None))

    def test_zip_and_rar_names(self):
        self.assertEqual(li.match_file(r"q:\L\A\Series A 002 (2020).rar", index()), ("A", "a2", 0, "number", None))

    def test_annual_by_name(self):
        self.assertEqual(li.match_file(r"q:\L\A\Series A Annual 001 (2020).cbz", index()), ("A", "aa1", 1, "number", None))

    def test_series_named_annual(self):
        self.assertEqual(li.match_file(r"q:\L\T\The Terrifics Annual 001 (2018).cbr", index()), ("T", "t1", 0, "number", None))

    def test_year_breaks_ties(self):
        self.assertEqual(li.match_file(r"q:\L\A\Series A 2021 Annual 001 (2021).cbz", index()), ("A", "ab1", 1, "number", None))

    def test_tie_is_unmatched(self):
        self.assertEqual(li.match_file(r"q:\L\A\Series A Annual 001.cbz", index()),
                         (None, None, None, None, "annual #1 matches 2 issues"))

    def test_number_not_in_series(self):
        self.assertEqual(li.match_file(r"q:\L\A\Series A 009 (2020).cbz", index()),
                         (None, None, None, None, "no #9 in this series"))

    def test_unknown_folder(self):
        self.assertEqual(li.match_file(r"q:\L\Other\x 001.cbz", index()), (None, None, None, None, "folder isn't a series"))

    def test_variants_folder(self):
        p = r"q:\L\A\Variants\Series A 002 (2020) (VC - X).cbz"
        self.assertEqual(li.match_file(p, index()), ("A", "a2", 0, "number", None))
        self.assertEqual(li.describe(p, 50 * 2**20, None)["variant"], "VC - X")

    def test_assignment_wins(self):
        p = r"q:\L\Other\x 001.cbz"
        self.assertEqual(li.match_file(p, index({li._key(p): ("A", "a2", 0)})), ("A", "a2", 0, "assigned", None))

    def test_odd_names(self):
        idx = index()
        for name in ["Zot 000.5 (1986).cbr", "Batman Annual Annual 001 (2017).cbr", "Ünïcode 003 (2001).cbz",
                     "no extension", "Spider-Man-Deadpool 001.MU (2017).cbr", "(2019).cbz", ".cbz", "Series A.cbz"]:
            with self.subTest(name=name):
                r = li.match_file("q:\\L\\A\\" + name, idx)
                self.assertEqual(len(r), 5)
                self.assertTrue(r[3] or r[4], r)  # matched, or a reason why not
        self.assertEqual(li.match_file(r"q:\L\A\no extension", idx)[4], "no issue number in the name")


class TestDescribe(unittest.TestCase):
    def test_describe(self):
        d = li.describe(r"q:\L\A\Series A 002 (2020) (digital) (Marika-Empire).cbz", 30 * 2**20, 1500)
        self.assertEqual((d["kind"], d["grp"], d["variant"]), ("digital", "Marika-Empire", None))
        self.assertEqual(d["tags"], ["digital", "Marika-Empire"])
        d = li.describe(r"q:\L\A\Series A 002 (2020) (c2c).cbr", 30 * 2**20, 1450)
        self.assertEqual((d["kind"], d["grp"]), ("scan", None))
        self.assertEqual(li.describe(r"q:\L\A\x 002.cbr", 30 * 2**20, None)["kind"], "unknown")
        self.assertEqual(li.describe(r"q:\L\A\x 002.cbr", 30 * 2**20, 3000)["kind"], "digital")

    def test_digital_zip(self):
        self.assertEqual(li.describe(r"q:\L\A\Series A 002 (2020) (digital) (Zone-Empire).zip", 30 * 2**20, None)["kind"],
                         "digital")

    def test_group_inside_digital_tag(self):
        self.assertEqual(li.describe(r"q:\L\A\DCeased 001 (2019) (digital-Empire).cbr", 30 * 2**20, None)["grp"], "Empire")

    def test_variant_by_name_and_size(self):
        n = r"q:\L\A\Blood Hunt 001 (2024) Artgerm Variant (Digital) (MikeNY76).cbz"
        self.assertEqual(li.describe(n, 4 * 2**20, None)["variant"], "Artgerm Variant")
        self.assertIsNone(li.describe(n, 40 * 2**20, None)["variant"])


if __name__ == "__main__":
    unittest.main()
