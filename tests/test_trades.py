import os
import sqlite3
import tempfile
import unittest

import catalogue
import trades
from tests.paths import P, same_whatever_the_case


class TestParents(unittest.TestCase):
    def test_parent_key_reads_inverted_names(self):
        self.assertEqual(trades.parent_key("Gwenpool, The Unbelievable: Head of M.O.D.O.K."),
                         trades.parent_key("The Unbelievable Gwenpool: Lost In The Plot"))
        self.assertEqual(trades.parent_key("The Unbelievable Gwenpool - Marvel Legacy Primer Pages"), "unbelievable gwenpool")
        self.assertIsNone(trades.parent_key("The Walking Dead"))

    def test_pick_parent_by_era(self):  # Review Focus 3
        trade = dict(comic_id="T", name="Batman: Rebirth Deluxe Edition", year="2017", publisher="DC Comics")
        cands = [dict(comic_id="B40", name="Batman", year="1940", publisher="DC Comics"),
                 dict(comic_id="B16", name="Batman", year="2016", publisher="DC Comics"),
                 dict(comic_id="B18", name="Batman", year="2018", publisher="DC Comics"),   # starts after the trade
                 dict(comic_id="BM", name="Batman", year="2016", publisher="Other Pub"),
                 dict(comic_id="T", name="Batman: Rebirth Deluxe Edition", year="2017", publisher="DC Comics")]
        self.assertEqual(trades.pick_parent(trade, cands), "B16")
        self.assertIsNone(trades.pick_parent(dict(trade, name="Batman Rebirth"), cands))

    def test_trades_under_the_very_name_of_their_series(self):
        run = dict(comic_id="T", name="Something is Killing the Children", year="2020", publisher="Boom! Studios")
        cands = [dict(comic_id="S", name="Something Is Killing the Children", year="2019", publisher="Boom! Studios"), run]
        self.assertEqual(trades.pick_parent(run, cands), "S")
        self.assertIsNone(trades.pick_parent(run, [dict(cands[0], year="2021"), run]))
        # the whole name before the part ahead of the ":"
        book = dict(comic_id="T", name="Vampironica: New Blood", year="2020", publisher="Archie")
        self.assertEqual(trades.pick_parent(book, [dict(comic_id="V", name="Vampironica", year="2018", publisher="Archie"),
                                                   dict(comic_id="N", name="Vampironica: New Blood", year="2019", publisher="Archie"), book]), "N")


class TestFileNames(unittest.TestCase):
    LOST = dict(series="The Unbelievable Gwenpool: Lost In The Plot", number="1", format="trade", count=1)

    def test_numbered_run(self):
        self.assertEqual(trades.file_series(dict(series="The Walking Dead", number="5", format="trade", count=32), None),
                         ("The Walking Dead Vol. 05", ""))

    def test_one_book(self):
        self.assertEqual(trades.file_series(self.LOST, 5), ("The Unbelievable Gwenpool Vol. 05 - Lost In The Plot", ""))
        self.assertEqual(trades.file_series(self.LOST, None), ("The Unbelievable Gwenpool - Lost In The Plot", ""))

    def test_issues_and_oneshots_unchanged(self):
        self.assertEqual(trades.file_series(dict(series="Batman", number="402", format="issues", count=700), None),
                         ("Batman", "402"))
        self.assertEqual(trades.file_series(dict(series="Dark Nights: X", number="1", format="oneshot", count=1), None),
                         ("Dark Nights: X", "1"))


