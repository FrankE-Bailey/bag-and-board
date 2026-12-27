import os
import tempfile
import unittest

import catalogue
import connecting
from sources import SourceError
from tests.test_search_sources import FakeSource, runner
import variants

HERE = os.path.dirname(os.path.abspath(__file__))


def row(label, series="Lower Decks", number="1", year=2025, size=1000, comic=None, issue=None, key=None):
    comic = comic or series
    issue = issue or "%s-%s" % (comic, number)
    return dict(key=key or "%s|%s|%s" % (issue, label, size), path="/c/%s/%s.cbz" % (series, label), comic_id=comic,
                issue_id=issue, number=number, label=label, annual=0, size=size, year=year, series=series)


def numbers(s):
    return [(c["series"], c["number"]) for c in s["covers"]]


class TestClues(unittest.TestCase):
    def test_clues(self):
        for label, artist, style, parts, place, joined in [
            ("Fenoglio Connecting Variant", ["fenoglio"], "regular", None, None, False),
            ("Skottie Young 5-Part Connecting Variant", ["skottie", "young"], "regular", 5, None, False),
            ("1-in-100 Alex Ross Sketch Part B Connecting Virgin Variant", ["alex", "ross"], "virgin sketch", None, "b", False),
            ("Nick Dragotta Left Connecting Variant", ["nick", "dragotta"], "regular", None, "left", False),
            ("Mike McKone & Guru-eFX Puzzle Piece variant", ["mike", "mckone", "guru-efx"], "regular", None, None, False),
            ("Esad Ribic Connecting Variant Cover B", ["esad", "ribic"], "regular", None, None, False),  # a cover letter
            ("Arthur Adams 8-Part Connecting Variant Cover D", ["arthur", "adams"], "regular", 8, None, False),
            ("Connecting Variant Only", [], "regular", None, None, False),
            ("1-in-10 Elizabeth Beals Triptych Variant", ["elizabeth", "beals"], "regular", 3, None, False),
            ("Comicxposure B&W Connecting variant", ["comicxposure"], "b&w", None, None, False),
            ("Jason Howard Black & White EU Anniversary Connecting Virgin Variant",
             ["jason", "howard", "eu", "anniversary"], "virgin b&w", None, None, False),
            ("Alexander Lozano Interlocking Variant Covers Joined", ["alexander", "lozano"], "regular", None, None, True),
            ("Adam Kubert Inhuman Error Connecting variants join", ["adam", "kubert", "inhuman", "error"], "regular", None, None, True),
        ]:
            self.assertEqual(connecting.clues(label), dict(artist=artist, style=style, parts=parts, place=place, joined=joined), label)

    def test_not_connecting(self):
        for label in ("Artgerm Variant", "Greg Capullo Wraparound Variant", "", None, "Disconnected Variant"):
            self.assertIsNone(connecting.clues(label), label)

    def test_every_hub_name_with_the_words_has_clues(self):
        with open(os.path.join(HERE, "fixtures", "connecting_names.txt"), encoding="utf-8") as f:
            names = [n.strip() for n in f if n.strip()]
        self.assertGreater(len(names), 500)
        missed = [n for n in names if variants.is_variant_name(n) and connecting.WORDS.search(n)
                  and not connecting.clues(connecting.wording({"label": variants.label(n), "path": "/c/" + n}))]
        self.assertEqual(len(missed), 2, missed)  # covers of several issues already joined: "Original Sin 1-8 Arthur Adams ..."
        self.assertTrue(all("Covers Joined" in n for n in missed), missed)

    def test_the_file_name_says_it_when_the_label_does_not(self):
        for name, want in [("X-Men Blue 013 Arthur Adams B&W Connecting Variant (2017) (Digital) (cover only) (P-Novus).cbz",
                            "Arthur Adams B&W Connecting Variant"),
                           ("X-Men - Blue 013 Arthur Adams B&W Connecting Variant (2017) (cover only) (P-Novus).cbz",
                            "Arthur Adams B&W Connecting Variant"),
                           ("Generations 001 (2017) (Ross Connecting) (digital) (cover only) (P-Novus).cbz", "Ross Connecting"),
                           ("The Connecting Room 001 (2017) (Artgerm Variant).cbz", "cover only")]:
            self.assertEqual(connecting.wording({"label": "cover only", "path": "Q:\\c\\" + name}), want)
        # the label the app reads from this one is cut short at the "&"
        self.assertEqual(connecting.wording({"label": "W Connecting Variant", "path": "/c/X-Men Blue 013 Arthur Adams B&W Connecting Variant (2017).cbz"}),
                         "Arthur Adams B&W Connecting Variant")


