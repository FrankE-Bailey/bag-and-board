"""Collecting stray variant covers: found by name or folder, matched to their issue, moved into the series."""
import os
import tempfile
import types
import unittest

import catalogue
import filing
import variant_collect
from journal import Journal

SG = "Supergirl - Woman of Tomorrow 001 (2021) (Gary Frank Variant) (Digital) (MikeNY76-Empire).cbz"


class FakeCat:
    def __init__(self, series, issues):
        self.series, self.issues = series, issues  # series: comic_id, name, year, location

    def comics_info(self):
        return {s["comic_id"]: dict(comic_id=s["comic_id"], name=s["name"], year=s["year"]) for s in self.series}

    def index_inputs(self):
        return ([(s["comic_id"], s["name"], s["location"], s.get("format", "comic")) for s in self.series], self.issues, {})


class FakeLib:
    def __init__(self, rows=None):
        self.rows, self.noted = rows or {}, []

    def note(self, issue_id, path, height, comic_id=None, annual=None):
        self.noted.append((issue_id, path, comic_id, annual))

    def roots_now(self):
        return ()

    def forget(self, keys):
        for k in keys:
            self.rows.pop(k, None)

    def wake(self):
        pass


class CollectCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = self.tmp.name
        self.lib_sg = os.path.join(t, "lib", "DC Comics", "Supergirl Woman of Tomorrow", "V2021")
        self.lib_b16 = os.path.join(t, "lib", "DC Comics", "Batman", "V2016")
        for d in (self.lib_sg, self.lib_b16):
            os.makedirs(d)
        self.done = os.path.join(t, "complete")
        self.series = [
            dict(comic_id="sg", name="Supergirl: Woman of Tomorrow", year="2021", location=self.lib_sg),
            dict(comic_id="b40", name="Batman", year="1940", location=os.path.join(t, "lib", "Batman", "V1940")),
            dict(comic_id="b16", name="Batman", year="2016", location=self.lib_b16),
            dict(comic_id="nf", name="No Folder", year="2020", location=""),
        ]
        self.issues = [
            ("sg", "sg1", 0, "1", "2021-12-01", None, None),
            ("sg", "sg2", 0, "2", "2022-01-01", None, None),
            ("b16", "b16_5", 0, "5", "2016-09-01", None, None),
            ("b40", "b40_5", 0, "5", "1941-03-01", None, None),
            ("nf", "nf1", 0, "1", "2020-01-01", None, None),
        ]
        self.cat = FakeCat(self.series, self.issues)
        self.lib = FakeLib()

    def tearDown(self):
        self.tmp.cleanup()

    def put(self, folder, name, data=b"cover", size=None):
        os.makedirs(folder, exist_ok=True)
        p = os.path.join(folder, name)
        with open(p, "wb") as f:
            f.write(data if size is None else b"x" * size)
        return p

    def find(self, folders=None):
        return variant_collect.find(folders or [self.done], self.cat, self.lib)


class TestPickSeries(CollectCase):
    def test_series_by_latest_start_year(self):
        s = [dict(comic_id="b40", name="Batman", year="1940"), dict(comic_id="b16", name="Batman", year="2016")]
        self.assertEqual(variant_collect.pick_series("Batman", 2018, s), ("b16", None))
        self.assertEqual(variant_collect.pick_series("Batman", 1990, s), ("b40", None))

    def test_only_series_started_after_the_file_is_no_match(self):
        s = [dict(comic_id="lo", name="Lore Remastered", year="2025")]
        self.assertEqual(variant_collect.pick_series("Lore Remastered", 2024, s),
                         (None, "no series called Lore Remastered started by 2024"))
        self.assertEqual(variant_collect.pick_series("Lore Remastered", 2025, s), ("lo", None))
        self.assertEqual(variant_collect.pick_series("Lore Remastered", None, s), ("lo", None))

    def test_tie_unmatched(self):
        s = [dict(comic_id="b40", name="Batman", year="1940"), dict(comic_id="b16", name="Batman", year="2016")]
        self.assertEqual(variant_collect.pick_series("Batman", None, s), (None, "2 series called Batman"))
        same = [dict(comic_id="x", name="Batman", year="2016"), dict(comic_id="y", name="Batman", year="2016")]
        self.assertEqual(variant_collect.pick_series("Batman", 2018, same), (None, "2 series called Batman"))

    def test_punctuation_normalised(self):
        s = [dict(comic_id="sg", name="Supergirl: Woman of Tomorrow", year="2021")]
        self.assertEqual(variant_collect.pick_series("Supergirl - Woman of Tomorrow", 2021, s), ("sg", None))

    def test_no_such_series(self):
        self.assertEqual(variant_collect.pick_series("Nope", 2021, self.series), (None, "no series called Nope"))


