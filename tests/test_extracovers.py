import os
import unittest
import zipfile

import extracovers
from extracovers import count_in, likely
from reader import Reader, ReadError
from tests.test_filing import FilerCase, cbz, png


class TestWordings(unittest.TestCase):
    def test_counts(self):
        for name, n in (
                ("Batman 050 (2018) (4 covers) (Digital) (Zone-Empire).cbr", 4),
                ("Action Comics 002 (3 Covers) (2011) (Digital) (Zone-Empire).cbr", 3),
                ("The Muppet Show 007 (2010) (two covers) (Minutemen-Drunk with Passion).cbr", 2),
                ("X 001 (both covers) (c2c).cbz", 2), ("X 001 (with_both_covers).cbz", 2),
                ("X 001 (all three covers).cbz", 3), ("X 001 (with all 5 covers).cbz", 5),
                ("Wytches 001 (2014) (2 covers - c2c) (theProletariat-Novus).cbr", 2),
                ("Red Sonja V4 001(2017)(6 covers)(Digital)(TLK-EMPIRE-HD).cbr", 6),
                ("Higher Earth 01 2012 four covers Digital ZOOM Empire.cbz", 4), ("X 001 (2.covers).cbz", 2),
                ("X 001 (+ 2 covers).cbz", 3), ("X 001 (with 4 variant covers).cbz", 5), ("X 001 (36 pages + 3 covers).cbz", 4),
                ("X 001 (covers A & B).cbz", 2), ("X 001 (variant covers a, b & c).cbz", 3),
                ("X 001 (all covers).cbz", 0), ("X 001 (multiple covers).cbz", 0), ("X 001 (variant covers).cbz", 0)):
            self.assertEqual(count_in(name), n, name)

    def test_not_extra_covers(self):
        for name in ("Batman 050 (2016) (Digital).cbr", "X 001 (1 cover).cbz", "X 001 (cover only).cbz", "X 001 (2 covers only).cbz",
                     "X 001 (Joined Covers Only).cbz", "Detective Comics 1000 Cover Gallery (83 Covers) (2019).cbz",
                     "Bring on the Bad Guys - The Variant Covers 001 (2020) (Digital).cbr", "200804 Hulk 002 04 of 04 covers [theCMC].cbz",
                     "Spawn 500 Covers.cbz", "Undercover 2 covert ops.cbz", "X 001 (Cover B Kubert Variant).cbz"):
            self.assertIsNone(count_in(name), name)

    def test_the_covers_in_a_variant_file(self):
        fronts = extracovers.fronts
        for pages, want in (  # as real files name them
                (["Omega01_001b-(RI Variant).jpg", "Omega01_001c-(Subscription Variant).jpg", "zzzProletariat-Novus3-indy.jpg"],
                 [(0, "RI Variant"), (1, "Subscription Variant")]),
                (["Alpha 002-(Exclusive Variant Cover)-(ChairmanMao-Novus-HD)-back.png", "Alpha 002-(Exclusive Variant Cover)-(ChairmanMao-Novus-HD).png"],
                 [(1, "Exclusive Variant Cover")]),
                (["World War Hulk 01 (2007) (sketch variant) (Ori-DCP).jpg", "zzz_Ori.jpg"], [(0, "sketch variant")]),
                (["Back to the Future 001 a.jpg", "zzz.jpg"], [(0, None)]),
                (["X-back.jpg", "zz.jpg"], [(0, None)]),
                (["zzz.jpg"], [(0, None)]), (["a.jpg"], [(0, None)]), ([], [])):
            self.assertEqual(fronts(pages), want, pages)
        self.assertEqual(fronts(["p%02d.jpg" % n for n in range(24)]), [(0, None)])  # a short comic, not a pack of covers

    def test_likely_pages(self):
        plain = ["b-%03d.jpg" % n for n in range(30)]
        self.assertEqual(likely(plain, 3), [1, 2])
        self.assertEqual(likely(plain, 0), [])
        self.assertEqual(likely(plain[:2], 5), [1])
        self.assertEqual(likely(plain, 2, ad_second=True), [2])
        self.assertEqual(likely(plain, 5, ad_second=True), [2, 3, 4, 5])
        named = ["A 000.jpg", "A 000a.jpg", "A 000b.jpg", "A 000c (2nd Printing Variant).jpg", "A 001.jpg", "A 002.jpg"]
        self.assertEqual(likely(named, 0), [1, 2, 3])
        for pages, want in (  # as real release groups name them
                (["N 001 cover-a [2009].jpg", "N 001 cover-b [2009].jpg", "N 001 ifc [2009].jpg", "N 001 p001 [2009].jpg"], [1]),
                (["N 004 f-cover-a.jpg", "N 004 f-cover-b.jpg", "N 004 ifc.jpg", "N 004 p01.jpg", "N 004 r-cover.jpg"], [1]),
                (["N 003 cover [2005] Middleton.jpg", "N 003 cover [2005] Phillips.jpg", "N 003 cover [2005] Yu.jpg"] +
                 ["N 003 p%02d.jpg" % n for n in range(9)], [1, 2]),
                (["N - p000 [Cover] [dig].jpg", "N - p000x1 [Cover] [dig].jpg", "N - p001 [dig].jpg", "N - p002 [dig].jpg"], [1]),
                (["N 032-000.jpg", "N 032-000b ('Women's Month' variant) (M).jpg", "N 032-001.jpg", "N 032-002.jpg"], [1]),
                (["01 front cover.jpg", "02 front cover inside.jpg", "03 p1.jpg", "29 rear cover outside.jpg"], []),
                (["N 00frcover.jpg", "N 00incover.jpg", "N 01.jpg", "N 32bkcover.jpg"], []),
                (["Virgin Tales 0%d.jpg" % n for n in range(9)], [])):
            self.assertEqual(likely(pages, None), want, pages[1])
        back = ["Back to the Future 001 %s.jpg" % s for s in ("cover-a", "cover-b", "p01", "p02", "back cover")]
        self.assertEqual(likely(back, None), [1])
        scan = ["hb_01_001.jpg", "hb_01_001a.jpg", "hb_01_002.jpg", "hb_01_003.jpg"]  # an inside cover, unless its name says more
        self.assertEqual((likely(scan, None), likely(scan, 0)), ([], [1]))
        ad = ["A 000.jpg", "A 001.jpg", "A 002 (Kubert variant cover).jpg", "A 003.jpg"]
        self.assertEqual(likely(ad, 2), [2])  # a page that says it's a cover beats counting