class TestSets(unittest.TestCase):
    def test_sets_cross_series_by_surname(self):
        got = connecting.sets([
            row("Mike McKone Puzzle Piece Variant", "Vader"), row("McKone Puzzle Variant", "Dooku"),
            row("Mike McKone & Guru-eFX Puzzle PIece variant", "Lando"), row("Fenoglio Connecting Variant", "Decks", "1"),
            row("Fenoglio Connecting Variant", "Decks", "2")])
        self.assertEqual([len(s["covers"]) for s in got], [2, 3])
        self.assertEqual({c["series"] for c in got[1]["covers"]}, {"Vader", "Dooku", "Lando"})

    def test_a_shared_first_name_is_not_a_shared_artist(self):
        self.assertEqual(connecting.sets([row("Mark Bagley Connecting Variant", "FF"), row("Mark Brooks Connecting Variant", "X")]), [])

    def test_a_shop_is_not_an_artist(self):
        self.assertEqual(connecting.sets([row("Mico Suayan Unknown Comics Connecting Virgin Variant", "Venom"),
                                          row("Tyler Kirkham Unknown Comics Connecting Virgin Variant", "Thor")]), [])

    def test_sets_split_by_style_and_years(self):
        got = connecting.sets(
            [row("J. Scott Campbell Connecting Variant", "A", str(n), 2013) for n in (1, 2)]
            + [row("J. Scott Campbell Connecting Variant", "B", str(n), 2016) for n in (1, 2)]
            + [row("J. Scott Campbell Connecting Virgin Variant", "B", str(n), 2016) for n in (1, 2)])
        self.assertEqual(sorted(numbers(s) for s in got), [[("A", "1"), ("A", "2")], [("B", "1"), ("B", "2")], [("B", "1"), ("B", "2")]])

    def test_unnamed_artist_stays_in_its_series(self):
        got = connecting.sets([row("Connecting Variant", "A", "1"), row("Connecting Variant", "A", "2"), row("Connecting Variant", "B", "1")])
        self.assertEqual([numbers(s) for s in got], [[("A", "1"), ("A", "2")]])

    def test_two_files_of_one_variant_are_one_cover(self):
        got = connecting.sets([row("Fenoglio Connecting Variant", number="1", size=10), row("fenoglio connecting variant", number="1", size=99),
                               row("Fenoglio Connecting Variant", number="2")])
        self.assertEqual([c["size"] for c in got[0]["covers"]], [99, 1000])

    def test_one_cover_alone_is_no_set(self):
        self.assertEqual(connecting.sets([row("Fenoglio Connecting Variant"), row("Artgerm Variant", number="2")]), [])
        got = connecting.sets([row("Artist Connecting Variant", "A"), row("Zed Connecting Variant", "B", "1"),
                               row("Zed Connecting Variant", "B", "2")], alone=True)  # unless asked for: then it's last
        self.assertEqual([len(s["covers"]) for s in got], [2, 1])
        got = connecting.sets([row("Alexander Lozano Interlocking Variant Covers Joined")])
        self.assertTrue(got[0]["covers"][0]["joined"])

    def test_issue_order_parts_and_no_year(self):
        got = connecting.sets([row("Young 5-Part Connecting Variant", number=n, year=None) for n in ("10", "2", "1")])
        self.assertEqual([c["number"] for c in got[0]["covers"]], ["1", "2", "10"])
        self.assertEqual((got[0]["parts"], got[0]["artist"]), (5, "Young"))


class FakeLib:
    def __init__(self, rows):
        self.rows = rows

    def variants(self, comic_id=None):
        return [{k: v for k, v in r.items() if k not in ("year", "series")} for r in self.rows]