class TestFind(CollectCase):
    def test_find_matches_and_targets(self):
        p = self.put(os.path.join(self.done, "Supergirl Woman of Tomorrow (2021)", "Variants"), SG)
        out = self.find()
        self.assertEqual(out["unmatched"], [])
        [m] = out["matched"]
        self.assertEqual((m["path"], m["comic_id"], m["issue_id"], m["annual"], m["number"], m["label"]),
                         (p, "sg", "sg1", 0, "1", "Gary Frank Variant"))
        self.assertEqual(m["series"], "Supergirl: Woman of Tomorrow")
        self.assertEqual(m["target"], os.path.join(self.lib_sg, filing.VARIANTS, SG))

    def test_parent_folder_fallback(self):
        p = self.put(os.path.join(self.done, "Supergirl Woman of Tomorrow (2021)", "Variants"),
                     "002 (2022) (Lee Weeks Variant).cbz")
        [m] = self.find()["matched"]
        self.assertEqual((m["path"], m["issue_id"]), (p, "sg2"))

    def test_year_picks_the_run(self):
        self.put(self.done, "Batman 005 (2016) (Tim Sale Variant).cbz")
        [m] = self.find()["matched"]
        self.assertEqual((m["comic_id"], m["issue_id"]), ("b16", "b16_5"))

    def test_preview_touches_nothing(self):
        p = self.put(os.path.join(self.done, "x", "Variants"), SG)
        os.utime(p, (1_000_000, 1_000_000))
        self.find()
        self.assertEqual(os.stat(p).st_mtime, 1_000_000)
        with open(p, "rb") as f:
            self.assertEqual(f.read(), b"cover")
        self.assertFalse(os.path.exists(os.path.join(self.lib_sg, filing.VARIANTS)))

    def test_tied_not_offered(self):
        p = self.put(os.path.join(self.lib_sg, "Variant Covers"), SG)
        import library_index
        self.lib.rows = {library_index._key(p): dict(key=library_index._key(p), issue_id="sg1")}
        out = self.find([os.path.join(self.tmp.name, "lib")])
        self.assertEqual((out["matched"], out["unmatched"]), ([], []))

    def test_full_issues_ignored(self):
        self.put(self.done, "Batman 005 (2016) (digital).cbz", size=30 * 2**20)
        self.assertEqual(self.find(), dict(matched=[], unmatched=[]))

    def test_no_folder_unmatched(self):
        p = self.put(self.done, "No Folder 001 (2020) (Somebody Variant).cbz")
        self.assertEqual(self.find()["unmatched"], [dict(path=p, reason="series has no folder yet")])

    def test_unmatched_says_why(self):
        p = self.put(self.done, "Batman 005 (Tim Sale Variant).cbz")
        self.assertEqual(self.find()["unmatched"], [dict(path=p, reason="2 series called Batman")])
        q = self.put(self.done, "Supergirl - Woman of Tomorrow 009 (2022) (X Variant).cbz")
        self.assertIn(dict(path=q, reason="no #9 in this series"), self.find()["unmatched"])

    def test_missing_folder_reported(self):
        p = self.put(self.done, SG)
        gone = os.path.join(self.tmp.name, "gone")
        out = self.find([gone, self.done])
        self.assertEqual(out["unmatched"], [dict(path=gone, reason="folder not found")])
        self.assertEqual([m["path"] for m in out["matched"]], [p])

    def test_overlapping_folders_list_a_file_once(self):
        self.put(os.path.join(self.done, "a"), SG)
        self.assertEqual(len(self.find([self.done, os.path.join(self.done, "a")])["matched"]), 1)