class TestExtraCovers(FilerCase):
    def setUp(self):
        super().setUp()
        self.path = os.path.join(self.folder, "X 001 (2011) (3 covers) (digital).cbz")
        os.makedirs(self.folder)
        with zipfile.ZipFile(self.path, "w") as z:
            for n in range(8):
                z.writestr("p%02d.png" % n, png(3000 + n))
        self.lib.rows = {"k": self.row("k", self.path), "o": self.row("o", os.path.join(self.folder, "X 001 (2011).cbz")),
                         "v": dict(self.row("v", os.path.join(self.folder, "Variants", "X 001 (2 covers).cbz")), variant="variant")}
        self.reader = Reader(os.path.join(self.tmp.name, "cache"))
        self.x = extracovers.ExtraCovers(self.cat, self.lib, self.filer, self.reader, self.journal)

    def row(self, key, path):
        return dict(key=key, path=path, comic_id="X", issue_id="i1", annual=0, variant=None, size=os.path.getsize(path)
                    if os.path.exists(path) else 1, kind="digital", height=3000)

    def keys(self, **kw):
        return [f["key"] for f in self.x.files(**kw)]

    def test_lists_what_says_it_has_more(self):
        [f] = self.x.files()
        self.assertEqual((f["key"], f["covers"], f["series"], f["number"], f["reviewed"]), ("k", 3, "X", "1", False))
        self.assertEqual(self.x.pages("k"), {"names": [], "pages": 8, "likely": [1, 2], "show": 6})

        class Names:
            def names(self, comic_id, number):
                return ["Alex Ross"]
        self.x.cover_names = Names()
        self.assertEqual(self.x.pages("k")["names"], ["Alex Ross"])
        for key in ("v", "nope", None):
            with self.assertRaises(ReadError):
                self.x.pages(key)

    def test_any_comic_opened_by_hand(self):
        with zipfile.ZipFile(self.lib.rows["o"]["path"], "w") as z:
            for n in range(20):
                z.writestr("p%02d.png" % n, png(3100 + n))
        [f] = self.x.files(key="o")
        self.assertEqual((f["key"], f["covers"], f["inside"], f["listed"]), ("o", None, 0, False))
        self.assertEqual(self.x.pages("o"), {"names": [], "pages": 20, "likely": [], "show": 6})
        self.assertEqual(self.x.save("o", [{"n": 12, "name": "Lee"}])["saved"], 1)
        self.assertEqual(self.keys(), ["k"])  # not listed, before or after
        self.assertTrue(self.x.files(key="o")[0]["reviewed"])
        for key in ("v", "nope"):
            with self.assertRaises(ReadError):
                self.x.files(key=key)

    def test_found_by_its_page_names(self):
        class Finder:
            def found(self):
                return {"o": 1, "v": 1, "gone": 1}

            def progress(self):
                return {"checked": 1, "total": 2}
        with zipfile.ZipFile(self.lib.rows["o"]["path"], "w") as z:
            for n in ["cover-a", "cover-b"] + ["p%02d" % n for n in range(9)] + ["variant"]:
                z.writestr(n + ".png", png(3000))
        self.x.finder = Finder()
        self.assertEqual({f["key"]: (f["covers"], f["inside"]) for f in self.x.files()}, {"k": (3, 0), "o": (None, 1)})
        self.assertEqual(self.x.progress(), {"checked": 1, "total": 2})
        p = self.x.pages("o")
        self.assertEqual((p["likely"], p["show"]), ([1, 11], 12))  # as far as the last one ticked
        self.x.dismiss("o", True)
        self.assertEqual(self.keys(), ["k"])

    def test_dc_puts_an_ad_second(self):
        import store
        c = store.open_db(self.cat.path)
        with c:
            c.execute("update series set publisher = 'DC Comics' where comic_id = 'X'")
        c.close()
        self.assertEqual(self.x.pages("k")["likely"], [2, 3])
        self.lib.rows["k"]["kind"] = "scan"
        self.assertEqual(self.x.pages("k")["likely"], [1, 2])

    def test_saves_ticked_pages_as_variants(self):
        with open(self.path, "rb") as f:
            before = f.read()
        out = self.x.save("k", [{"n": 1, "name": "Kubert"}, {"n": 3, "name": ""}])
        self.assertEqual((out["saved"], out["skipped"]), (2, []))
        away = os.path.join(self.folder, "Variants")
        self.assertEqual(sorted(os.listdir(away)), ["X 001 (2011) (Extra Cover 2 Variant) (cover only) (digital).cbz", "X 001 (2011) (Kubert Variant) (cover only) (digital).cbz"])
        with zipfile.ZipFile(os.path.join(away, "X 001 (2011) (Kubert Variant) (cover only) (digital).cbz")) as z:
            self.assertEqual((z.namelist(), z.read(z.namelist()[0])), (["0001.png"], png(3001)))  # the page's own bytes
        with open(self.path, "rb") as f:
            self.assertEqual(f.read(), before)
        self.assertEqual([n[0] for n in self.lib.noted], ["i1", "i1"])
        self.assertEqual((self.keys(), self.keys(reviewed=True)), ([], ["k"]))

    def test_undo_brings_it_back(self):
        out = self.x.save("k", [{"n": 1, "name": "Kubert"}])
        self.assertEqual(self.filer.undo(out["batch"]), [])
        self.assertEqual(self.binned, ["X 001 (2011) (Kubert Variant) (cover only) (digital).cbz"])
        self.assertTrue(os.path.isfile(self.path))
        self.assertEqual(self.keys(), ["k"])

    def test_the_same_cover_isnt_saved_twice(self):
        self.x.save("k", [{"n": 1, "name": "Kubert"}])
        out = self.x.save("k", [{"n": 1, "name": "Other"}, {"n": 2, "name": "Kubert"}])
        self.assertEqual((out["saved"], len(out["skipped"])), (1, 1))
        self.assertEqual(sorted(os.listdir(os.path.join(self.folder, "Variants"))),
                         ["X 001 (2011) (Kubert Variant) (cover only) (digital) (2).cbz", "X 001 (2011) (Kubert Variant) (cover only) (digital).cbz"])

    def test_names_are_made_safe(self):
        self.x.save("k", [{"n": 1, "name": " ..\\a/b: (Lee) variant "}])
        self.assertEqual(os.listdir(os.path.join(self.folder, "Variants")), ["X 001 (2011) (ab Lee Variant) (cover only) (digital).cbz"])

    def test_nothing_to_save(self):
        self.x.dismiss("k", True)
        self.assertEqual(self.keys(), [])
        self.x.dismiss("k", False)
        self.assertEqual(self.keys(), ["k"])

    def test_bad_picks(self):
        for picks in ([], [{"n": 99, "name": ""}], [{"n": True}], [{"n": -1}], "x", [{"n": 1, "name": 4}]):
            with self.assertRaises(ValueError, msg=picks):
                self.x.save("k", picks)
        self.assertFalse(os.path.exists(os.path.join(self.folder, "Variants")))

    def test_a_full_drive_saves_nothing(self):
        self.x.free = lambda folder: 1000
        with self.assertRaises(ValueError):
            self.x.save("k", [{"n": 1, "name": ""}])
        self.assertEqual((self.journal.batches(), self.keys()), ([], ["k"]))
