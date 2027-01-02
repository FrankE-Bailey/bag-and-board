import unittest

import matcher
from matcher import bundle_covers, one_story, pack_covers, foreign_edition, judge, normalise_series, normalise_issue, parse_filename, score, query_name, pick_points, is_trade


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


class TestOtherNames(unittest.TestCase):
    ISS = dict(series="Miles Morales: Spider-Man", number="4", year=2022, format="issues", count=20)

    def test_any_of_a_series_names_matches(self):
        import matcher
        name = "Spider-Man - Miles 004 (2022) (digital).cbz"
        self.assertIsNone(matcher.judge(name, self.ISS, 1, 1)[0])
        iss = dict(self.ISS, aliases=["Spider-Man: Miles"])
        self.assertIsNotNone(matcher.judge(name, iss, 1, 1)[0])
        self.assertIsNotNone(matcher.judge("Miles Morales - Spider-Man 004 (2022).cbz", iss, 1, 1)[0])
        self.assertIsNone(matcher.judge("Spider-Man - Miles 005 (2022).cbz", iss, 1, 1)[0])
        self.assertIsNone(matcher.judge("Spider-Man - Miles 004 (2012).cbz", iss, 1, 1)[0])


class TestSameNamedSeries(unittest.TestCase):
    """Two series called Harley Quinn: #22 came out in 2015-16 in one, and in 2017 in the other."""
    NEW = dict(series="Harley Quinn", number="22", year=2017, format="issues", count=75, years=[2017], rivals=[2015, 2016])
    OLD = dict(series="Harley Quinn", number="22", year=2016, format="issues", count=31, years=[2015, 2016], rivals=[2017])

    def fits(self, name, iss):
        import matcher
        return matcher.judge(name, iss, 1, 1)[0] is not None

    def test_the_year_says_whose_it_is(self):
        self.assertTrue(self.fits("Harley Quinn 022 (2016) (Digital-Empire).cbr", dict(self.NEW, rivals=None)))
        self.assertFalse(self.fits("Harley Quinn 022 (2016) (Digital-Empire).cbr", self.NEW))
        self.assertTrue(self.fits("Harley Quinn 022 (2016) (Digital-Empire).cbr", self.OLD))
        self.assertTrue(self.fits("Harley Quinn 022 (2017) (Digital).cbr", self.NEW))
        self.assertFalse(self.fits("Harley Quinn 022 (2017) (Digital).cbr", self.OLD))

    def test_as_near_to_both_or_undated_is_left_to_the_other_rules(self):
        both = dict(self.NEW, years=[2016, 2017], rivals=[2016])
        self.assertTrue(self.fits("Harley Quinn 022 (2016).cbr", both))
        self.assertTrue(self.fits("Harley Quinn 022.cbr", self.NEW))

    def test_years_off(self):
        import matcher
        for name, off in (("Harley Quinn 022 (2016).cbr", 1), ("Harley Quinn 022 (2017).cbr", 0),
                          ("Harley Quinn 022 (2015).cbr", 2), ("Harley Quinn 022.cbr", 1)):
            self.assertEqual(matcher.years_off(name, self.NEW), off, name)
        self.assertEqual(matcher.years_off("Harley Quinn 022 (2015).cbr", dict(series="Harley Quinn", number="22", year=2015)), 0)


class TestBundleCovers(unittest.TestCase):
    def covers(self, name, number="3", **kw):
        import matcher
        return matcher.bundle_covers(name, dict(dict(series="Saga", number=number, year=2012, format="issues", count=60), **kw))[1]

    def test_a_file_named_for_a_range_holds_its_issues(self):
        self.assertEqual(self.covers("Saga 001-004 (2012) (digital).cbz"), (1, 4))
        self.assertEqual(self.covers("Saga 001-004 (2012).cbr", "4"), (1, 4))
        self.assertIsNone(self.covers("Saga 001-004 (2012).cbz", "5"))
        self.assertIsNone(self.covers("Paper Girls 001-004 (2012).cbz"))

    def test_what_is_not_one_book_of_issues(self):
        self.assertIsNone(self.covers("Saga 001-004 (2012)"))  # a Usenet title: could be four files
        self.assertIsNone(self.covers("Saga 003 (2012).cbz"))
        self.assertIsNone(self.covers("Saga TPB 001-004 (2012).cbz"))
        self.assertIsNone(self.covers("Saga 001-004 (2012).cbz", annual=True))


