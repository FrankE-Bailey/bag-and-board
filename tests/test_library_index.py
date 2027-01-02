"""The library index: files on disk matched to catalogue issues and described."""
import unittest

import library_index as li
from tests.fixture_catalogue import seed
from tests.paths import P, same_whatever_the_case

SERIES = [("A", "Series A", P(r"q:\L\A")), ("T", "The Terrifics Annual", P(r"q:\L\T")), ("B", "Batman", P("q:/L/B"))]
ISSUES = [
    # comic_id, issue_id, annual, number, issue_date, release_date, location (Mylar's filename)
    ("A", "a1", 0, "1", "2020-01-01", "2019-11-20", "Series A 001 (2020).cbz"),
    ("A", "a2", 0, "2", "2020-02-01", "2019-12-18", None),
    ("A", "aa1", 1, "1", "2020-08-01", "2020-07-01", None),
    ("A", "ab1", 1, "1", "2021-08-01", "2021-07-01", None),
    ("A", "a05", 0, "0.5", "2019-06-01", None, None),
    ("T", "t1", 0, "1", "2018-03-01", None, None),
    ("B", "b616", 0, "616a", "2003-01-01", None, "Batman 616A (2003).cbr"),
    ("A", "a1mu", 0, "1.MU", "2017-01-01", None, None),
    ("A", "a7b", 0, "7B", "2020-07-01", None, None),
]


def index(assignments=None):
    return li.SeriesIndex.build(SERIES, ISSUES, assignments or {})


class TestMatchFile(unittest.TestCase):
    @same_whatever_the_case
    def test_key(self):
        self.assertEqual(li._key(P("q:/L/A/x.cbz")), li._key(P(r"Q:\L\A\X.CBZ")))

    def test_mylar_name_first(self):
        self.assertEqual(li.match_file(P(r"q:\L\B\Batman 616A (2003).cbr"), index()), ("B", "b616", 0, "recorded", None))
        self.assertEqual(li.match_file(P(r"q:\L\A\series a 001 (2020).CBZ"), index()), ("A", "a1", 0, "recorded", None))

    def test_variant_covers_folder_matches_its_series(self):
        self.assertEqual(li.match_file(P(r"q:\L\A\Variant Covers\Series A 002 (2020) (Rod Reis Variant).cbz"), index()),
                         ("A", "a2", 0, "number", None))
        self.assertEqual(li.match_file(P(r"q:\L\A\variant\Series A 002 (2020) (X Variant).cbz"), index()),
                         ("A", "a2", 0, "number", None))

    def test_match_in_series(self):
        self.assertEqual(li.match_in_series("Series A 002 (2020).cbz", "A", index()), ("A", "a2", 0, "number", None))
        self.assertEqual(li.match_in_series("Series A 009 (2020).cbz", "A", index())[4], "no #9 in this series")

    def test_foreign_edition_isnt_the_english_issue(self):
        self.assertEqual(li.match_file(P(r"q:\L\A\Series A (Novaro) 002 (1962).cbr"), index()),
                         (None, None, None, None, "foreign-language edition (Novaro), not this series"))
        self.assertEqual(li.match_file(P(r"q:\L\A\Series A 002 (Español).cbr"), index())[4],
                         "foreign-language edition (Spanish), not this series")

    def test_foreign_edition_even_under_its_recorded_name(self):
        rows = ISSUES + [("A", "a3", 0, "3", "2020-03-01", None, "Series A (Novaro) 003.cbr")]
        idx = li.SeriesIndex.build(SERIES, rows, {})
        self.assertIsNone(li.match_file(P(r"q:\L\A\Series A (Novaro) 003.cbr"), idx)[0])

    def test_one_story_isnt_the_issue(self):
        why = "only one story from the issue (B Story), not the whole comic"
        self.assertEqual(li.match_file(P(r"q:\L\A\Series A 002 (B Story) (2020) (digital).cbz"), index()), (None, None, None, None, why))
        rows = ISSUES + [("A", "a3", 0, "3", "2020-03-01", None, "Series A 003 (B Story).cbz")]  # even under its recorded name
        self.assertIsNone(li.match_file(P(r"q:\L\A\Series A 003 (B Story).cbz"), li.SeriesIndex.build(SERIES, rows, {}))[0])
        p = P(r"q:\L\A\Series A 002 (B Story).cbz")
        self.assertEqual(li.match_file(p, index({li._key(p): ("A", "a2", 0)}))[:2], ("A", "a2"))  # matched by hand

    def test_a_hand_match_still_wins(self):
        p = P(r"q:\L\A\Series A (Novaro) 002 (1962).cbr")
        self.assertEqual(li.match_file(p, index({li._key(p): ("A", "a2", 0)}))[:2], ("A", "a2"))

    def test_a_foreign_series_takes_its_own_files(self):
        idx = li.SeriesIndex.build(SERIES + [("N", "Batman (Novaro)", P(r"q:\L\N"))],
                                   ISSUES + [("N", "n135", 0, "135", "1962-01-01", None, None)], {})
        self.assertEqual(li.match_file(P(r"q:\L\N\Batman (Novaro) 0135 (S. Arakaki).cbr"), idx)[:2], ("N", "n135"))

    def test_number_match(self):
        self.assertEqual(li.match_file(P(r"q:\L\A\Series A 002 (2020).cbz"), index()), ("A", "a2", 0, "number", None))
        self.assertEqual(li.match_file(P(r"q:\L\A\Series A 000.5 (2019).cbr"), index()), ("A", "a05", 0, "number", None))

    def test_zip_and_rar_names(self):
        self.assertEqual(li.match_file(P(r"q:\L\A\Series A 002 (2020).rar"), index()), ("A", "a2", 0, "number", None))

    def test_annual_by_name(self):
        self.assertEqual(li.match_file(P(r"q:\L\A\Series A Annual 001 (2020).cbz"), index()), ("A", "aa1", 1, "number", None))

    def test_series_named_annual(self):
        self.assertEqual(li.match_file(P(r"q:\L\T\The Terrifics Annual 001 (2018).cbr"), index()), ("T", "t1", 0, "number", None))

    def test_year_breaks_ties(self):
        self.assertEqual(li.match_file(P(r"q:\L\A\Series A 2021 Annual 001 (2021).cbz"), index()), ("A", "ab1", 1, "number", None))

    def test_tie_is_unmatched(self):
        self.assertEqual(li.match_file(P(r"q:\L\A\Series A Annual 001.cbz"), index()),
                         (None, None, None, None, "annual #1 matches 2 issues"))

    def test_number_not_in_series(self):
        self.assertEqual(li.match_file(P(r"q:\L\A\Series A 009 (2020).cbz"), index()),
                         (None, None, None, None, "no #9 in this series"))

    def test_suffixed_numbers(self):
        self.assertEqual(li.match_file(P(r"q:\L\A\Series A 001.MU (2017).cbr"), index()), ("A", "a1mu", 0, "number", None))
        self.assertEqual(li.match_file(P(r"q:\L\A\Series A 007B (2020).cbr"), index()), ("A", "a7b", 0, "number", None))
        # a suffixed number with no such issue is never taken for the plain number
        self.assertEqual(li.match_file(P(r"q:\L\A\Series A 002.AU (2020).cbr"), index()),
                         (None, None, None, None, "no #2.au in this series"))

    def test_assignment_to_a_vanished_issue_is_ignored(self):
        p = P(r"q:\L\A\Series A 002 (2020).cbz")
        self.assertEqual(li.match_file(p, index({li._key(p): ("A", "gone", 0)})), ("A", "a2", 0, "number", None))

    def test_unknown_folder(self):
        self.assertEqual(li.match_file(P(r"q:\L\Other\x 001.cbz"), index()), (None, None, None, None, "folder isn't a series"))

    def test_variants_folder(self):
        p = P(r"q:\L\A\Variants\Series A 002 (2020) (VC - X).cbz")
        self.assertEqual(li.match_file(p, index()), ("A", "a2", 0, "number", None))
        self.assertEqual(li.describe(p, 50 * 2**20, None)["variant"], "VC - X")

    def test_assignment_wins(self):
        p = P(r"q:\L\Other\x 001.cbz")
        self.assertEqual(li.match_file(p, index({li._key(p): ("A", "a2", 0)})), ("A", "a2", 0, "assigned", None))

    def test_odd_names(self):
        idx = index()
        for name in ["Zot 000.5 (1986).cbr", "Batman Annual Annual 001 (2017).cbr", "Ünïcode 003 (2001).cbz",
                     "no extension", "Spider-Man-Deadpool 001.MU (2017).cbr", "(2019).cbz", ".cbz", "Series A.cbz"]:
            with self.subTest(name=name):
                r = li.match_file(P("q:\\L\\A\\") + name, idx)
                self.assertEqual(len(r), 5)
                self.assertTrue(r[3] or r[4], r)  # matched, or a reason why not
        self.assertEqual(li.match_file(P(r"q:\L\A\no extension"), idx)[4], "no issue number in the name")


