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