class TestLetteredNumbers(unittest.TestCase):
    """Marvel's event issues: "10AI" is an issue of its own, beside #10."""
    ISSUE = dict(series="Age of Ultron", number="10AI", year=2013)

    def pts(self, name, **kw):
        return matcher.judge(name, dict(self.ISSUE, **kw), 1, 1)[0]

    def test_found_however_it_is_written(self):
        whole = self.pts("Age of Ultron 010AI (2013) (Digital) (Shadowcat-Empire).cbz")
        self.assertIsNotNone(whole)
        self.assertIsNotNone(self.pts("Age of Ultron #10AI (2013) (digital-HD) (Shadowcat-Empire).cbz"))
        # the last bracket is missing: it still counts as an Empire release
        self.assertEqual(self.pts("Age of Ultron 010AI (2013) (Digital) (Shadowcat-Empire.cbz"), whole)

    def test_it_isnt_the_plain_number(self):
        self.assertIsNone(self.pts("Age of Ultron 010 (2013) (Digital).cbz"))
        self.assertIsNone(self.pts("Age of Ultron 010AI (2013) (Digital).cbz", number="10"))

    def test_other_letters_after_a_number_are_words(self):
        for name, number in (("Batman 005 2nd printing (2012).cbz", "5"), ("Batman 005 100pgs (2012).cbz", "5"),
                             ("Batman 3D (1990).cbz", None)):
            self.assertEqual(matcher.parse_filename(name).issue, number, name)


if __name__ == "__main__":
    unittest.main()