class TestDescribe(unittest.TestCase):
    def test_describe(self):
        d = li.describe(P(r"q:\L\A\Series A 002 (2020) (digital) (Marika-Empire).cbz"), 30 * 2**20, 1500)
        self.assertEqual((d["kind"], d["grp"], d["variant"]), ("digital", "Marika-Empire", None))
        self.assertEqual(d["tags"], ["digital", "Marika-Empire"])
        d = li.describe(P(r"q:\L\A\Series A 002 (2020) (c2c).cbr"), 30 * 2**20, 1450)
        self.assertEqual((d["kind"], d["grp"]), ("scan", None))
        self.assertEqual(li.describe(P(r"q:\L\A\x 002.cbr"), 30 * 2**20, None)["kind"], "unknown")
        self.assertEqual(li.describe(P(r"q:\L\A\x 002.cbr"), 30 * 2**20, 3000)["kind"], "digital")

    def test_anything_in_a_variant_covers_folder_is_a_variant(self):
        d = li.describe(P(r"q:\L\A\Variant Covers\Series A 002 (2020) (digital).cbz"), 30 * 2**20, None)
        self.assertEqual(d["variant"], "variant")

    def test_digital_zip(self):
        self.assertEqual(li.describe(P(r"q:\L\A\Series A 002 (2020) (digital) (Zone-Empire).zip"), 30 * 2**20, None)["kind"],
                         "digital")

    def test_group_inside_digital_tag(self):
        self.assertEqual(li.describe(P(r"q:\L\A\DCeased 001 (2019) (digital-Empire).cbr"), 30 * 2**20, None)["grp"], "Empire")

    def test_variant_by_name_and_size(self):
        n = P(r"q:\L\A\Blood Hunt 001 (2024) Artgerm Variant (Digital) (MikeNY76).cbz")
        self.assertEqual(li.describe(n, 4 * 2**20, None)["variant"], "Artgerm Variant")
        self.assertIsNone(li.describe(n, 40 * 2**20, None)["variant"])


import contextlib
import json
import os
import shutil
import sqlite3
import tempfile
import threading

import catalogue
from activity import Activity
from tests.fakes import make_fixture_db


