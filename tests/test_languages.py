"""Which languages are wanted: Settings, Languages, and a series' own."""
import unittest

import languages
import library_index as li
import matcher
from search_job import JobRunner


def issue(language=None, **kw):
    return dict(dict(series="Batman", number="12", year=2020, format="issues", language=language), **kw)


GER, FRE, PLAIN = "Batman 012 (2020) (GER) (digital).cbz", "Batman 012 (2020) (FR) (digital).cbz", "Batman 012 (2020) (digital).cbz"


class LanguageCase(unittest.TestCase):
    def setUp(self):
        self.saved = None
        languages.use(lambda: self.saved)
        self.addCleanup(languages.use, None)

    def takes(self, name, iss):
        return matcher.judge(name, iss, 1, 1)[0] is not None


class TestTags(unittest.TestCase):
    def test_short_codes_and_publishers(self):
        for name, want in (("[GER] Something 01 (2020) (Splitter) (digital).cbr", "German"), ("X 01 (2020) (Splitter).cbr", "German"),
                           ("X 01 (FR).cbz", "French"), ("X 01 (Dutch).cbz", "Dutch"), ("X 01 (NL).cbz", "Dutch"), ("X 01 (Polish).cbz", "Polish"),
                           ("X 01 (Novaro).cbr", "Spanish"), ("X 01 (Ebal).cbr", "Portuguese"), ("X 01 (English).cbz", "English"),
                           ("X 01 (2020) (digital).cbz", None), ("Splitter 01 (2020).cbz", None)):
            self.assertEqual(matcher.language_of(name), want, name)
        self.assertIsNone(matcher.foreign_edition("X 01 (English).cbz"))
        self.assertIsNone(matcher.foreign_edition("X 01 (2020) (digital) (Son of Ultron-Empire).cbz"))


class TestWanted(LanguageCase):
    def test_english_unless_said_otherwise(self):
        self.assertEqual([self.takes(n, issue()) for n in (GER, FRE, PLAIN)], [False, False, True])
        self.saved = ["English", "German"]
        self.assertEqual([self.takes(n, issue()) for n in (GER, FRE, PLAIN)], [True, False, True])
        self.saved = ["German"]  # a file with no language on it counts as English
        self.assertEqual([self.takes(n, issue()) for n in (GER, FRE, PLAIN)], [True, False, False])

    def test_a_series_own_language(self):  # its files may well not say so
        self.assertEqual([self.takes(n, issue("French")) for n in (GER, FRE, PLAIN)], [False, True, True])
        self.assertFalse(self.takes("Batman 012 (2020) (English).cbz", issue("French")))

    def test_packs_too(self):
        pack = "Batman 001-020 (2020) (GER).cbz"
        self.assertIsNone(matcher.pack_covers(pack, issue()))
        self.assertIsNone(matcher.bundle_covers(pack, issue())[0])
        self.assertIsNotNone(matcher.bundle_covers(pack, issue("German"))[0])

    def test_settings_that_make_no_sense(self):
        for bad in (None, "German", [], ["Klingon"], 3):
            self.saved = bad
            self.assertEqual(languages.wanted(), ("English",))
        self.assertEqual(languages.checked(["German", "English", "German"]), ["English", "German"])
        for bad in ([], ["Klingon"], "German", [1], None):
            with self.assertRaises(ValueError):
                languages.checked(bad)


class TestPick(LanguageCase):
    def best(self, iss, *names):
        rows = [dict(name=n, size=9 - k, score=99 - k, pick=9 - k, off=0, trade=False, variant=None, second=languages.second(n, iss)) for k, n in enumerate(names)]
        JobRunner._mark_pick(rows)
        return next(r["name"] for r in rows if r["best"])

    def test_the_first_choice_wins_over_a_better_file(self):
        self.saved = ["English", "German"]
        self.assertEqual(self.best(issue(), GER, PLAIN), PLAIN)
        self.assertEqual(self.best(issue(), GER), GER)
        self.assertEqual(self.best(issue("German"), PLAIN, GER), GER)


class TestLibrary(LanguageCase):
    def match(self, name, language=None):
        idx = li.SeriesIndex.build([("A", "Batman", None, "issues", language)], [("A", "a12", 0, "12", "2020-01-01", None, None)], {})
        return li.match_in_series(name, "A", idx)[1]

    def test_a_wanted_language_matches(self):
        self.assertIsNone(self.match(GER))
        self.assertEqual((self.match(GER, "German"), self.match(PLAIN, "German")), ("a12", "a12"))
        self.saved = ["English", "German"]
        self.assertEqual(self.match(GER), "a12")
        self.saved = ["German"]  # what's already here, with no language on it, stays the issue
        self.assertEqual(self.match(PLAIN), "a12")