class TestEpisodeNumbers(unittest.TestCase):
    """A number introduced by "Episode" or "Ep." is the issue number, and the word isn't part of the series' name."""

    def j(self, name, series="Return to Aldebaran", number="2", year=2020):
        return judge(name, dict(series=series, number=number, year=year, format="issues", count=3), 1, 0)[0]

    def test_the_aldebaran_files_match(self):
        two = "Return to Aldebaran - Episode 02 (2020) (digital) (Mr Norrell-Empire).cbr"
        one = "Return to Aldebaran, Episode 1 (2019) (digital) (widget-DCP).cbr"
        self.assertIsNotNone(self.j(two))
        self.assertIsNotNone(self.j(one, number="1", year=2019))
        self.assertIsNone(self.j(two, number="1", year=2019))
        self.assertEqual(self.j(two), self.j(two.replace(" - Episode", "")))

    def test_other_spellings_match(self):
        for how in ("Episode 2", "episode 02", "- Episode #2", "Ep. 2", "Ep 2", "- Ep.02", "- Episode 2 of 3", "v1 - Episode 2"):
            self.assertIsNotNone(self.j("Return to Aldebaran %s (2020).cbr" % how), how)
        self.assertIsNotNone(self.j("Return.to.Aldebaran.-.Episode.02.2020.cbr"))

    def test_a_series_really_called_episode_still_matches(self):
        for name in ("The Lost Episode 002 (2020).cbr", "The Lost - Episode 002 (2020).cbr"):
            self.assertIsNotNone(self.j(name, series="The Lost Episode"), name)

    def test_star_wars_episode_one_keeps_its_name_and_number(self):
        for name in ("Star Wars Episode I - The Phantom Menace 001 (1999).cbr", "Star Wars - Episode I 001 (1999).cbr",
                     "Star Wars - Episode 1 - The Phantom Menace (1999).cbr", "Star Wars Episode 1 The Phantom Menace (1999).cbr",
                     "Star.Wars.-.Episode.1.-.The.Phantom.Menace.1999.cbr"):
            self.assertIsNone(self.j(name, series="Star Wars", number="1", year=1998), name)
        self.assertIsNotNone(self.j("Star Wars Episode I - The Phantom Menace 001 (1999).cbr",
                                    series="Star Wars: Episode I - The Phantom Menace", number="1", year=1999))
        for series, name in (("Star Wars: Episode I", "Star Wars - Episode I 002 (1999).cbr"),
                             ("Star Wars: Episode 1", "Star Wars - Episode 1 002 (1999).cbr")):
            self.assertIsNotNone(self.j(name, series=series, year=1999), name)
            self.assertIsNone(self.j(name, series=series, number="1", year=1999), name)

    def test_a_run_volume_is_still_read(self):
        for name, volume in (("Series v2 - Episode 3.cbr", 2), ("Series v2 Episode 3.cbr", 2), ("Series v0 003.cbr", 0)):
            self.assertEqual(parse_filename(name).volume, volume, name)

    def test_a_french_volume_number_agreeing_with_the_episode(self):
        # "T04" (tome 4) is the same number again, and the year is the French album's, years before the English one
        for name in ("Namibia T04 - Episode 4 [2013] [L169-A].cbr", "Namibia - T04 - Episode 4 (2013).cbr",
                     "Namibia T04 Episode 04 (2017).cbr", "Namibia T04 - Episode 4.cbr"):
            self.assertEqual(parse_filename(name).series, "Namibia", name)
            self.assertIsNotNone(self.j(name, series="Namibia", number="4", year=2017), name)
            self.assertIsNone(self.j(name, series="Namibia", number="5", year=2017), name)
        self.assertIsNotNone(self.j("Namibia T01 - Episode 1 [2010] [L169-A].cbr", series="Namibia", number="1", year=2015))

    def test_the_year_still_counts_for_every_other_name(self):
        for name in ("Namibia - Episode 4 (2013).cbr", "Namibia 004 (2013).cbr",
                     "Namibia T03 - Episode 4 (2017).cbr",  # the two numbers disagree
                     "Namibia T04 - Episode 4 (2021).cbr",  # the French album never comes years later
                     "Namibia T04 - Episode 4 (1985).cbr"):
            self.assertIsNone(self.j(name, series="Namibia", number="4", year=2017), name)

    def test_only_the_whole_word_counts(self):
        self.assertIsNone(self.j("Return to Aldebaran Step 2 (2020).cbr"))
        self.assertIsNone(self.j("Return to Aldebaran - Part 2 (2020).cbr"))
        self.assertEqual(parse_filename("Episode 2 (2020).cbr").series, "Episode")

    def test_the_series_read_from_a_name(self):
        # set off by a dash or comma the word is never the name's own; without one it may be, so it's kept
        for name, series in (("Return to Aldebaran - Episode 02 (2020).cbr", "Return to Aldebaran"),
                             ("Return to Aldebaran, Episode 1 (2019).cbr", "Return to Aldebaran"),
                             ("The Lost Episode 002 (2020).cbr", "The Lost Episode")):
            self.assertEqual(parse_filename(name).series, series)