class IndexCase(unittest.TestCase):
    """A real folder tree for the fixture's two series, plus a folder that isn't a series."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.lib = os.path.join(self.tmp.name, "Comics")
        self.a = os.path.join(self.lib, "Pub A", "Series A")
        self.b = os.path.join(self.lib, "Pub B", "Series B")
        for d in (self.a, self.b, os.path.join(self.lib, "Other")):
            os.makedirs(d)
        self.mylar = os.path.join(self.tmp.name, "mylar.db")
        make_fixture_db(self.mylar)
        self.relocate(self.a, self.b)
        self.cat = catalogue.Catalogue(os.path.join(self.tmp.name, "app.db"))
        seed(self.cat, self.mylar)
        self.heights = {}
        self.measured = []
        self.feed = Activity()

    def tearDown(self):
        self.tmp.cleanup()

    def relocate(self, a, b):
        m = sqlite3.connect(self.mylar)
        m.execute("update comics set ComicLocation = ? where ComicID = 'A'", (a,))
        m.execute("update comics set ComicLocation = ? where ComicID = 'B'", (b,))
        m.commit()
        m.close()

    def put(self, folder, name, height=None, size=30 * 2**20):
        p = os.path.join(folder, name)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.truncate(size)  # sparse: big without the disk
        self.heights[name] = height
        return p

    def measure(self, path):
        self.measured.append(os.path.basename(path))
        return self.heights.get(os.path.basename(path))

    def index(self, **kw):
        kw.setdefault("measure", self.measure)
        kw.setdefault("feed", self.feed)
        return li.LibraryIndex(self.cat, **kw)

    def standard(self):
        self.put(self.a, "Series A 001.cbz", 1400)                       # Mylar's recorded name for a1: scan
        self.put(self.a, "Series A 002 (2020) (digital) (Zone-Empire).cbz", 2500)
        self.put(self.b, "b1.cbz", 3000)
        self.put(os.path.join(self.lib, "Other"), "x 001.cbz", 1500)


class TestLibraryIndex(IndexCase):
    def test_indexes_and_matches(self):
        self.standard()
        ix = self.index()
        ix.run_once()
        st = ix.status()
        self.assertEqual((st["state"], st["files"], st["matched"], st["unmatched"]), ("done", 4, 3, 1))
        self.assertEqual((st["scans"], st["digital"], st["unknown"], st["duplicates"]), (1, 2, 0, 0))
        self.assertEqual(ix.unmatched(), [dict(path=os.path.join(self.lib, "Other", "x 001.cbz"),
                                               reason="folder isn't a series", size=30 * 2**20)])
        rows = {r["issue_id"]: r for r in self.cat.files()}
        self.assertEqual((rows["a2"]["how"], rows["a2"]["kind"], rows["a2"]["grp"]), ("number", "digital", "Zone-Empire"))
        self.assertEqual(rows["a1"]["how"], "recorded")
        self.assertIsNotNone(self.cat.indexed_at())
        self.assertIn("Library: 4 files — 3 matched, 1 unmatched, 1 scans, 0 duplicates",
                      [e["msg"] for e in self.feed.since(0)])

    def test_a_held_file_outlives_its_language(self):
        import languages
        want = ["English", "German"]
        languages.use(lambda: want)
        self.addCleanup(languages.use, None)
        self.put(self.a, "Series A 002 (2020) (GER).cbz", 2500)
        ix = self.index()
        ix.run_once()
        self.assertEqual([r["issue_id"] for r in self.cat.files()], ["a2"])
        want.remove("German")
        ix.run_once()
        self.assertEqual([(r["issue_id"], r["how"]) for r in self.cat.files()], [("a2", "number")])
        self.put(self.a, "Series A 001 (2020) (GER).cbz", 2500)  # one that comes later isn't the issue
        ix.run_once()
        self.assertEqual(sorted(r["issue_id"] or "" for r in self.cat.files()), ["", "a2"])

    def test_pass_listeners_run_after_a_pass(self):
        self.standard()
        ix = self.index()
        seen = []
        ix.on_pass(lambda: seen.append(len(ix.unmatched())))
        ix.on_pass(lambda: 1 / 0)  # one failing listener doesn't stop the pass or the others
        ix.on_pass(lambda: seen.append("after"))
        ix.run_once()
        self.assertEqual(seen, [1, "after"])
        self.assertEqual(ix.status()["state"], "done")

    def test_files_for(self):
        self.standard()
        ix = self.index()
        ix.run_once()
        self.assertEqual(ix.files_for("A", "a2", 0), [{"path": os.path.join(self.a, "Series A 002 (2020) (digital) (Zone-Empire).cbz"),
                                                      "kind": "digital", "height": 2500}])
        self.assertEqual(ix.files_for("A", "a9", 0), [])
        [b1] = ix.rows_for("B")
        self.assertEqual((b1["issue_id"], ix.row(b1["key"])["path"]), ("b1", os.path.join(self.b, "b1.cbz")))
        self.assertEqual(len(ix.rows_for()), 4)
        self.assertIsNone(ix.row("nope"))

    def test_forget_drops_rows_now(self):
        self.standard()
        ix = self.index()
        ix.run_once()
        gone = [r["key"] for r in ix.rows_for("A")]
        ix.forget(gone)
        self.assertEqual(ix.rows_for("A"), [])
        self.assertEqual({r["comic_id"] for r in self.cat.files()}, {"B", None})
        self.assertEqual(ix.status()["files"], 2)

    def test_duplicate_and_variant_rows_carry_keys(self):
        self.standard()
        self.put(self.a, "Series A 002 (2020).cbr", 1400)
        self.put(os.path.join(self.a, "Variants"), "Series A 001 (VC - Z).cbz", 3000, size=2 * 2**20)
        ix = self.index()
        ix.run_once()
        [d] = ix.duplicates()
        self.assertEqual([f["key"] for f in d["files"]], [li._key(f["path"]) for f in d["files"]])
        [v] = ix.variants()
        self.assertEqual(v["key"], li._key(v["path"]))

    def test_sample_file_prefers_tags(self):
        ix = self.index()
        self.assertIsNone(ix.sample_file())
        self.standard()
        ix.run_once()
        got = ix.sample_file()
        self.assertEqual((got["issue_id"], got["tags"], got["grp"]), ("a2", ["digital", "Zone-Empire"], "Zone-Empire"))

    def test_heights_reused(self):
        self.standard()
        self.index().run_once()
        self.measured.clear()
        ix = self.index()
        ix.run_once()
        self.assertEqual(self.measured, [])
        self.assertEqual(ix.status()["scans"], 1)

    def test_rows_loaded_at_start(self):
        self.standard()
        self.index().run_once()
        self.assertEqual(len(self.index().scans()), 1)  # a fresh index answers before its first pass

    def test_json_cache_imported(self):
        p = self.put(self.a, "Series A 001.cbz", None)
        st = os.stat(p)
        cache = os.path.join(self.tmp.name, "library-cache.json")
        with open(cache, "w") as f:
            json.dump({os.path.normcase(p): [st.st_size, int(st.st_mtime), 1450]}, f)
        ix = self.index(json_cache=cache)
        ix.run_once()
        self.assertEqual(self.measured, [])
        self.assertEqual(ix.scans()[0]["height"], 1450)

    def test_scans_and_upgrade_shape(self):
        self.standard()
        ix = self.index()
        ix.run_once()
        self.assertEqual(ix.scans(), [dict(issue_id="a1", comic_id="A", series="Series A", number="1", year=2019,
                                           annual=False, status="Downloaded",
                                           path=os.path.join(self.a, "Series A 001.cbz"), height=1400)])
        self.assertEqual(ix.scans("B"), [])

    def test_held_lists_owned_issues_not_variants(self):
        self.put(self.a, "Series A 001 (2019) (digital) (Zone-Empire).cbr", 2600)
        self.put(self.a, "Series A 002 (2020) (Artgerm Variant) (digital).cbz", 2500, size=4 * 2**20)
        ix = self.index()
        ix.run_once()
        self.assertEqual(ix.held("A"), [dict(issue_id="a1", comic_id="A", series="Series A", number="1", year=2019,
                                             annual=False, status="Downloaded")])
        self.assertEqual(ix.held("B"), [])

    def test_digital_file_is_not_a_scan(self):
        self.put(self.a, "Series A 001.cbz", 1400)
        self.put(self.a, "Series A 001 (2019) (digital) (Zone-Empire).cbr", 2600)
        ix = self.index()
        ix.run_once()
        self.assertEqual(ix.scans(), [])  # one digital copy means it isn't an upgrade candidate
        self.assertEqual((ix.status()["scans"], ix.status()["upgradable"]), (1, 0))

    def test_variant_not_counted(self):
        self.put(self.a, "Series A 002 (2020) (Artgerm Variant) (digital).cbz", 2500, size=4 * 2**20)
        ix = self.index()
        ix.run_once()
        vp = os.path.join(self.a, "Series A 002 (2020) (Artgerm Variant) (digital).cbz")
        self.assertEqual(ix.variants(), [dict(key=li._key(vp), path=vp, comic_id="A", issue_id="a2", number="2",
                                              label="Artgerm Variant", annual=0, size=4 * 2**20)])
        self.assertEqual(ix.variants("B"), [])
        st = ix.status()
        self.assertEqual((st["variants"], st["digital"], st["matched"]), (1, 0, 1))

    def test_duplicates(self):
        self.put(self.a, "Series A 001 (2019).cbr", 1500)
        self.put(self.a, "Series A 001 (2019).cbz", 1600)
        ix = self.index()
        ix.run_once()
        d = ix.duplicates()
        self.assertEqual(len(d), 1)
        self.assertEqual((d[0]["comic_id"], d[0]["issue_id"], d[0]["annual"], d[0]["series"], d[0]["number"]),
                         ("A", "a1", False, "Series A", "1"))
        self.assertEqual(sorted(f["path"] for f in d[0]["files"]),
                         [os.path.join(self.a, "Series A 001 (2019).cbr"), os.path.join(self.a, "Series A 001 (2019).cbz")])
        self.assertEqual(set(d[0]["files"][0]), {"key", "path", "kind", "height", "grp", "size", "tags", "score"})
        self.assertEqual(ix.status()["duplicates"], 1)
        self.assertEqual(ix.scans()[0]["height"], 1600)  # the tallest copy stands for the issue

    def test_duplicate_variant_covers(self):
        """The same cover twice (its label spelled a little differently, the same size) is a duplicate; two covers
        of one size, or one cover at two sizes, are not."""
        v = os.path.join(self.a, "Variants")
        one = self.put(v, "Series A 001 (2019) (Erik M. Gist Variant) (Digital) (MikeNY76-Empire).cbz", 3000, size=605184)
        two = self.put(v, "Series A - 001 (2019) (Erik M Gist Variant) (Digital) (MikeNY76-Empire).cbz", 3000, size=605184)
        self.put(v, "Series A 001 (2019) (Games Workshop Variant) (Digital).cbz", 3000, size=605184)
        self.put(v, "Series A 001 (2019) (Max Dunbar Variant).cbz", 3000, size=700000)
        self.put(v, "Series A 001 (2019) (Max Dunbar Variant) (Digital).cbz", 3000, size=700001)
        ix = self.index()
        ix.run_once()
        [d] = ix.duplicates()
        self.assertEqual((d["issue_id"], d["variant"], sorted(f["path"] for f in d["files"])),
                         ("a1", "Erik M. Gist Variant", sorted([one, two])))
        self.assertEqual(ix.status()["duplicates"], 1)
        self.assertEqual(sorted(h["path"] for h in ix.copies_of(li._key(one))), sorted([one, two]))
        self.assertEqual(len(ix.variants()), 5)  # still listed as variants too

    def test_duplicate_scores_prefer_digital(self):
        scan = self.put(self.a, "Series A 001 (2019) (c2c) (Scanner).cbr", 3200)
        dig = self.put(self.a, "Series A 001 (2019) (digital) (Zone-Empire).cbz", 3000)
        ix = self.index()
        ix.run_once()
        d = ix.duplicates()[0]
        score = {f["path"]: f["score"] for f in d["files"]}
        self.assertEqual(score[dig], 10 + 10 + 30)  # digital, Empire, 1 per 100 px
        self.assertEqual(score[scan], 32)
        self.assertEqual(d["best"], dig)

    @same_whatever_the_case
    def test_known_paths(self):
        self.standard()
        ix = self.index()
        ix.run_once()
        p = os.path.join(self.b, "b1.cbz")
        self.assertEqual(ix.known(p), p)
        self.assertEqual(ix.known(p.upper()), p)  # Windows paths ignore case
        self.assertEqual(ix.known(os.path.join(self.b, "..", "Series B", "b1.cbz")), p)
        self.assertIsNone(ix.known(os.path.join(self.b, "nope.cbz")))
        self.assertIsNone(ix.known(""))
        self.assertIsNone(ix.known(None))

    def test_assign(self):
        self.standard()
        ix = self.index()
        ix.run_once()
        other = os.path.join(self.lib, "Other", "x 001.cbz")
        ix.assign(other, "B", "b2")
        self.assertEqual(ix.status()["unmatched"], 0)
        ix.run_once()
        self.assertEqual({r["issue_id"]: r["how"] for r in self.cat.files()}["b2"], "assigned")
        with self.assertRaises(ValueError):
            ix.assign(os.path.join(self.lib, "nope.cbz"), "B", "b2")
        with self.assertRaises(ValueError):
            ix.assign(other, "B", "a2")  # a2 isn't in series B

    def test_note(self):
        self.standard()
        ix = self.index()
        ix.run_once()
        old = os.path.join(self.a, "Series A 001.cbz")
        os.remove(old)  # the upgrade recycled the scan
        new = self.put(self.a, "Series A 001 (2019) (digital) (Zone-Empire).cbz", 2600)
        ix.note("a1", new, 2600)
        self.assertEqual(ix.scans(), [])
        self.assertEqual({r["path"] for r in self.cat.files() if r["issue_id"] == "a1"}, {new})
        c = sqlite3.connect(self.cat.path)  # the issue's recorded file name follows the upgrade
        self.assertEqual(c.execute("select location from issues where issue_id = 'a1' and comic_id = 'A'").fetchone(),
                         (os.path.basename(new),))
        c.close()
        ix.run_once()
        self.assertEqual({r["path"] for r in self.cat.files() if r["issue_id"] == "a1"}, {new})

    def test_note_during_a_pass_survives_it(self):
        self.standard()
        ix = self.index()
        new = os.path.join(self.a, "Series A 001 (2019) (digital) (Zone-Empire).cbz")

        def measure(path):  # the upgrade lands while the pass is measuring
            if path.endswith("x 001.cbz"):
                os.remove(os.path.join(self.a, "Series A 001.cbz"))
                self.put(self.a, os.path.basename(new), 2600)
                ix.note("a1", new, 2600)
            return self.measure(path)
        ix.measure = measure
        ix.workers = 1
        ix.run_once()
        self.assertEqual({r["path"] for r in self.cat.files() if r["issue_id"] == "a1"}, {new})
        self.assertEqual(ix.scans(), [])

    def test_rematch_a_folder_after_its_series_got_it(self):
        self.standard()
        ix = self.index()
        ix.run_once()
        other = os.path.join(self.lib, "Other")
        self.cat.set_series_fields("B", {"location": other})
        r = ix.rematch(other)
        self.assertEqual(r["matched"], 1)
        self.assertEqual(r["left"], [])
        self.assertEqual(ix.status()["unmatched"], 0)

    def test_rematch_leaves_what_still_doesnt_match(self):
        self.standard()
        ix = self.index()
        ix.run_once()
        other = os.path.join(self.lib, "Other")
        r = ix.rematch(other)
        self.assertEqual(r, {"matched": 0, "left": [{"path": os.path.join(other, "x 001.cbz"),
                                                      "reason": "folder isn't a series"}]})

    def test_rematch_takes_the_variants_subfolder_too(self):
        self.standard()
        v = self.put(os.path.join(self.lib, "Other", "Variants"), "x 001 (VC - Foo).cbz", 1500)
        ix = self.index()
        ix.run_once()
        other = os.path.join(self.lib, "Other")
        self.cat.set_series_fields("B", {"location": other})
        self.assertEqual(ix.rematch(other)["matched"], 2)
        self.assertEqual(ix.row(li._key(v))["issue_id"], "b1")

    def test_rematch_survives_a_running_pass(self):
        self.standard()
        ix = self.index()
        ix.run_once()
        x = os.path.join(self.lib, "Other", "x 001.cbz")
        other = os.path.dirname(x)
        reached, release = threading.Event(), threading.Event()

        def walk(top, onerror=None):  # the second pass is held mid-walk while the folder is linked
            for step in os.walk(top, onerror=onerror):
                yield step
            reached.set()
            release.wait(10)
        ix.walk = walk
        t = threading.Thread(target=ix.run_once)
        t.start()
        self.assertTrue(reached.wait(10))
        self.cat.set_series_fields("B", {"location": other})
        ix.rematch(other)
        release.set()
        t.join(10)
        self.assertEqual({r["issue_id"] for r in self.cat.files() if r["path"] == x}, {"b1"})
        self.assertEqual(ix.status()["unmatched"], 0)

    @same_whatever_the_case
    def test_rematch_spelling(self):
        self.standard()
        ix = self.index()
        ix.run_once()
        other = os.path.join(self.lib, "Other")
        self.cat.set_series_fields("B", {"location": other})
        self.assertEqual(ix.rematch(other.upper().replace("\\", "/") + "/")["matched"], 1)

    def test_unreadable_root_keeps_last_index(self):
        self.standard()
        ix = self.index()
        ix.run_once()
        before = sorted(r["key"] for r in self.cat.files())

        def walk(top, onerror=None):
            onerror(OSError("drive asleep"))
            return iter(())
        ix.walk = walk
        ix.run_once()
        st = ix.status()
        self.assertEqual(st["state"], "error")
        self.assertIn("drive asleep", st["error"])
        self.assertEqual(sorted(r["key"] for r in self.cat.files()), before)
        self.assertEqual(st["files"], 4)

    def test_missing_root(self):
        self.standard()
        ix = self.index(roots=(os.path.join(self.tmp.name, "gone"),))
        ix.run_once()
        self.assertEqual(ix.status()["state"], "error")
        self.assertIsNone(self.cat.indexed_at())

    def test_file_vanishes_mid_pass(self):
        self.standard()
        ix = self.index()

        def measure(path):
            if path.endswith("x 001.cbz"):
                os.remove(path)
                raise OSError("gone")
            return self.measure(path)
        ix.measure = measure
        ix.run_once()
        st = ix.status()
        self.assertEqual((st["state"], st["files"]), ("done", 3))

    def test_moved_series_folder(self):
        self.standard()
        ix = self.index(roots=(self.lib,))
        ix.run_once()
        moved = os.path.join(self.lib, "Pub A", "Series A (2020)")
        shutil.move(self.a, moved)
        self.relocate(moved, self.b)
        seed(self.cat, self.mylar)
        ix.run_once()
        paths = {r["issue_id"]: r["path"] for r in self.cat.files() if r["issue_id"]}
        self.assertTrue(paths["a1"].startswith(moved))
        self.assertTrue(all(not r["path"].startswith(self.a + os.sep) for r in self.cat.files()))
        self.assertEqual(ix.status()["matched"], 3)

    def test_read_during_index_write(self):
        self.standard()
        ix = self.index()
        errors, stop = [], threading.Event()

        def reader():
            while not stop.is_set():
                try:
                    self.cat.missing_issues("A", "all", True, "2026-12-22")
                    self.cat.files()
                except Exception as e:  # noqa: BLE001 - any error fails the test
                    errors.append(e)
        t = threading.Thread(target=reader)
        t.start()
        try:
            for _ in range(10):
                ix.run_once()
        finally:
            stop.set()
            t.join()
        self.assertEqual(errors, [])

    def test_unmeasurable_files_are_neither(self):
        self.put(self.a, "Series A 002 (2020).pdf", None)
        ix = self.index()
        ix.run_once()
        self.assertEqual((ix.scans(), ix.status()["unknown"]), ([], 1))

    def test_files_are_measured_in_parallel(self):
        for n in range(1, 5):
            self.put(self.lib, "Other\\f%d 001.cbz" % n, 1437)
        together = threading.Barrier(4, timeout=5)  # one at a time, this would time out and break

        def measure(path):
            together.wait()
            return 1437
        ix = self.index(measure=measure, workers=4)
        ix.run_once()
        self.assertEqual((ix.status()["state"], ix.status()["done"]), ("done", 4))
        self.assertTrue(all(r["height"] == 1437 for r in self.cat.files()))

    def test_drive_sleeps_while_measuring(self):
        self.standard()
        ix = self.index()
        ix.run_once()
        before = sorted(r["key"] for r in self.cat.files())
        for r in self.cat.files():
            os.utime(r["path"], (5, 5))  # changed: measured again
        away = self.lib + "-asleep"

        def measure(path):
            if os.path.isdir(self.lib):
                os.rename(self.lib, away)  # the drive drops out under the pass
            if not os.path.exists(path):
                raise OSError("device not ready")
            return 1400
        ix.measure = measure
        ix.run_once()
        self.assertEqual(ix.status()["state"], "error")
        self.assertEqual(sorted(r["key"] for r in self.cat.files()), before)
        self.assertEqual(ix.status()["files"], 4)

    def test_system_folders_skipped(self):
        self.standard()
        self.put(os.path.join(self.lib, "$RECYCLE.BIN", "S-1-5"), "Series A 001.cbz", 1400)
        self.put(os.path.join(self.lib, ".hidden"), "Series A 001.cbz", 1400)
        ix = self.index()
        ix.run_once()
        self.assertEqual(ix.status()["files"], 4)

    def test_unreadable_subfolder_keeps_its_rows(self):
        self.standard()
        ix = self.index()
        ix.run_once()
        before = sorted(r["key"] for r in self.cat.files())
        locked = os.path.join(self.lib, "Pub B")

        def walk(top, onerror=None):
            for folder, dirs, names in os.walk(top):
                if os.path.normcase(folder) == os.path.normcase(os.path.dirname(locked)):
                    dirs[:] = [d for d in dirs if os.path.join(folder, d) != locked]
                    onerror(PermissionError(13, "Access is denied", locked))
                yield folder, dirs, names
        ix.walk = walk
        ix.run_once()
        self.assertEqual(ix.status()["state"], "done")
        self.assertEqual(sorted(r["key"] for r in self.cat.files()), before)  # b1 kept, not "vanished"

    def test_upgrade_list_leaves_out_deleted_annuals_and_annuals_when_off(self):
        m = sqlite3.connect(self.mylar)
        m.execute("update annuals set Status = 'Downloaded'")
        m.commit()
        m.close()
        seed(self.cat, self.mylar)
        self.put(self.a, "Series A 003.cbz", 1400)                # a3 is Skipped, but here
        self.put(self.a, "Series A Annual 001 (2020).cbz", 1400)  # aa1 Downloaded
        self.put(self.a, "Series A Annual 002 (2020).cbz", 1400)  # aa2 Downloaded, but deleted
        self.put(self.a, "Series A 001.cbz", 1400)
        ix = self.index()
        ix.run_once()
        self.assertEqual([i["issue_id"] for i in ix.scans()], ["a1", "a3", "aa1"])
        self.assertEqual(ix.status()["upgradable"], 3)
        off = self.index(annuals_on=False)
        self.assertEqual([i["issue_id"] for i in off.scans()], ["a1", "a3"])
        self.assertEqual(off.status()["upgradable"], 2)

    def test_upgrade_list_goes_by_the_files_not_the_recorded_status(self):
        self.put(self.a, "Series A 001.cbz", 1400)
        for status, listed in (("Skipped", True), ("Wanted", True), ("Snatched", True), ("Archived", True),
                               ("Downloaded", True), ("Ignored", False)):  # the app files a comic and leaves its status
            with self.subTest(status=status):
                c = sqlite3.connect(self.cat.path)
                c.execute("update issues set status = ? where issue_id = 'a1'", (status,))
                c.commit()
                c.close()
                ix = self.index()
                ix.run_once()
                self.assertEqual([i["issue_id"] for i in ix.scans("A")], ["a1"] if listed else [])
                self.assertEqual(ix.status()["upgradable"], int(listed))

    def test_note_uses_the_upgraded_series(self):
        c = sqlite3.connect(self.cat.path)  # one IssueID held twice, as Mylar can: here in series B as an issue
        c.execute("insert into issues (issue_id, comic_id, annual, number, status, source) "
                  "values ('aa1', 'B', 0, '1', 'Downloaded', 'mylar')")
        c.commit()
        c.close()
        ix = self.index()
        ix.run_once()
        new = self.put(self.a, "Series A Annual 001 (2020) (digital) (Zone-Empire).cbz", 2600)
        ix.note("aa1", new, 2600, comic_id="A", annual=True)
        row = {r["path"]: r for r in self.cat.files()}[new]
        self.assertEqual((row["comic_id"], row["annual"]), ("A", 1))

    def test_assignment_dropped_when_its_issue_goes(self):
        self.standard()
        ix = self.index()
        ix.run_once()
        other = os.path.join(self.lib, "Other", "x 001.cbz")
        ix.assign(other, "B", "b2")
        c = sqlite3.connect(self.cat.path)
        c.execute("delete from issues where issue_id = 'b2'")
        c.commit()
        c.close()
        ix.run_once()
        self.assertEqual({r["path"]: r["reason"] for r in ix.unmatched()}, {other: "folder isn't a series"})

    def test_default_roots(self):
        self.assertEqual([li._key(r) for r in self.index().default_roots()], [li._key(self.lib)])
        self.assertEqual(self.index(roots=(P("q:\\x"),)).roots_now(), (P("q:\\x"),))


    def test_saved_roots_join_the_others(self):
        extra = os.path.join(self.tmp.name, "More")
        self.cat.settings_set("library_roots", [extra, self.a])  # self.a is inside the library already
        self.assertEqual([li._key(r) for r in self.index().roots_now()], [li._key(self.lib), li._key(extra)])
        self.assertEqual(self.index(roots=(P("q:\\x"),)).roots_now(), (P("q:\\x"), extra, self.a))

    def test_a_pass_walks_saved_roots(self):
        extra = os.path.join(self.tmp.name, "More")
        p = self.put(extra, "loose 001.cbz", 1500)
        self.cat.settings_set("library_roots", [extra])
        ix = self.index()
        ix.run_once()
        self.assertIn(p, {r["path"] for r in ix.unmatched()})

if __name__ == "__main__":
    unittest.main()


class TestDateAdded(IndexCase):
    """Each issue keeps the date it came in, whatever later passes, renames and upgrades do to its file."""

    def setUp(self):
        super().setUp()
        self.now = 5e9  # later than any file made here
        self.ix = self.index(clock=lambda: self.now)

    def added(self):
        return {r["comic_id"]: r["added"] for r in self.cat.shelf("2026-07-12", True)}

    def at(self, t):
        self.now = t
        self.ix.run_once()

    def test_a_later_pass_keeps_it_and_a_new_issue_gets_its_own(self):
        self.put(self.a, "Series A 001.cbz", 1400)
        self.at(5e9)
        first = self.added()["A"]
        self.at(6e9)
        self.assertEqual(self.added(), {"A": first, "B": None})
        self.put(self.b, "b1.cbz", 3000)
        self.at(7e9)
        self.assertEqual(self.added(), {"A": first, "B": 7e9})
        self.put(self.a, "Series A 002 (2020).cbz", 3000)
        self.at(8e9)
        self.assertEqual(self.added()["A"], 8e9)  # a series goes by its newest issue

    def test_a_rename_and_an_upgrade_keep_it(self):
        p = self.put(self.a, "Series A 002 (2020).cbz", 1400)
        self.at(5e9)
        first = self.added()["A"]
        new = os.path.join(self.a, "Series A 002 (2020) (digital).cbz")
        os.rename(p, new)
        self.at(6e9)
        self.assertEqual(self.added()["A"], first)
        os.remove(new)
        self.now = 7e9
        self.ix.note("a2", self.put(self.a, "Series A #2 (digital).cbz", 3000), 3000, "A", 0)
        self.assertEqual(self.added()["A"], first)
        self.at(8e9)
        self.assertEqual(self.added()["A"], first)

    def test_a_download_filed_between_passes_gets_it_at_once(self):
        self.put(self.a, "Series A 001.cbz", 1400)
        self.at(5e9)
        self.now = 6e9
        self.ix.note("a2", self.put(self.a, "Series A 002 (2020).cbz", 3000), 3000, "A", 0)
        self.assertEqual(self.added()["A"], 6e9)

    def test_what_was_here_already_goes_by_its_filing_else_by_when_its_file_was_made(self):
        import journal
        import store
        a1, b1 = self.put(self.a, "Series A 001.cbz", 1400), self.put(self.b, "b1.cbz", 3000)
        c = store.open_db(os.path.join(self.tmp.name, "app.db"))
        with c:
            c.execute("insert into journal_batches (id, kind, title, at) values ('x', 'file', 't', 1234.0)")
            c.execute("insert into journal (batch, op, src, dst) values ('x', 'move', 'q', ?)", (a1.replace(os.sep, "/"),))
        c.close()
        self.at(5e9)
        st = os.stat(b1)
        self.assertEqual(self.added(), {"A": 1234.0, "B": getattr(st, "st_birthtime", st.st_mtime)})

    def test_an_empty_library_doesnt_use_up_the_first_dates(self):
        self.at(5e9)
        b1 = self.put(self.b, "b1.cbz", 3000)
        self.at(6e9)
        self.assertLess(self.added()["B"], 5e9)

    def test_a_removed_series_takes_its_dates_with_it(self):
        self.put(self.b, "b1.cbz", 3000)
        self.at(5e9)
        self.cat.remove_series("B")
        with contextlib.closing(sqlite3.connect(os.path.join(self.tmp.name, "app.db"))) as c:
            self.assertEqual(c.execute("select count(*) from added where comic_id = 'B'").fetchone()[0], 0)


class TestWake(IndexCase):
    def test_wake_starts_a_pass_at_once(self):
        import threading
        import time
        idx = self.index(roots=[self.lib], every=3600)
        passes, done = [], threading.Event()
        real = idx._pass

        def counted():
            real()
            passes.append(1)
            done.set()
        idx._pass = counted
        idx.start()
        self.assertTrue(done.wait(10))
        done.clear()
        idx.wake()
        self.assertTrue(done.wait(5), "no pass after wake()")
        self.assertEqual(len(passes), 2)


class TestTradesInIndex(unittest.TestCase):
    def idx(self):
        series = [("W", "The Walking Dead", P(r"q:\L\W"), "trade"),
                  ("L", "The Unbelievable Gwenpool: Lost In The Plot", P(r"q:\L\L"), "trade")]
        issues = [("W", "w5", 0, "5", "2006-01-01", None, None), ("W", "w6", 0, "6", "2007-01-01", None, None),
                  ("L", "l1", 0, "1", "2018-01-01", None, None)]
        return li.SeriesIndex.build(series, issues, {})

    def test_numbered_run_by_marker(self):
        self.assertEqual(li.match_file(P(r"q:\L\W\The Walking Dead Vol. 05 (2006).cbz"), self.idx()), ("W", "w5", 0, "number", None))
        self.assertEqual(li.match_file(P(r"q:\L\W\The Walking Dead 006 (2007).cbr"), self.idx()), ("W", "w6", 0, "number", None))

    def test_one_book_trade_takes_its_file(self):
        p = P(r"q:\L\L\Gwenpool, The Unbelievable v05 - Lost In The Plot (2018) (Digital) (Kileko-Empire).cbr")
        self.assertEqual(li.match_file(p, self.idx()), ("L", "l1", 0, "trade", None))
        self.assertEqual(li.match_file(P(r"q:\L\L\Lost In The Plot.cbz"), self.idx()), ("L", "l1", 0, "trade", None))

    def test_three_column_series_rows_still_build(self):
        self.assertEqual(li.match_file(P(r"q:\L\A\Series A 002 (2020).cbz"), index()), ("A", "a2", 0, "number", None))


class TestEpisodeInIndex(unittest.TestCase):
    def test_a_file_numbered_by_episode_is_its_issue(self):
        idx = li.SeriesIndex.build([("R", "Return to Aldebaran", P(r"q:\L\R"))],
                                   [("R", "r1", 0, "1", "2019-09-01", None, None), ("R", "r2", 0, "2", "2020-08-01", None, None)], {})
        for name, iid in (("Return to Aldebaran - Episode 02 (2020) (digital) (Mr Norrell-Empire).cbr", "r2"),
                          ("Return to Aldebaran, Episode 1 (2019) (digital) (widget-DCP).cbr", "r1")):
            self.assertEqual(li.match_file(P("q:\\L\\R\\" + name), idx), ("R", iid, 0, "number", None))


class TestRunVolumeInIndex(unittest.TestCase):
    def test_v1_issue_files_in_a_mislabelled_trade_series(self):
        idx = li.SeriesIndex.build([("N", "The New Mutants", P(r"q:\L\N"), "trade")],
                                   [("N", "n1", 0, "1", "1983-03-01", None, None),
                                    ("N", "n5", 0, "5", "1983-07-01", None, None)], {})
        self.assertEqual(li.match_file(P(r"q:\L\N\The New Mutants v1 005 (1983).cbr"), idx), ("N", "n5", 0, "number", None))


class TestIndexLearnsTradeVolumes(IndexCase):
    def test_one_book_trade_file_sets_its_volume(self):
        c = sqlite3.connect(self.cat.path)
        c.execute("update series set format = 'trade', name = 'Series B: The Book' where comic_id = 'B'")
        c.execute("delete from issues where comic_id = 'B' and issue_id != (select min(issue_id) from issues where comic_id = 'B' and annual = 0)")
        c.commit()
        iid = c.execute("select issue_id from issues where comic_id = 'B'").fetchone()[0]
        c.close()
        self.put(self.b, "Series B v04 - The Book (2019) (digital).cbz", 3000)
        self.index(roots=(self.lib,)).run_once()
        self.assertEqual(self.cat.filing_info("B", iid, 0)["trade_volume"], 4)