class TestGuess(unittest.TestCase):
    def test_guess_format(self):
        self.assertEqual(trades.guess_format("Batman: Year One", "Collects Batman #404-407.", 1), "trade")
        self.assertEqual(trades.guess_format("The Walking Dead", "Trade paperback collections", 32), "trade")
        self.assertEqual(trades.guess_format("Absolute Sandman", "Oversized hardcover.", 5), "hc")
        self.assertEqual(trades.guess_format("Daredevil HC", None, 1), "hc")
        self.assertEqual(trades.guess_format("Maus", "A graphic novel by Art Spiegelman", 1), "gn")
        self.assertEqual(trades.guess_format("Dark Nights: Metal", None, 1), "oneshot")
        self.assertEqual(trades.guess_format("Batman", None, 700), "issues")
        self.assertEqual(trades.guess_format("Batman", "", 0), "issues")
        self.assertEqual(trades.guess_format("Torch", "Torchwood", 1), "oneshot")  # whole words only

    def test_guess_format_from_how_the_description_starts(self):
        f = lambda about, n=5: trades.volume_format(dict(name="X", deck=" ", issues=n, about=about))
        for about, want in (("Series of trade paperbacks collecting X.", "trade"), ("Trade paperback collecting X #1-4.", "trade"), ("Trade paperback.", "trade"),
                            ("TPB that collects the 2008 X series", "trade"), ("Series of oversized hardcovers collecting X.", "hc"), ("Hardcover collection.", "hc"),
                            ("Hardcover and trade paperback collecting X.", "hc"), ("Series of collected editions. Includes", "trade"),
                            # ordinary series, whose description lists the books that collect them
                            ("Trade Paperbacks #01-05: Blood Calls for Blood", "issues"), ("Collected Editions X TPB Vol. 1 (#1-7)", "issues"),
                            ("Trade Paperback Collections X Volume 1", "issues"), ("Five issue mini-series. Collected in X.", "issues"), (None, "issues")):
            self.assertEqual(f(about), want, about)
        self.assertEqual(f("Four issue series.", 1), "oneshot")

    def test_guess_format_from_volume_issue_names(self):
        # Star Trek (2023): ComicVine's trade run, no word of it in its name or deck, its books "Volume 1: Godshock"
        names = ["Volume 1: Godshock", "Volume Two: The Red Path", "Vol. 3: Glass and Bone", "Volume 4: Pleroma", None]
        self.assertEqual(trades.guess_format("Star Trek", None, 5, names), "trade")
        self.assertEqual(trades.guess_format("Providence", None, 1, ["Volume 1"]), "trade")
        self.assertEqual(trades.guess_format("Batman", None, 3, ["Volume 1: X", "The Court of Owls", None]), "issues")
        self.assertEqual(trades.guess_format("Batman", None, 3, [None, None, None]), "issues")
        self.assertEqual(trades.guess_format("Batman", None, 2, ["Volumes of Blood", "Volume Control"]), "issues")
        self.assertEqual(trades.guess_format("Daredevil HC", None, 2, ["Volume 1", "Volume 2"]), "hc")  # words first

    def test_lookup_filter(self):
        parent = dict(name="The Unbelievable Gwenpool", publisher="Marvel", year="2016", last_year=2018)
        vols = [dict(volume_id="1", name="Unbelievable Gwenpool, The: Lost In The Plot", publisher="Marvel", start_year="2018"),
                dict(volume_id="2", name="The Unbelievable Gwenpool - Head of M.O.D.O.K.", publisher="Marvel", start_year="2017"),
                dict(volume_id="3", name="The Unbelievable Gwenpool: Other", publisher="Elsewhere", start_year="2017"),
                dict(volume_id="4", name="The Unbelievable Gwenpool: Much Later", publisher="Marvel", start_year="2025"),
                dict(volume_id="5", name="The Unbelievable Gwenpool", publisher="Marvel", start_year="2016"),
                dict(volume_id="6", name="The Unbelievable Gwenpoolish: X", publisher="Marvel", start_year="2017")]
        self.assertEqual([v["volume_id"] for v in trades.lookup_filter(parent, vols)], ["1", "2"])
        named_the_same = [dict(vols[4], volume_id="7", about="Series of trade paperbacks."), dict(vols[4], volume_id="8", about="Series of trade paperbacks.")]
        self.assertEqual([v["volume_id"] for v in trades.lookup_filter(dict(parent, comic_id="8"), vols + named_the_same)], ["1", "2", "7"])


class TestColons(unittest.TestCase):
    def test_colons_become_dashes(self):
        self.assertEqual(trades.file_series(dict(series="Batman: Detective Comics", number="5", format="trade", count=9), None),
                         ("Batman - Detective Comics Vol. 05", ""))
        self.assertEqual(trades.file_series(dict(series="Star Wars: Doctor Aphra: Unspeakable", number="1", format="trade",
                                                 count=1), 2), ("Star Wars Vol. 02 - Doctor Aphra - Unspeakable", ""))


class StubCV:
    api_key = "k"

    def volume(self, vid, priority="user"):
        return dict(volume_id=vid, name="Providence", start_year="2015", publisher="Avatar Press", issues=1,
                    cover_url=None, deck=None)

    def volume_issues(self, vid, priority="user"):
        return [{"issue_id": "i1", "number": "1", "cover_date": "2015-05-01", "store_date": None,
                 "cover_url": None, "name": None}]