class TestTrades(unittest.TestCase):
    """Collected editions, one-shots and inverted names (matcher.judge)."""
    LOST = dict(series="The Unbelievable Gwenpool: Lost In The Plot", number="1", year=2018, format="trade", count=1)
    TWD5 = dict(series="The Walking Dead", number="5", year=2006, format="trade", count=32)

    def j(self, name, issue, sources=0, free=0):
        import matcher
        return matcher.judge(name, issue, sources, free)

    def test_gwenpool_trades_match_with_volume(self):
        names = ["Gwenpool, The Unbelievable Vol. 05 - Lost In The Plot (2018) (digital) (Minutemen-Thoth).cbz",
                 "Gwenpool, The Unbelievable v05 - Lost In The Plot (2018) (Digital) (Kileko-Empire).cbr",
                 "The Unbelievable Gwenpool Vol. 05 - Lost In The Plot (2018) (digital) (Minutemen-Thoth).cbz"]
        got = [self.j(n, self.LOST) for n in names]
        for s, vol in got:
            self.assertIsNotNone(s)
            self.assertEqual(vol, 5)
        self.assertEqual(max(range(3), key=lambda k: got[k][0]), 1)  # the Empire one

    def test_single_issue_is_not_the_trade(self):
        self.assertEqual(self.j("001 The Unbelievable Gwenpool 024.cbr", self.LOST), (None, None))
        self.assertEqual(self.j("The Unbelievable Gwenpool 024 (2018).cbr", self.LOST), (None, None))

    def test_numbered_run(self):
        marked, _ = self.j("The Walking Dead Vol. 05 (2006).cbz", self.TWD5)
        bare, _ = self.j("The Walking Dead 005 (2006).cbr", self.TWD5)
        import matcher
        self.assertEqual(marked - bare, matcher.TRADE_MARKER_BONUS)
        self.assertIsNotNone(self.j("The Walking Dead Vol. 05 - The Best Defense (2006).cbz", self.TWD5)[0])
        self.assertIsNotNone(self.j("The Walking Dead TPB 5 (2006).cbz", self.TWD5)[0])
        self.assertIsNone(self.j("The Walking Dead Vol. 06 (2006).cbz", self.TWD5)[0])

    def test_single_two_years_older_is_not_the_trade(self):  # Review Focus 4
        self.assertIsNone(self.j("The Walking Dead 005 (2004).cbr", self.TWD5)[0])
        self.assertIsNone(self.j("The Walking Dead 005.cbr", self.TWD5)[0])  # no year: can't tell

    def test_a_later_series_is_not_the_trade(self):
        # Star Trek (2023)'s Vol. 5 is dated 2025; "Star Trek (2026) 005" is an issue of the series begun in 2026
        st5 = dict(series="Star Trek", number="5", year=2025, format="trade", count=5)
        self.assertIsNone(self.j("Star Trek (2026) 005 (2026) (digital) (The Seeker-Empire).cbr", st5)[0])
        self.assertIsNone(self.j("Star Trek 005 (2023) (digital) (The Seeker-Empire).cbr", st5)[0])
        self.assertIsNotNone(self.j("Star Trek v05 - When the Walls Fell (2025) (digital) (The Seeker-Empire).cbr", st5)[0])

    def test_a_later_series_is_not_the_issue(self):
        st3 = dict(series="Star Trek", number="3", year=2024, format="issues", volume=None)
        self.assertIsNone(self.j("Star Trek (2026) 003 (2026) (digital) (The Seeker-Empire).cbr", st3)[0])
        self.assertIsNotNone(self.j("Star Trek (2024) 003 (2024) (digital).cbr", st3)[0])
        # a series begun in a January is often sold the December before: one year's grace
        jan = dict(series="Star Trek", number="1", year=2025, format="issues", volume=None)
        self.assertIsNotNone(self.j("Star Trek (2026) 001 (2026) (digital).cbr", jan)[0])

    def test_mislabelled_run_still_matches_its_issues(self):  # Review Focus 1
        nm = dict(series="The New Mutants", number="5", year=1983, format="trade", count=107)
        self.assertIsNotNone(self.j("The New Mutants 005 (1983).cbr", nm)[0])

    def test_subtitle_alone_needs_the_year(self):  # Review Focus 2
        org = dict(series="The Expanse: Origins", number="1", year=2018, format="trade", count=1)
        self.assertIsNotNone(self.j("Origins (2018).cbz", org)[0])
        self.assertIsNone(self.j("Origins 001 (2011).cbz", org)[0])
        self.assertIsNone(self.j("Origins (2011).cbz", org)[0])

    def test_oneshot(self):
        bwl = dict(series="Dark Nights: The Batman Who Laughs", number="1", year=2019, format="oneshot", count=1)
        self.assertIsNotNone(self.j("Dark Nights - The Batman Who Laughs (2019) (digital).cbz", bwl)[0])
        self.assertIsNotNone(self.j("Dark Nights - The Batman Who Laughs 001 (2019) (digital).cbz", bwl)[0])
        self.assertIsNone(self.j("Dark Nights - The Batman Who Laughs 002 (2019).cbz", bwl)[0])

    def test_issues_series_unchanged_except_uninversion(self):
        g = dict(series="The Unbelievable Gwenpool", number="24", year=2017, format="issues", volume=None)
        self.assertIsNotNone(self.j("Gwenpool, The Unbelievable 024 (2017).cbr", g)[0])
        single, _ = self.j("The Unbelievable Gwenpool 024 (2017) (Scanner).cbr", g)
        tpb, _ = self.j("The Unbelievable Gwenpool 024 (2017) (TPB).cbr", g)
        import matcher
        self.assertEqual(single - tpb, matcher.TRADE_PENALTY)

    def test_uninvert(self):
        import matcher
        self.assertEqual(matcher.uninvert("Gwenpool, The Unbelievable"), "The Unbelievable Gwenpool")
        self.assertEqual(matcher.uninvert("Gwenpool, The Unbelievable: Head of M.O.D.O.K."),
                         "The Unbelievable Gwenpool: Head of M.O.D.O.K.")
        self.assertEqual(matcher.uninvert("Tale, A Grim"), "A Grim Tale")
        self.assertEqual(matcher.uninvert("Batman, Inc."), "Batman, Inc.")


