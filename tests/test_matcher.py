import unittest

from matcher import normalise_series, normalise_issue, parse_filename, score, query_name


class TestSeries(unittest.TestCase):
    def test_series_name_normalisation(self):
        same = [
            ("Wolverine/Gambit: Victims", "Wolverine Gambit Victims"),
            ("Cloak & Dagger", "Cloak and Dagger"),
            ("Superman - Red Son", "Superman: Red Son"),
        ]
        for a, b in same:
            with self.subTest(a=a):
                self.assertEqual(normalise_series(a), normalise_series(b))
        cases = [
            ("Wolverine/Gambit: Victims", "wolverine gambit victims"),
            ("The Walking Dead", "walking dead"),
            ("Blade v2", "blade"),
            ("X-Men Vol. 3", "x men"),
        ]
        for inp, exp in cases:
            with self.subTest(inp=inp):
                self.assertEqual(normalise_series(inp), exp)


class TestIssue(unittest.TestCase):
    def test_issue_number_edge_cases(self):
        cases = [("001", "1"), ("#4", "4"), ("0", "0"), ("000", "0"), ("½", "0.5"),
                 ("1/2", "0.5"), ("1.50", "1.5"), ("001.MU", "1.mu"), ("-1", "-1"),
                 ("10", "10")]
        for inp, exp in cases:
            with self.subTest(inp=inp):
                self.assertEqual(normalise_issue(inp), exp)
        self.assertNotEqual(normalise_issue("1"), normalise_issue("10"))


class TestParse(unittest.TestCase):
    def test_parse_filename(self):
        p = parse_filename("Terra Obscura 003 (2003) (Zone-Empire).cbr")
        self.assertEqual((p.series, p.issue, p.year, p.ext, p.tags),
                         ("Terra Obscura", "3", 2003, "cbr", ["Zone-Empire"]))
        p = parse_filename("Blade v2 #4(6).cbr")
        self.assertEqual((p.series, p.issue), ("Blade v2", "4"))
        p = parse_filename("The Man Of Steel #2 of 6.cbr")
        self.assertEqual(p.issue, "2")
        p = parse_filename("Hellblazer 250 (2008) (digital) (Minutemen-Faessla).cbz")
        self.assertEqual(p.year, 2008)
        self.assertIn("digital", p.tags)
        self.assertIsNone(parse_filename("readme.txt"))

    def test_parse_underscore_and_dot_names(self):
        for name in ("Batman_001_(2016).cbz", "Batman.001.(2016).cbz", "Batman.001.2016.cbz"):
            with self.subTest(name=name):
                p = parse_filename(name)
                self.assertEqual((p.series, p.issue, p.year), ("Batman", "1", 2016))
        p = parse_filename("Terra_Obscura_1.5.cbr")
        self.assertEqual((p.series, p.issue), ("Terra Obscura", "1.5"))


class TestScore(unittest.TestCase):
    def s(self, name, year=2003, sources=1, slots=0, issue="3"):
        return score(parse_filename(name), "Terra Obscura", issue, year, sources, slots)

    def test_score(self):
        self.assertIsNone(self.s("Top 10 003 (2003).cbr"))
        self.assertIsNone(self.s("Terra Obscura 004 (2003).cbr"))
        plain = self.s("Terra Obscura 003.cbr")
        self.assertGreater(self.s("Terra Obscura 003 (2003).cbr"), plain)
        self.assertLess(self.s("Terra Obscura 003 (1987).cbr"), plain)
        self.assertLess(self.s("Terra Obscura 003 TPB (2004).cbr"), plain)
        self.assertLess(self.s("Terra Obscura Vol. 1 003.cbr"), plain)
        self.assertGreater(self.s("Terra Obscura 003.cbr", sources=5, slots=2), plain)

    def test_query_name(self):
        self.assertEqual(query_name("The Dark Knight: Strikes Again!"), "Dark Knight Strikes Again")


if __name__ == "__main__":
    unittest.main()