class TestAddFromCv(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cat = catalogue.Catalogue(os.path.join(self.tmp.name, "app.db"))

    def tearDown(self):
        self.tmp.cleanup()

    def test_add_into_the_naming_rule_folder(self):
        trades.add_from_cv(StubCV(), self.cat, (P(r"q:\L"),), "64988")
        self.assertIn("Providence", self.cat.series_detail("64988")["location"])

    def test_add_into_a_given_folder(self):
        given = P(r"q:\L\Avatar Press\Providence\V2015")
        msg = trades.add_from_cv(StubCV(), self.cat, (P(r"q:\L"),), "64988", folder=given)
        self.assertEqual(self.cat.series_detail("64988")["location"], given)
        self.assertIn(os.path.join("Avatar Press", "Providence", "V2015"), msg)

    def wants(self, want):
        class Running(StubCV):
            def volume_issues(self, vid, priority="user"):
                return [{"issue_id": "i%d" % n, "number": str(n), "cover_date": cover, "store_date": store, "cover_url": None,
                         "name": None} for n, cover, store in ((1, "2026-10-01", None), (2, "2027-02-01", "2026-12-30"),
                                                               (3, "2027-03-01", "2026-12-31"), (4, "2027-04-01", None), (5, None, None))]
        msg = trades.add_from_cv(Running(), self.cat, (P(r"q:\L"),), "64988", want=want, today="2026-12-31")
        c = sqlite3.connect(self.cat.path)
        try:
            got = "".join(r[0][0] for r in c.execute("select status from issues order by issue_id"))
        finally:
            c.close()
        return got, self.cat.series_detail("64988")["paused"], msg

    def test_want_every_issue(self):
        got, paused, msg = self.wants("all")
        self.assertEqual((got, paused), ("WWWWW", False))
        self.assertIn("with 5 issues, all wanted; new files", msg)

    def test_want_only_new_issues(self):
        got, paused, msg = self.wants("new")  # out from today on, by its day in the shops; one with no date is taken as old
        self.assertEqual((got, paused), ("SSWWS", False))
        self.assertIn("with 5 issues, 2 wanted; new files", msg)
        self.cat.add_cv_issues("64988", [{"issue_id": "i9", "number": "9", "cover_date": None, "store_date": None}], 1.0)
        self.assertEqual([i["issue_id"] for i in self.cat.missing_issues("64988", "wanted", True, "2027-12-31")], ["i3", "i4", "i9"])

    def test_want_nothing_pauses_the_series(self):
        got, paused, msg = self.wants("none")
        self.assertEqual((got, paused), ("SSSSS", True))
        self.assertIn("with 5 issues, none wanted, and it's paused; new files", msg)
        self.cat.add_cv_issues("64988", [{"issue_id": "i9", "number": "9", "cover_date": None, "store_date": None}], 1.0)
        self.assertEqual(self.cat.missing_issues("64988", "wanted", True, "2027-12-31"), [])

    def folders(self, *fmts, ids=("1", "2", "3")):
        """Where series of one name, publisher and year go, added in this order."""
        for vid, fmt in zip(ids, fmts):
            trades.add_from_cv(StubCV(), self.cat, (P(r"q:\L"),), vid, fmt)
        return [self.cat.series_detail(vid)["location"] for vid, _ in zip(ids, fmts)]

    def test_a_collection_gets_its_own_folder(self):
        self.assertEqual(self.folders("issues", "trade", "gn"),
                         [P(r"q:\L\Avatar Press\Providence\V2015"), P(r"q:\L\Avatar Press\Providence TPB\V2015"),
                          P(r"q:\L\Avatar Press\Providence (3)\V2015")])

    def test_a_one_shot_or_hardcover_beside_its_miniseries(self):
        self.assertEqual(self.folders("issues", "oneshot", "hc")[1:],
                         [P(r"q:\L\Avatar Press\Providence TPB\V2015"), P(r"q:\L\Avatar Press\Providence HC\V2015")])

    def test_the_miniseries_added_second(self):
        self.assertEqual(self.folders("trade", "issues"),
                         [P(r"q:\L\Avatar Press\Providence\V2015"), P(r"q:\L\Avatar Press\Providence (2)\V2015")])

    def test_a_run_of_volumes_is_added_as_trades(self):
        class Volumes(StubCV):
            def volume(self, vid, priority="user"):
                return dict(super().volume(vid), name="Star Trek", start_year="2023", issues=2)

            def volume_issues(self, vid, priority="user"):
                one = super().volume_issues(vid)[0]
                return [dict(one, issue_id="i%d" % n, number=str(n), name=name)
                        for n, name in ((1, "Volume 1: Godshock"), (2, "Volume 2: The Red Path"))]
        self.cat.add_series("100", "Star Trek", "2022", "Avatar Press", P(r"q:\L\ST"), None)
        msg = trades.add_from_cv(Volumes(), self.cat, (P(r"q:\L"),), "157009")
        self.assertEqual([t["comic_id"] for t in self.cat.trades_of("100")["in_catalogue"]], ["157009"])
        self.assertEqual(self.cat.series_formats()["157009"], "trade")
        self.assertIn("as a trade", msg)

    @same_whatever_the_case
    def test_a_folder_in_use_is_seen_however_it_is_spelled(self):
        self.cat.add_series("9", "Other", "2015", "Avatar Press", P("Q:/L/avatar press/PROVIDENCE/v2015/"), None)
        self.assertEqual(self.folders("issues"), [P(r"q:\L\Avatar Press\Providence (1)\V2015")])