class TestTrailingArticle(unittest.TestCase):
    def test_article_at_the_end(self):
        import matcher
        self.assertEqual(matcher.uninvert("Walking Dead, The"), "The Walking Dead")
        self.assertEqual(matcher.uninvert("Unbelievable Gwenpool, The: Lost In The Plot"),
                         "The Unbelievable Gwenpool: Lost In The Plot")
        self.assertEqual(matcher.uninvert("Batman, Inc."), "Batman, Inc.")


class TestOneBookRejectsSingles(unittest.TestCase):
    """Final review, critical: a one-book trade never takes its own miniseries' single issues."""
    def j(self, name, **kw):
        import matcher
        return matcher.judge(name, dict(dict(number="1", year=2019, format="hc", count=1), **kw), 1, 0)

    def test_bare_numbers_are_issues(self):
        damned = dict(series="Batman: Damned")
        self.assertIsNone(self.j("Batman - Damned 001 (2018) (digital) (Zone-Empire).cbr", **damned)[0])
        self.assertIsNotNone(self.j("Batman - Damned (2019).cbz", **damned)[0])
        self.assertIsNone(self.j("Watchmen 007 (1987).cbr", series="Watchmen", year=1987, format="gn")[0])
        self.assertIsNotNone(self.j("Watchmen (1987).cbr", series="Watchmen", year=1987, format="gn")[0])
        self.assertIsNone(self.j("The Expanse - Origins 004 (2017).cbr", series="The Expanse: Origins", year=2018)[0])

    def test_no_subtitle_takes_only_volume_one(self):
        saga = dict(series="Saga", year=2012, format="trade")
        self.assertIsNone(self.j("Saga Vol. 02 (2013).cbz", **saga)[0])
        self.assertEqual(self.j("Saga Vol. 01 (2012).cbz", **saga)[1], 1)
        self.assertIsNotNone(self.j("Saga (2012) (digital).cbz", **saga)[0])

    def test_marked_volumes_still_fine_with_a_subtitle(self):
        self.assertEqual(self.j("Gwenpool, The Unbelievable v05 - Lost In The Plot (2018) (Digital) (Kileko-Empire).cbr",
                                series="The Unbelievable Gwenpool: Lost In The Plot", year=2018, format="trade")[1], 5)


class TestTradeNameShapes(unittest.TestCase):
    """Final review: dotted names, and a run volume before an issue number."""
    NM = dict(series="The New Mutants", number="5", year=1983, format="trade", count=107)
    TWD = dict(series="The Walking Dead", number="5", year=2006, format="trade", count=32)

    def j(self, name, issue):
        import matcher
        return matcher.judge(name, issue, 1, 0)[0]

    def test_dotted(self):
        self.assertIsNotNone(self.j("The.New.Mutants.005.1983.cbr", self.NM))
        self.assertIsNotNone(self.j("The.Walking.Dead.Vol.05.2006.cbz", self.TWD))
        self.assertIsNone(self.j("The.Walking.Dead.Vol.06.2007.cbz", self.TWD))

    def test_run_volume_then_issue(self):
        self.assertIsNotNone(self.j("The New Mutants v1 005 (1983).cbr", self.NM))
        self.assertIsNone(self.j("The New Mutants v1 006 (1983).cbr", self.NM))


