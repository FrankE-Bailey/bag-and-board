import unittest

import trades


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