class TestCollect(CollectCase):
    def setUp(self):
        super().setUp()
        db = os.path.join(self.tmp.name, "app.db")
        catalogue.Catalogue(db)  # the schema the journal lives in
        self.bin = os.path.join(self.tmp.name, "bin")
        os.makedirs(self.bin)
        self.journal = Journal(db, recycle=lambda p: os.replace(p, os.path.join(self.bin, os.path.basename(p))))
        self.filer = filing.Filer(self.cat, self.lib, self.journal, os.path.join(self.tmp.name, "staging"),
                                  lambda: "{series} {number}")

    def items(self):
        return self.find()["matched"]

    def test_apply_moves_one_batch_and_undo_restores(self):
        a = self.put(os.path.join(self.done, "S (2021)", "Variants"), SG, b"one")
        b = self.put(self.done, "Supergirl - Woman of Tomorrow 002 (2022) (Lee Weeks Variant).cbz", b"two")
        out = self.filer.collect_variants(self.items())
        self.assertEqual((out["moved"], out["recycled"], out["skipped"]), (2, 0, []))
        [batch] = self.journal.batches()
        self.assertEqual((batch["id"], batch["kind"], batch["title"]), (out["batch"], "variant", "Collected 2 variant covers"))
        vdir = os.path.join(self.lib_sg, filing.VARIANTS)
        with open(os.path.join(vdir, SG), "rb") as f:
            self.assertEqual(f.read(), b"one")
        self.assertFalse(os.path.exists(a) or os.path.exists(b))
        self.assertEqual(sorted(n[0] for n in self.lib.noted), ["sg1", "sg2"])
        self.assertEqual(self.filer.undo(out["batch"]), [])
        for p, data in ((a, b"one"), (b, b"two")):
            with open(p, "rb") as f:
                self.assertEqual(f.read(), data)
        self.assertFalse(os.path.exists(vdir))

    def test_one_file_title(self):
        self.put(self.done, SG)
        out = self.filer.collect_variants(self.items())
        self.assertEqual(self.journal.batches()[0]["title"], "Collected 1 variant cover")
        self.assertEqual(out["moved"], 1)

    def test_identical_clash_recycles_source(self):
        src = self.put(self.done, SG, b"same")
        dst = self.put(os.path.join(self.lib_sg, filing.VARIANTS), SG, b"same")
        out = self.filer.collect_variants(self.items())
        self.assertEqual((out["moved"], out["recycled"], out["skipped"]), (0, 1, []))
        self.assertFalse(os.path.exists(src))
        self.assertTrue(os.path.exists(os.path.join(self.bin, SG)))
        with open(dst, "rb") as f:
            self.assertEqual(f.read(), b"same")

    def test_clash_different_skipped(self):
        src = self.put(self.done, SG, b"mine")
        dst = self.put(os.path.join(self.lib_sg, filing.VARIANTS), SG, b"theirs")
        out = self.filer.collect_variants(self.items())
        self.assertEqual((out["moved"], out["recycled"], out["batch"]),
                         (0, 0, None))
        self.assertEqual(out["skipped"], [dict(path=src, reason="a different file is already there")])
        for p, data in ((src, b"mine"), (dst, b"theirs")):
            with open(p, "rb") as f:
                self.assertEqual(f.read(), data)
        self.assertEqual(self.journal.batches(), [])

    def test_apply_skips_vanished(self):
        a = self.put(self.done, SG)
        b = self.put(self.done, "Supergirl - Woman of Tomorrow 002 (2022) (Lee Weeks Variant).cbz")
        items = self.items()
        os.remove(a)
        out = self.filer.collect_variants(items)
        self.assertEqual(out["skipped"], [dict(path=a, reason="no longer there")])
        self.assertEqual(out["moved"], 1)
        self.assertFalse(os.path.exists(b))




class TestLockedRows(unittest.TestCase):
    def test_rows_read_under_the_library_lock(self):
        import threading
        seen = []

        class Rows(dict):
            def items(self):
                seen.append(lock.locked())
                return super().items()
        lock = threading.Lock()
        lib = types.SimpleNamespace(rows=Rows(), lock=lock)
        cat = types.SimpleNamespace(comics_info=lambda: {}, index_inputs=lambda: ([], [], {}))
        variant_collect.find([], cat, lib)
        self.assertEqual(seen, [True])


class TestOneBookTrade(CollectCase):
    def test_a_variant_is_never_the_one_book_trade(self):
        lore = os.path.join(self.tmp.name, "lib", "Image", "Lore Remastered", "V2025")
        os.makedirs(lore)
        self.series.append(dict(comic_id="lo", name="Lore Remastered", year="2025", location=lore, format="trade"))
        self.issues.append(("lo", "lo1", 0, "1", "2025-04-01", None, None))
        self.put(self.done, "Lore Remastered 002 (2025) (Ashley Wood Pumpkin Variant) (Digital).cbz")
        r = self.find()
        self.assertEqual(r["matched"], [])
        self.assertEqual(len(r["unmatched"]), 1)


class TestCount(unittest.TestCase):
    def test_counted_once_a_day_and_kept(self):
        from variant_collect import Count

        class Cat(dict):
            def settings_get(self, k, d=None):
                return self.get(k, d)

            def settings_set(self, k, v):
                self[k] = v
        now, walks, cat = [1000.0], [], Cat()

        def find_all():
            walks.append(1)
            return {"matched": [1, 2, 3], "unmatched": [4]}
        c = Count(cat, find_all, wall=lambda: now[0])
        self.assertIsNone(c.get())
        c.run_if_due()
        c.run_if_due()
        self.assertEqual((c.get(), len(walks)), ({"count": 3, "at": 1000.0}, 1))
        c.saw(1)
        self.assertEqual(Count(cat, find_all).get()["count"], 1)
        now[0] += 86401
        c.run_if_due()
        self.assertEqual((c.get()["count"], len(walks)), (3, 2))


class TestFolders(unittest.TestCase):
    def test_saved_else_the_librarys_own(self):
        f = variant_collect.folders
        self.assertEqual(f(None, ("X:/a", "X:/b"), ("X:/b", "X:/c")), ["X:/a", "X:/b", "X:/c"])  # roots come as a tuple
        self.assertEqual(f([], ["X:/a"]), ["X:/a"])
        self.assertEqual(f(["X:/mine"], ("X:/a",), ("X:/c",)), ["X:/mine"])


if __name__ == "__main__":
    unittest.main()