class TestCommaTitles(unittest.TestCase):
    """Final review: a real title with ", the" still matches its plain spelling."""
    def test_sabrina(self):
        import matcher
        p = matcher.parse_filename("Sabrina the Teenage Witch 001 (1971).cbr")
        self.assertIsNotNone(matcher.score(p, "Sabrina, the Teenage Witch", "1", 1971, 1, 0))
        q = matcher.parse_filename("Gwenpool, The Unbelievable 024 (2017).cbr")
        self.assertIsNotNone(matcher.score(q, "The Unbelievable Gwenpool", "24", 2017, 1, 0))

class TestPacks(unittest.TestCase):
    """GetComics packs: one file or post covering a range of issues."""
    def test_parse_pack_file_and_title(self):
        import matcher
        p = matcher.parse_pack("Batman - Dark Detective 001-006 (2005) (digital) (Marika-Empire).zip")
        self.assertEqual((p.series, p.first, p.last, p.year), ("Batman - Dark Detective", 1, 6, 2005))
        self.assertIn("digital", p.tags)
        t = matcher.parse_pack("Batman \u2013 Dark Detective #1 \u2013 6 (2005)")
        self.assertEqual((t.series, t.first, t.last, t.year), ("Batman - Dark Detective", 1, 6, 2005))
        self.assertEqual(matcher.parse_pack("X-Men 1-12 (1991).cbz").last, 12)

    def test_not_packs(self):
        import matcher
        for name in ("Batman 028 (2017).cbr", "Batman #28 (2017)", "Spider-Man 2099 001 (1992).cbz",
                     "Batman 006-001 (2005).zip", "Batman 1-500 (1940).zip", "Batman - Dark Detective (2005)"):
            self.assertIsNone(matcher.parse_pack(name), name)

    def test_pack_covers(self):
        import matcher
        name = "Batman - Dark Detective 001-006 (2005) (digital) (Marika-Empire).zip"
        want = {"series": "Batman: Dark Detective", "number": "3", "year": 2005, "format": "issues"}
        self.assertIsNotNone(matcher.pack_covers(name, want))
        self.assertIsNone(matcher.pack_covers(name, dict(want, number="7")))
        self.assertIsNone(matcher.pack_covers(name, dict(want, number="3.1")))
        self.assertIsNone(matcher.pack_covers(name, dict(want, series="Batman")))
        self.assertIsNone(matcher.pack_covers(name, dict(want, year=2012)))
        self.assertIsNone(matcher.pack_covers(name, dict(want, format="trade")))
        # a long run spans years: a 2008 issue of a 1-50 pack from 2005 is in it
        self.assertIsNotNone(matcher.pack_covers("Foo 001-050 (2005).zip",
                                                 {"series": "Foo", "number": "40", "year": 2008}))

    def test_as_comic(self):
        import matcher
        self.assertEqual(matcher.as_comic("X 001 (2020).zip"), "X 001 (2020).cbz")
        self.assertEqual(matcher.as_comic("X 001 (2020).cbr"), "X 001 (2020).cbr")
        # a Usenet release title has no file name: read it as a comic
        self.assertEqual(matcher.as_comic("Batman 402 (1986) (digital)"), "Batman 402 (1986) (digital).cbz")
        self.assertEqual(matcher.as_comic("Batman 1.5 (2020)"), "Batman 1.5 (2020).cbz")


