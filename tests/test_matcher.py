import unittest

from matcher import normalise_series, normalise_issue, parse_filename, score, query_name, pick_points, is_trade


class TestIsDigital(unittest.TestCase):
    def test_is_digital(self):
        import matcher
        self.assertTrue(matcher.is_digital("Batman 402 (1986) (digital) (Marika-Empire).cbz"))
        self.assertTrue(matcher.is_digital("Batman 686 (2009) (2 covers) (digital-Empire).cbr"))
        self.assertFalse(matcher.is_digital("Batman 293 (1977) (hybrid) (Marika-Empire).cbz"))
        self.assertFalse(matcher.is_digital("Batman 450 (1990) (c2c) (Scanner).cbr"))
        self.assertFalse(matcher.is_digital("Batman 450 (1990).cbr"))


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

    def test_trailing_yyyymm_date_is_not_the_issue(self):
        for name in ("Buckaroo Banzai - Return Of The Screw 003 - 200611.cbr",
                     "Buckaroo Banzai - Return Of The Screw 003 - 20061105.cbr"):
            with self.subTest(name=name):
                p = parse_filename(name)
                self.assertEqual((p.series, p.issue, p.year), ("Buckaroo Banzai - Return Of The Screw", "3", 2006))

    def test_bracketed_year_month_dates(self):
        # "Superman (2002-02) 177" is Superman (1987) #177, not Superman (1939) #177 from 1965
        for name, year in (("Superman (2002-02) 177 (hybrid) (DreamGirl-Novus-HD).cbz", 2002),
                           ("Superman 177 (2002.02).cbz", 2002),
                           ("Superman 177 (2002-02-15).cbz", 2002),
                           ("Superman 177 (February 2002).cbz", 2002),
                           ("Superman 177 (Feb 2002).cbz", 2002)):
            with self.subTest(name=name):
                p = parse_filename(name)
                self.assertEqual((p.series, p.issue, p.year), ("Superman", "177", year))
                self.assertFalse(any("2002" in t for t in p.tags), p.tags)
        p = parse_filename("Superman 177 (Digital 2016) (Zone-Empire).cbz")
        self.assertIn("Digital 2016", p.tags)  # a tag with a year in it is not a date
        self.assertIsNone(score(parse_filename("Superman (2002-02) 177 (hybrid) (DreamGirl-Novus-HD).cbz"),
                                "Superman", "177", 1965, 5, 2))