class TestSaved(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cat = catalogue.Catalogue(os.path.join(self.tmp.name, "app.db"))
        self.lib = FakeLib([row("Fenoglio Connecting Variant", number=str(n), comic="77", issue="i%d" % n) for n in range(1, 5)])
        self.c = connecting.Connecting(self.cat, self.lib)

    def tearDown(self):
        self.tmp.cleanup()

    def piece(self, n, col, row=0):
        return dict(comic_id="77", issue_id="i%d" % n, annual=0, label="Fenoglio Connecting Variant", col=col, row=row)

    def picture(self):
        return [(p["issue_id"], p["col"], p["row"]) for p in self.c.page()["pictures"][0]["pieces"]]

    def test_page_lists_the_sets(self):
        got = self.c.page()
        self.assertEqual((len(got["sets"]), len(got["sets"][0]["covers"]), got["pictures"]), (1, 4, []))
        self.assertNotIn("path", got["sets"][0]["covers"][0])

    def test_saved_picture_comes_back(self):
        self.c.save([self.piece(3, 1), self.piece(1, 2), self.piece(2, 1, 1)])
        self.assertEqual(self.picture(), [("i3", 0, 0), ("i1", 1, 0), ("i2", 0, 1)])  # from the top left
        self.assertTrue(all(p["key"] for p in self.c.page()["pictures"][0]["pieces"]))

    def test_a_renamed_file_is_still_its_piece(self):
        self.c.save([self.piece(1, 0), self.piece(2, 1)])
        self.lib.rows[0]["key"] = "/elsewhere/new name.cbz"
        self.assertEqual(self.c.page()["pictures"][0]["pieces"][0]["key"], "/elsewhere/new name.cbz")

    def test_a_cover_gone_from_the_library_leaves_a_gap(self):
        self.c.save([self.piece(1, 0), self.piece(2, 1), self.piece(3, 2)])
        del self.lib.rows[1]
        self.assertEqual([bool(p["key"]) for p in self.c.page()["pictures"][0]["pieces"]], [True, False, True])

    def test_saving_replaces_the_old_picture(self):
        a = self.c.save([self.piece(1, 0), self.piece(2, 1)])["id"]
        self.c.save([self.piece(2, 0), self.piece(1, 1), self.piece(3, 2)], [a])
        self.assertEqual(len(self.c.page()["pictures"]), 1)
        self.assertEqual(self.picture(), [("i2", 0, 0), ("i1", 1, 0), ("i3", 2, 0)])

    def test_a_cover_is_in_one_saved_picture_only(self):
        self.c.save([self.piece(1, 0), self.piece(2, 1), self.piece(3, 2)])
        self.c.save([self.piece(3, 0), self.piece(4, 1)])
        self.assertEqual(sorted([p["issue_id"] for p in pic["pieces"]] for pic in self.c.page()["pictures"]), [["i1", "i2"], ["i3", "i4"]])
        self.c.save([self.piece(1, 0), self.piece(2, 1), self.piece(4, 2)])
        self.c.save([self.piece(1, 0), self.piece(3, 1)])  # what's left of the other moves up to the left
        self.assertEqual([[(p["issue_id"], p["col"]) for p in pic["pieces"]] for pic in self.c.page()["pictures"]],
                         [[("i2", 0), ("i4", 1)], [("i1", 0), ("i3", 1)]])
        self.c.save([self.piece(2, 0), self.piece(3, 1)])  # one piece left is no picture
        self.assertEqual([[p["issue_id"] for p in pic["pieces"]] for pic in self.c.page()["pictures"]], [["i2", "i3"]])

    def test_bad_pieces_are_refused(self):
        for bad in ([], None, "x", [self.piece(1, 0), self.piece(2, 0)], [self.piece(1, 0), self.piece(1, 1)],
                    [self.piece(1, 0), self.piece(2, 100)], [self.piece(1, 0), self.piece(2, -1)], [self.piece(1, 0), self.piece(2, True)],
                    [self.piece(1, 0), self.piece(2, "1")], [self.piece(1, 0), self.piece(9, 1)], [self.piece(1, 0), "x"],
                    [self.piece(1, 0), {"col": 1, "row": 0}], [self.piece(1, 0), dict(self.piece(2, 1), label=5)],
                    [self.piece(1, 0), dict(self.piece(2, 1), label=["x"])], [self.piece(1, 0), dict(self.piece(2, 1), issue_id={})]):
            with self.assertRaises(ValueError, msg=bad):
                self.c.save(bad)
        with self.assertRaises(ValueError):
            self.c.save([self.piece(1, 0), self.piece(2, 1)], ["x"])
        self.assertEqual(self.c.page()["pictures"], [])

    def test_forget(self):
        a = self.c.save([self.piece(1, 0), self.piece(2, 1)])["id"]
        self.c.forget(a)
        self.assertEqual(self.c.page()["pictures"], [])
        for gone in (a, 10 ** 30, "1", None, True):
            with self.assertRaises(KeyError):
                self.c.forget(gone)

    def test_a_cover_can_be_kept_apart(self):  # by itself: the app then never joins it to another
        self.c.save([self.piece(1, 4)])
        self.assertEqual(self.picture(), [("i1", 0, 0)])

    def test_a_cover_only_file_of_the_same_issue_is_not_its_piece(self):
        d = "/c/Generations 001 (2017) %s (digital) (cover only) (P-Novus).cbz"
        ross = dict(row("cover only", comic="9", issue="g1", key="ross", size=5), path=d % "(Ross Connecting)")
        other = dict(row("cover only", comic="9", issue="g1", key="artgerm", size=999), path=d % "(Artgerm Variant)")
        two = dict(row("cover only", comic="9", issue="g2", key="ross2", size=5), path=d.replace("001", "002") % "(Ross Connecting)")
        self.lib.rows = [ross, other, two]
        covers = self.c.page()["sets"][0]["covers"]
        self.assertEqual([c["key"] for c in covers], ["ross", "ross2"])
        self.c.save([dict(comic_id=c["comic_id"], issue_id=c["issue_id"], annual=0, label=c["label"], col=n, row=0) for n, c in enumerate(covers)])
        self.assertEqual([p["key"] for p in self.c.page()["pictures"][0]["pieces"]], ["ross", "ross2"])


MB = 1 << 20
FEN = "Star Trek - Lower Decks %03d (%d) (Fenoglio Connecting Variant) (%s).cbz"


class TestPieces(unittest.TestCase):
    """Finding the covers a picture lacks."""

    def setUp(self):
        self.covers = [dict(row("Fenoglio Connecting Variant", "Star Trek: Lower Decks", str(n), 2025, comic="77", issue="i%d" % n))
                       for n in (13, 14)]
        self.info = {("77", "i%d" % n, 0): dict(series="Star Trek: Lower Decks", number=str(n), year=2025) for n in range(11, 17)}
        self.info[("88", "t1", 0)] = dict(series="Defiant", number="1", year=2025)
        self.info[("99", "t9", 0)] = dict(series="Defiant", number="1", year=2025)

    def place(self, *names, size=MB, trades=()):
        class H:
            def __init__(self, name):
                self.name, self.size, self.pack = name, size, None
        got, others = connecting.place([("dc", H(n)) for n in names], self.covers, self.covers, self.info, lambda cid: cid in trades)
        return [(i["comic_id"], i["issue_id"], h.name) for i, _, h in got], others

    def test_patterns(self):
        self.assertEqual(connecting.patterns(self.covers), ["fenoglio connecting"])
        mckone = [row("Mike McKone & Guru-eFX Puzzle Piece variant"), row("McKone Connecting Variant"), row("Mike McKone Puzzle Variant")]
        self.assertEqual(connecting.patterns(mckone), ["mckone puzzle", "mckone connecting"])
        self.assertEqual(connecting.patterns([row("Connecting Variant", "The Amazing: Spider-Man")] * 2), ["Amazing Spider Man connecting"])

    def test_finds_the_issue_and_skips_what_is_held(self):
        got, others = self.place(FEN % (13, 2025, "MikeNY76-Empire"), FEN % (15, 2025, "MikeNY76-Empire"), FEN % (16, 2026, "Other"))
        self.assertEqual([g[1] for g in got], ["i15", "i16"])
        self.assertEqual(others, [])

    def test_leaves_out_what_is_not_a_piece(self):
        for name in ("Star Trek - Lower Decks 015 (2025) (Artgerm Variant) (E).cbz", "Star Trek - Lower Decks 015 (2025) (digital) (E).cbz",
                     "Star Trek - Lower Decks 015 (2025) (Fenoglio Connecting Virgin Variant) (E).cbz",
                     "Star Trek - Lower Decks 015 (2025) (Campbell Connecting Variant) (E).cbz",
                     "Star Trek - Lower Decks 015 (2019) (Fenoglio Connecting Variant) (E).cbz",
                     "Star Trek - Lower Decks 013-018 (2025) (Fenoglio Connecting Variants Joined) (E).cbz"):
            self.assertEqual(self.place(name), ([], []), name)
        self.assertEqual(self.place(FEN % (15, 2025, "E"), size=60 * MB), ([], []))  # the whole comic, not a cover

    def test_a_series_not_in_the_library_is_told_once(self):
        a, b = ("X-Men 025 (2025) (Fenoglio Connecting Variant) (%s).cbz" % r for r in "AB")
        self.assertEqual(self.place(a, b), ([], [dict(name=a, series="X-Men", number="25", year=2025)]))
        # an issue the series doesn't have here is no better
        self.assertEqual([o["number"] for o in self.place(FEN % (40, 2025, "E"))[1]], ["40"])

    def test_one_of_each_cover_the_best_of_its_releases(self):
        n = "Star Trek - Lower Decks 015 (2025) (Fenoglio Connecting Variant%s) (%s).cbz"
        got, _ = self.place(n % ("", "A"), n % ("", "B"), n % (" Cover B", "A"), n % (" Cover C", "A"))
        self.assertEqual(len(got), 4)  # all are offered to the job, which keeps the best release of each

    def test_a_trade_of_the_same_name_is_not_the_issue(self):
        name = "Defiant 001 (2025) (Fenoglio Connecting Variant) (E).cbz"
        self.assertEqual(self.place(name, trades={"99"})[0], [("88", "t1", name)])
        self.assertEqual([o["series"] for o in self.place(name)[1]], ["Defiant"])  # two it could be: not guessed

    def job(self, answers, fail=None):
        src = FakeSource("dc", answers, fail)
        r, feed = runner(src)
        c = connecting.Connecting(None, FakeLib(self.covers), r)
        c._rows = lambda: self.covers
        c._info = lambda: self.info
        c._is_trade = lambda cid: False
        return c, r, src

    def test_a_search_ends_as_a_job_whose_results_can_be_downloaded(self):
        big, small, other = FEN % (15, 2025, "Big"), FEN % (15, 2025, "Small"), "X-Men 025 (2025) (Fenoglio Connecting Variant) (E).cbz"
        c, r, src = self.job({"fenoglio connecting": [(small, MB), (big, 2 * MB), (FEN % (13, 2025, "E"), MB), (other, MB)]})
        jid = c.find(connecting.sets(self.covers)[0]["key"])
        r.run_pending()
        j = r.get(jid)
        self.assertEqual((j["state"], j["pieces"], src.searched), ("done", True, ["fenoglio connecting"]))
        self.assertEqual([(i["issue_id"], i["series"], [x["name"] for x in i["results"]]) for i in j["issues"]],
                         [("i15", "Star Trek: Lower Decks", [big])])
        self.assertEqual([o["name"] for o in j["others"]], [other])
        name, hit, iss = r.lookup(jid, j["issues"][0]["results"][0]["rid"])
        self.assertEqual((name, hit.name, iss["comic_id"], iss["variant"]), ("dc", big, "77", "Fenoglio Connecting Variant"))
        self.assertEqual(src.released, [])  # kept: a download needs it

    def test_nothing_found_lets_the_search_go(self):
        c, r, src = self.job({})
        jid = c.find(connecting.sets(self.covers)[0]["key"])
        r.run_pending()
        self.assertEqual((r.get(jid)["state"], r.get(jid)["issues"], len(src.released)), ("done", [], 1))

    def test_every_source_failing_is_said(self):
        c, r, _ = self.job({}, fail=SourceError("other", "no hubs"))
        jid = c.find(connecting.sets(self.covers)[0]["key"])
        r.run_pending()
        self.assertEqual(r.get(jid)["state"], "error")

    def test_an_unknown_set(self):
        c, _, _ = self.job({})
        with self.assertRaises(KeyError):
            c.find("nope")


if __name__ == "__main__":
    unittest.main()