class TestOneIssueVolumeIsABook(unittest.TestCase):
    """A one-issue ComicVine volume kept as single issues ("Supergirl: Bizarrogirl" #1) is usually a collected
    book: its release is named like one ("Supergirl v09 - Bizarrogirl"), with no issue number to match."""
    def j(self, name, **kw):
        import matcher
        return matcher.judge(name, dict(dict(series="Supergirl: Bizarrogirl", number="1", year=2011, format="issues",
                                              count=1, annual=False), **kw), 1, 0)

    def test_the_book_matches(self):
        self.assertIsNotNone(self.j("Supergirl v09 - Bizarrogirl (2011) (Digital) (Zone-Empire).cbr")[0])
        self.assertIsNotNone(self.j("Supergirl - Bizarrogirl (2011).cbz")[0])
        self.assertIsNone(self.j("Supergirl v09 - Bizarrogirl (2011) (Digital) (Zone-Empire).cbr")[1])  # named as #1

    def test_still_single_issues_first(self):
        self.assertIsNotNone(self.j("Supergirl - Bizarrogirl 001 (2011).cbr")[0])

    def test_not_for_runs_other_numbers_years_or_names(self):
        book = "Supergirl v09 - Bizarrogirl (2011) (Digital) (Zone-Empire).cbr"
        self.assertIsNone(self.j(book, count=6)[0])
        self.assertIsNone(self.j(book, number="2")[0])
        self.assertIsNone(self.j(book, year=2019)[0])
        self.assertIsNone(self.j(book, annual=True)[0])
        self.assertIsNone(self.j("Supergirl v09 - Who Is Superwoman (2009).cbr")[0])
        self.assertIsNone(self.j("Supergirl - Bizarrogirl 002 (2011).cbr")[0])


class TestVolumeNumberedSeries(unittest.TestCase):
    """A series whose issues are volumes (manga: months apart) is released as "v13": that's its #13."""
    def j(self, name, **kw):
        import matcher
        return matcher.judge(name, dict(dict(series="Frieren: Beyond Journey's End", number="13", year=2025,
                                              format="issues", count=14, annual=False, volumes=True), **kw), 1, 0)

    def test_vnn_is_the_issue(self):
        name = "Frieren - Beyond Journey's End v13 (2025) (Digital) (LuCaZ).cbz"
        self.assertIsNotNone(self.j(name)[0])
        self.assertIsNone(self.j(name, number="12")[0])
        self.assertIsNone(self.j(name, year=2019)[0])
        self.assertIsNotNone(self.j("Frieren - Beyond Journey's End 013 (2025).cbz")[0])

    def test_only_for_volume_series(self):
        self.assertIsNone(self.j("Frieren - Beyond Journey's End v13 (2025) (Digital) (LuCaZ).cbz", volumes=False)[0])
        self.assertIsNone(self.j("Saga v01 (2012).cbz", series="Saga", number="1", year=2012, volumes=False)[0])
        self.assertIsNone(self.j("Frieren - Beyond Journey's End v2 013 (2025).cbz", number="2")[0])


class TestByVolume(unittest.TestCase):
    def test_months_apart(self):
        from catalogue import by_volume
        self.assertTrue(by_volume(["2024-05-01", "2024-09-09", "2025-02-10", "2025-05-13"]))
        self.assertFalse(by_volume(["2020-01-01", "2020-02-01", "2020-03-04", "2020-04-01", "2020-12-01"]))
        self.assertFalse(by_volume(["2024-01-01", "2024-09-01"]))  # too few to tell
        self.assertFalse(by_volume([None, "0000-00-00", "2024-01-01", "2025-01-01"]))


class TestMangaPublisher(unittest.TestCase):
    def test_names(self):
        from catalogue import manga_publisher
        for p in ("Viz", "VIZ Media", "Kodansha Comics USA", "Yen Press", "Seven Seas Entertainment", "Vertical"):
            self.assertTrue(manga_publisher(p), p)
        for p in ("DC Comics", "Dark Horse Comics", "Image", None, "Vertigo", "Vertical Horizon Press X"[:0]):
            self.assertFalse(manga_publisher(p), p)


