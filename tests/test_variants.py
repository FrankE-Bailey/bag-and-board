"""Variant cover detection, ported from the Mylar fork's tests (wip/variant-covers-uncommitted)."""
import os
import unittest

import variants

VARIANT_LIST = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "variant_filenames.txt")

# Series/collections: filename contains "variant" but is not an alternate cover issue.
NON_VARIANT_FILENAMES = {
    "Variants - A Jessica Jones Mystery (2023) (Digital-Empire).cbr",
    "Amazing Spider-Man newspaper strip [19790401-19790430](digital)(PeteThePIPster).cbz",
    "Amazing Spider-Man newspaper strip [19790301-19790331](digital)(PeteThePIPster).cbz",
    "Amazing Spider-Man newspaper strip [19790201-19790228](digital)(PeteThePIPster).cbz",
    "Marvel Fact Files 009 (2013)(digital)(PeteThePIPster).cbz",
    "Venomized - The Variant Covers (2020) (Digital) [Complete] (One-shot)",
    "The Variants 002 (2022) (Digital) (Zone-Empire).cbr",
    "Marvel's Hip-Hop Variant Guide (2016) (digital) (Minutemen-Thoth).cbz",
    "Carnage-ized - The Variant Covers 001 (2020) (Digital) (Zone-Empire).cbr",
    "Star Wars - The Action Figure Variant Covers (2020) (Digital) (Kileko-Empire).cbz",
    "Deadpool - The Variant Covers 001 (2020) (Digital) (Zone-Empire).cbr",
    "Peach.MoMoKo.the.Variant.Covers.001.(2020).(Digital).(Zone.Empire).cbr",
    "The Variants",
    "The Variants 005 (2023) (Digital) (Zone-Empire).cbr",
    "True Believers - Deadpool Variants (2016) (Digital) (Kileko-Empire).cbr",
    "Mister Miracle 001 Director's Cut (2018) (digital) (Son of Ultron-Empire).cbr",
    "Godzilla 001(2012)(3 covers)(Digital)(ComiXology Variant Edition)(TLK-EMPIRE-HD).cbr",
    "Godzilla 001(2012)(3 covers)(Digital)(IDW Variant Edition)(TLK-EMPIRE-HD).cbr",
}

VARIANT_SAMPLES = [
    ("Blood Hunt 001 (2024) Artgerm Variant (Digital) (MikeNY76).cbz", "Artgerm Variant"),
    ("DCeased 001 (2019) (VC - Greg Capullo) (digital-Empire).cbr", "VC - Greg Capullo"),
    ("Locke & Key - Crown of Shadows 04 (2010) (RI Cover Only) [extracted] (digital-Empire).cbr", "RI Cover Only"),
    ("Punisher 218 TV Variant (2017)(Digital)(cover only)(PeteThePIPster-Novus).cbz", "TV Variant"),
    ("Batman 031 (2014) (Incentive Mike Allred Batman 66 Variant Cover) (digital-Empire).cbr",
     "Incentive Mike Allred Batman 66 Variant Cover"),
    ("Metal Men 01 (2019) (Variant Cover) (Digital) (Phantom-SWA).cbr", "Variant Cover"),
    ("Wolverines 003 (Parel Variant) (2015) (Digital) (MikeNY76-Empire).cbz", "Parel Variant"),
]


def _lines():
    with open(VARIANT_LIST, encoding="utf-8", errors="replace") as fh:
        return [ln.strip() for ln in fh if ln.strip()]


class TestVariants(unittest.TestCase):
    def test_variant_folder_names(self):
        for n in ("Variants", "variant covers", "VARIANT", "Variant Covers"):
            self.assertTrue(variants.is_variant_folder(n), n)
        for n in ("V2024", "Covers", "variantsx", ""):
            self.assertFalse(variants.is_variant_folder(n), n)

    def test_samples_match_and_label(self):
        for name, label in VARIANT_SAMPLES:
            with self.subTest(name=name):
                self.assertTrue(variants.is_variant_name(name))
                self.assertEqual(variants.label(name), label)

    def test_non_variants(self):
        for name in sorted(NON_VARIANT_FILENAMES):
            with self.subTest(name=name):
                self.assertFalse(variants.is_variant_name(name))

    def test_variant_list_coverage(self):
        """The fork's own bar: no false positives among the known non-variants, under 5% of the list missed."""
        lines = _lines()
        self.assertGreater(len(lines), 700)
        false_pos = [n for n in lines if n in NON_VARIANT_FILENAMES and variants.is_variant_name(n)]
        missed = [n for n in lines if n not in NON_VARIANT_FILENAMES and not variants.is_variant_name(n)]
        self.assertFalse(false_pos, "false positives: %s" % false_pos[:10])
        rate = len(missed) / max(len(lines) - len(NON_VARIANT_FILENAMES), 1)
        self.assertLess(rate, 0.05, "missed %d names (%.1f%%): %s" % (len(missed), rate * 100, missed[:15]))

    def test_cover_only_label(self):
        self.assertEqual(variants.label("Willow 001 (2012) (New York Comic Con cover only) (digital).cbr"),
                         "New York Comic Con cover only")

    def test_size_rule(self):
        n = "Blood Hunt 001 (2024) Artgerm Variant (Digital) (MikeNY76).cbz"
        self.assertTrue(variants.is_variant(n, 5 * 2**20))
        self.assertFalse(variants.is_variant(n, 40 * 2**20))
        self.assertTrue(variants.is_variant(n, variants.MAX_VARIANT_BYTES))
        self.assertFalse(variants.is_variant("Batman 402 (1986) (digital) (Empire).cbz", 1000))


class TestHeldLabels(unittest.TestCase):
    def test_labels_of_one_issue(self):
        rows = [dict(issue_id="i1", annual=0, label="Cover Only"), dict(issue_id="i1", annual=1, label="Annual VC"),
                dict(issue_id="i2", annual=0, label="Other"), dict(issue_id="i1", annual=0, label=None)]
        self.assertEqual(variants.held_labels(rows, "i1", False), {"cover only", "variant"})
        self.assertEqual(variants.held_labels(rows, "i1", True), {"annual vc"})


if __name__ == "__main__":
    unittest.main()