class TestScore(unittest.TestCase):
    def s(self, name, year=2003, sources=1, slots=0, issue="3"):
        return score(parse_filename(name), "Terra Obscura", issue, year, sources, slots)

    def test_score(self):
        self.assertIsNone(self.s("Top 10 003 (2003).cbr"))
        self.assertIsNone(self.s("Terra Obscura 004 (2003).cbr"))
        plain = self.s("Terra Obscura 003.cbr")
        self.assertGreater(self.s("Terra Obscura 003 (2003).cbr"), plain)
        self.assertIsNone(self.s("Terra Obscura 003 (1987).cbr"))  # another series with the same name and number
        self.assertLess(self.s("Terra Obscura 003 TPB (2004).cbr"), plain)
        self.assertLess(self.s("Terra Obscura Vol. 1 003.cbr"), plain)
        self.assertGreater(self.s("Terra Obscura 003.cbr", sources=5, slots=2), plain)

    def test_wrong_year_is_another_series_even_when_digital_empire(self):
        # Batman (1940) #26 is from 1944: "Batman 026 (2014) (Digital) (Zone-Empire)" is Batman (2011) #26
        batman = lambda n: score(parse_filename(n), "Batman", "26", 1944, 5, 2)
        self.assertIsNone(batman("Batman 026 (2014) (Digital) (Zone-Empire).cbr"))
        self.assertIsNone(batman("Batman 026 (2026) (digital) (Son of Ultron-Empire).cbr"))
        self.assertIsNotNone(batman("Batman 026 (1944).cbz"))
        self.assertIsNotNone(batman("Batman 026 (1945) (Digital) (Bean-Empire).cbz"))  # cover year runs ahead
        self.assertIsNotNone(batman("Batman 026 (1946).cbz"))
        self.assertIsNotNone(batman("Batman 026.cbz"))  # no year to go on

    def test_other_volume_rejected(self):
        # "Superman v2 206" is Superman (1987) #206, not Superman (1939) #206
        sup = lambda n, vol: score(parse_filename(n), "Superman", "206", 1968, 5, 2, vol)
        self.assertEqual(parse_filename("Superman v2 206.cbr").volume, 2)
        self.assertIsNone(sup("Superman v2 206.cbr", 1))
        self.assertIsNone(sup("Superman Vol. 2 #206 (c2c).cbr", 1))
        self.assertIsNotNone(sup("Superman v1 206 [DC] (Jun 1968) c2c.cbr", 1))
        self.assertIsNotNone(sup("Superman 206 (1968).cbr", 1))  # no volume in the name
        self.assertIsNotNone(sup("Superman v2 206.cbr", None))  # series' volume unknown
        self.assertIsNone(score(parse_filename("Batman v2 026.cbr"), "Batman", "26", 2016, 1, 0, 3))
        # "V1939" is the series' start year, not a volume
        p = parse_filename("Superman V1939 206 (June, 1968).cbr")
        self.assertIsNone(p.volume)
        self.assertIsNotNone(sup("Superman V1939 206 (June, 1968).cbr", 1))

    def test_matching_year_overrides_volume_marker(self):
        # sharers call The Sensational She-Hulk (1989) "She-Hulk V2"; Mylar has it as a first run
        hulk = lambda n: score(parse_filename(n), "The Sensational She-Hulk", "9", 1989, 1, 0, 1)
        self.assertIsNotNone(hulk("Sensational She-Hulk V2 #009 (1989).cbz"))
        self.assertIsNotNone(hulk("Sensational She-Hulk V2 #009 (Jan 1990).cbz"))
        self.assertIsNone(hulk("Sensational She-Hulk V2 #009.cbz"))  # no year to vouch for it

    def test_digital_preferred_over_better_seeded_scan(self):
        digital = self.s("Terra Obscura 003 (2003) (digital) (Minutemen-Faessla).cbz", sources=1)
        scan = self.s("Terra Obscura 003 (2003) (c2c) (Zone).cbr", sources=10)
        self.assertGreater(digital, scan)
        self.assertGreater(self.s("Terra Obscura 003 (2003) (Digital-HD) (Monafekk).cbz", sources=1), scan)

    def test_empire_preferred_among_digital(self):
        empire = self.s("Terra Obscura 003 (2003) (digital) (Son of Ultron-Empire).cbr", sources=1)
        self.assertGreater(empire, self.s("Terra Obscura 003 (2003) (digital) (Minutemen-Faessla).cbz", sources=10))
        self.assertGreater(empire, self.s("Terra Obscura 003 (2003) (digital) (Glorith-HD).cbz", sources=10))
        combined = self.s("Terra Obscura 003 (2003) (digital-Empire).cbz", sources=1)
        self.assertEqual(combined, empire)

    def test_digital_empire_trade_still_below_plain_issue(self):
        self.assertLess(self.s("Terra Obscura 003 TPB (2004) (digital-Empire).cbr", sources=10, slots=5),
                        self.s("Terra Obscura 003.cbr", sources=1))

    def test_pick_points(self):
        w = dict(digital=10, empire=7)
        pp = lambda n: pick_points(parse_filename(n), w)
        self.assertEqual(pp("Terra Obscura 003 (2003) (c2c) (Zone).cbr"), 0)
        self.assertEqual(pp("Terra Obscura 003 (2003) (digital) (Minutemen-Faessla).cbz"), 10)
        self.assertEqual(pp("Terra Obscura 003 (2003) (Son of Ultron-Empire).cbz"), 7)
        self.assertEqual(pp("Terra Obscura 003 (2003) (digital-Empire).cbz"), 17)

    def test_is_trade(self):
        self.assertTrue(is_trade("Terra Obscura Vol. 1 TPB (2004).cbr"))
        self.assertFalse(is_trade("Terra Obscura 003 (2003).cbr"))

    def test_query_name(self):
        self.assertEqual(query_name("The Dark Knight: Strikes Again!"), "Dark Knight Strikes Again")


if __name__ == "__main__":
    unittest.main()