class TestOneStory(unittest.TestCase):
    """A release of one story from an issue ("(B Story)") is never the issue."""
    BATMAN = {"series": "Batman", "number": "349", "year": 1982, "format": "issues"}

    def test_spotted(self):
        for name, said in (("Batman 349 (1982) (A story only) (digital) (remix) (Marika-Empire).cbz", "A story only"),
                           ("The Peacemaker 01 (B Story) (1967) (digital) (Marika-Empire).cbz", "B Story"),
                           ("Batman 254 (E Story) (1974) (digital) (Marika-Empire).cbz", "E Story"),
                           ("Superman_144_(C_Story)_(1961)_(scan).cbz", "C Story"),
                           ("Batman 349 [B-Story].cbr", "B-Story"), ("Batman 349 (A & B Stories).cbz", "A & B Stories"),
                           ("Batman 349 (Backup Story Only).cbz", "Backup Story Only"), ("Batman 349 (2nd story).cbz", "2nd story"),
                           ("Batman 349 (back-up story).cbz", "back-up story"), ("Batman 349 (story only).cbz", "story only")):
            self.assertEqual(one_story(name), said, name)

    def test_whole_issues_pass(self):
        for name in ("Batman 349 (1982) (digital) (Marika-Empire).cbz", "Toy Story 001 (2009).cbz", "A Story 001 (2012).cbz",
                     "Batman 349 (cover only).cbz", "Batman 349 (Covers only) (Jim Lee Variant).cbz", "Batman 349 (c2c) (no ads).cbz",
                     "Blankets (A Story About Snow) (2003).cbz", "West Side Story (1961).cbz", "Batman (Love Stories) 003.cbz", None, ""):
            self.assertIsNone(one_story(name), name)

    def test_never_the_issue(self):
        self.assertIsNotNone(judge("Batman 349 (1982) (digital).cbz", self.BATMAN, 3, 1)[0])
        self.assertIsNone(judge("Batman 349 (1982) (A story only) (digital).cbz", self.BATMAN, 3, 1)[0])
        self.assertIsNone(judge("Batman 349 (1982) (A story only).cbz", dict(self.BATMAN, format="oneshot", series="Batman 349"), 3, 1)[0])
        self.assertIsNone(pack_covers("Batman 340-350 (1982) (B Stories).zip", self.BATMAN))
        self.assertIsNone(bundle_covers("Batman 340-350 (1982) (B Stories).cbz", self.BATMAN)[0])
        self.assertIsNotNone(pack_covers("Batman 340-350 (1982).zip", self.BATMAN))


class TestForeignEditions(unittest.TestCase):
    def test_spotted_by_publisher_or_language(self):
        for name in ("Batman (Novaro) 0135 (S. Arakaki).cbr", "Batman 135 (Editorial Novaro).cbr",
                     "Batman 012 (Televisa).cbz", "Batman 012 (ECC Ediciones).cbz", "Batman_012_es_.cbr",
                     "Batman 012 (Español).cbz", "Batman 012 (Espanol) (Zone).cbz", "Batman 012 [Spanish].cbr",
                     "Batman 012 (ITA).cbz", "Batman 012 (Italiano).cbz", "Batman 012 (French).cbz",
                     "Batman 012 (Português).cbr", "Batman 012 (PT-BR).cbr", "Batman 012 (Deutsch).cbz",
                     "Batman 012 en Español.cbr", "Batman 012 (Editora Abril).cbr", "Batman 012 (Zinco).cbr"):
            self.assertIsNotNone(foreign_edition(name), name)
        self.assertEqual(foreign_edition("Batman (Novaro) 0135 (S. Arakaki).cbr"), "Novaro")
        self.assertEqual(foreign_edition("Batman 012 (Español).cbz"), "Spanish")

    def test_english_releases_pass(self):
        for name in ("Batman 012 (2012) (Digital) (Zone-Empire).cbz", "Batman 135 (1960) (c2c) (Novus-Scan).cbr",
                     "Spanish Fly 001 (2020).cbz" , "Batman 012 (Webrip) (es-Empire).cbz", "Hulk 001 (Panini).cbz",
                     "Italian Job 001.cbz", "The French Connection 001 (2005).cbr", "Batman Novaro Tribute 001.cbz"):
            self.assertIsNone(foreign_edition(name), name)

    def test_search_skips_them_for_an_english_series(self):
        issue = {"series": "Batman", "number": "135", "year": 1960, "format": "issues"}
        self.assertIsNone(judge("Batman (Novaro) 135 (1960).cbr", issue, 3, 1)[0])
        self.assertIsNotNone(judge("Batman 135 (1960) (c2c).cbr", issue, 3, 1)[0])

    def test_unless_the_series_is_that_edition(self):
        issue = {"series": "Batman (Novaro)", "number": "135", "year": 1962, "format": "issues"}
        self.assertTrue(foreign_edition(issue["series"]))
