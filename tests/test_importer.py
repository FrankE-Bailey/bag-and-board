import os
import unittest

import comicvine
import importer
import journal as journal_mod
import library_index as li
from activity import Activity
from journal import Journal
from tests.test_unmatched import FoldersCase
from tests.test_unmatched import vol as uvol
from tests.paths import P


def files(*names, folder=P("Q:\\Comics\\Image\\Saga")):
    return [{"path": os.path.join(folder, n), "size": 1000 + i} for i, n in enumerate(names)]


def vol(vid, name, year, issues=60, publisher="Image", deck=None):
    return {"volume_id": vid, "name": name, "start_year": year, "issues": issues, "publisher": publisher,
            "deck": deck, "cover_url": None}


def cvi(iid, num, date="2012-03-01"):
    return {"issue_id": iid, "number": num, "cover_date": date, "store_date": None, "cover_url": None}


class TestGuess(unittest.TestCase):
    def test_clean_folder_name(self):
        self.assertEqual(importer.clean_name("Saga (2012) (Digital) [Empire]"), "Saga")
        self.assertEqual(importer.clean_name("Hellblazer Vol 2"), "Hellblazer")
        self.assertEqual(importer.clean_name("Batman V2016"), "Batman")
        self.assertEqual(importer.clean_name("  "), "")

    def test_name_from_files_when_most_agree(self):
        fs = files("Saga 001 (2012).cbz", "Saga 002 (2012).cbz", "Saga 003 (2013).cbz", folder=P("Q:\\Comics\\Image\\stuff"))
        g = importer.guess(P("Q:\\Comics\\Image\\stuff"), fs)
        self.assertEqual((g["name"], g["year"], g["highest"], g["count"]), ("Saga", "2012", 3, 3))
        self.assertIn("image", g["above"])

    def test_name_from_folder_when_files_disagree(self):
        fs = files("Alpha 001.cbz", "Beta 002.cbz", "Gamma 003.cbz", folder=P("Q:\\Comics\\Image\\Saga (2012)"))
        g = importer.guess(P("Q:\\Comics\\Image\\Saga (2012)"), fs)
        self.assertEqual((g["name"], g["year"]), ("Saga", "2012"))

    def test_volume_folder_uses_parent(self):
        g = importer.guess(P("Q:\\Comics\\DC\\Batman\\V2016"), files("001.cbz", folder=P("Q:\\Comics\\DC\\Batman\\V2016")))
        self.assertEqual((g["name"], g["year"]), ("Batman", "2016"))

    def test_trade_files_agree_once_vol_and_tpb_come_off(self):
        f = P("Q:\\Comics\\Wildstorm\\Planetary\\Trade Paperbacks")
        fs = files(*["Planetary Vol %d TPB (%d) (Digital) (DR & Quinch-Empire).cbr" % (n, y)
                     for n, y in ((1, 2000), (2, 2001), (3, 2004), (4, 2010))], folder=f)
        g = importer.guess(f, fs)
        self.assertEqual((g["name"], g["year"], g["collected"]), ("Planetary", "2000", True))

    def test_generic_folder_names_use_the_parent(self):
        for leaf in ("Trade Paperbacks", "TPB", "Annuals", "new", "Misc"):
            f = P("Q:\\Comics\\Wildstorm\\Planetary\\") + leaf
            g = importer.guess(f, files("a.cbz", "b.cbz", folder=f))
            self.assertEqual(g["name"], "Planetary", leaf)

    def test_fingerprint_changes_with_files(self):
        a = files("Saga 001.cbz", "Saga 002.cbz")
        self.assertEqual(importer.fingerprint(a), importer.fingerprint(list(reversed(a))))
        self.assertNotEqual(importer.fingerprint(a), importer.fingerprint(a[:1]))


class TestScore(unittest.TestCase):
    G = {"name": "Saga", "year": "2012", "highest": 54, "collected": False, "above": {"image", "comics"}}

    def test_full_marks(self):
        self.assertEqual(importer.score(vol("1", "Saga", "2012", 60), self.G), 40 + 35 + 15 + 10 + 5)

    def test_parts(self):
        self.assertEqual(importer.score(vol("1", "Saga", "2013", 60), self.G), 40 + 30 + 15 + 10 + 5)
        self.assertEqual(importer.score(vol("1", "Saga", "2009", 10), self.G), 40 + 10 + 5)
        self.assertEqual(importer.score(vol("1", "Saga Deluxe", "2012", 60, publisher="Other"), self.G), 35 + 15 + 5)
        trade = vol("1", "Saga", "2012", 60, deck="Collects issues 1-6")
        self.assertEqual(importer.score(trade, dict(self.G, collected=True)), 105)

    def test_preview_counts_files_matching_the_volume(self):
        fs = files("Saga 001 (2012).cbz", "Saga 002 (2012).cbz", "Saga 099 (2012).cbz", "notes.cbz")
        self.assertEqual(importer.preview(vol("1", "Saga", "2012"), [cvi("a", "1"), cvi("b", "2"), cvi("c", "3")], fs), 2)

    def test_preview_ignores_files_of_another_series_in_the_folder(self):
        names = ["Marvel Zombies %03d (2006).cbz" % n for n in range(1, 6)]
        for other, y in (("Marvel Zombies 2", 2007), ("Marvel Zombies 3", 2008), ("Marvel Zombies Return", 2009)):
            names += ["%s %03d (%d).cbz" % (other, n, y) for n in range(1, 6)]
        fs = files(*names, folder=P("Q:\\Comics\\Marvel\\Marvel Zombies"))
        issues = [cvi("mz%d" % n, str(n)) for n in range(1, 6)]
        n = importer.preview(vol("1", "Marvel Zombies", "2006", 5, publisher="Marvel"), issues, fs)
        self.assertEqual(n, 5)
        self.assertNotEqual(importer.confidence([(105, n)], len(fs)), "sure")

    def test_preview_one_issue_trade_does_not_claim_every_file(self):
        fs = files("Saga 001 (2012).cbz", "Paper Girls 001 (2015).cbz", "Monstress 001 (2015).cbz")
        self.assertEqual(importer.preview(vol("9", "Saga", "2012", 1), [cvi("t", "1")], fs), 1)

    def test_preview_takes_vol_and_tpb_off_file_names(self):
        fs = files("Planetary Vol 1 TPB (2000).cbr", "Planetary Vol 2 TPB (2001).cbr", folder=P("Q:\\Planetary\\Trade Paperbacks"))
        self.assertEqual(importer.preview(vol("5", "Planetary", "2000", 4, deck="Collects issues"), [cvi("p1", "1"), cvi("p2", "2")], fs), 2)

    def test_confidence(self):
        c = importer.confidence
        self.assertEqual(c([(105, 38), (40, 0)], 40), "sure")
        self.assertEqual(c([(105, 30), (40, 0)], 40), "likely")  # under 80 % of files
        self.assertEqual(c([(85, 40), (75, 40)], 40), "likely")  # not 15 ahead
        self.assertEqual(c([(85, 40)], 40), "sure")
        self.assertEqual(c([(55, 40)], 40), "unsure")
        self.assertEqual(c([], 40), "unsure")


class ImporterCase(FoldersCase):
    def setUp(self):
        super().setUp()
        self.now = [5000.0]
        self.feed = Activity()
        self.busy = set()
        self.auto = [True]
        self.journal = Journal(self.cat.path, recycle=self.recycled.append)
        self.imp = importer.Importer(self.cat, self.stub, self.ix, self.journal, self.svc, lambda: (self.lib,),
                                     self.feed, busy_fn=lambda cid: cid in self.busy, auto_fn=lambda: self.auto[0],
                                     clock=lambda: self.now[0])
        self.journal.unimport, self.journal.check_undo = self.imp.unimport, self.imp.check_undo
        self.journal.unimport_many = self.imp.unimport_many

    @property
    def recycled(self):
        if not hasattr(self, "_recycled"):
            self._recycled = []
        return self._recycled

    def run_queue(self):
        while self.imp.step():
            pass


class TestImporter(ImporterCase):
    def test_new_folder_is_guessed_and_imported_when_sure(self):
        self.imp.after_pass()
        self.assertEqual(self.imp.status()["queue"], 1)  # Groo only: the others are explained by the catalogue
        self.run_queue()
        self.assertIn("2", self.cat.comics_info())
        self.assertEqual(self.cat.import_guess(li._key(self.groo))["guess"]["confidence"], "sure")
        self.assertEqual(self.unmatched_in(self.groo), [])
        statuses = {i["issue_id"]: i["status"] for i in self.cat.gallery("2", "2026-12-25", True)}
        self.assertEqual(statuses, {"g1": "Have", "g2": "Skipped"})  # #2's only file is a variant cover
        [b] = [b for b in self.journal.batches() if b["kind"] == "import"]
        self.assertEqual([e["op"] for e in b["entries"]], ["import"])
        self.assertTrue(any("automatically" in e["msg"] for e in self.feed.since(0)))
        self.assertEqual(self.imp.status()["recent"][0]["id"], b["id"])

    def test_nothing_new_nothing_queued(self):
        self.imp.after_pass()
        self.run_queue()
        searches = self.stub.searches
        self.imp.after_pass()
        self.run_queue()
        self.assertEqual(self.stub.searches, searches)

    def test_auto_off_only_guesses(self):
        self.auto[0] = False
        self.imp.after_pass()
        self.run_queue()
        self.assertNotIn("2", self.cat.comics_info())
        self.assertEqual(self.imp.guess_for(self.groo)["confidence"], "sure")

    def test_not_sure_waits(self):
        self.stub.search_volumes = lambda name, limit=20, priority="user": [
            uvol("2", "Groo", "1985", "Epic", 2), uvol("8", "Groo", "1985", "Epic", 2)]
        self.imp.after_pass()
        self.run_queue()
        self.assertNotIn("2", self.cat.comics_info())
        self.assertEqual(self.imp.guess_for(self.groo)["confidence"], "likely")  # two alike: not 15 ahead

    def test_busy_keeps_it_queued_and_waits(self):
        def busy(*a, **k):
            raise comicvine.ComicVineBusy("budget")
        self.stub.search_volumes = busy
        self.imp.after_pass()
        self.assertFalse(self.imp.step())
        self.assertEqual(self.imp.status()["queue"], 1)
        self.assertFalse(self.imp.step())  # waiting: not asked again at once
        self.now[0] += importer.BUSY_WAIT
        del self.stub.search_volumes
        self.run_queue()
        self.assertIn("2", self.cat.comics_info())

    def test_error_is_kept_and_retried_a_day_later(self):
        def broken(*a, **k):
            raise comicvine.ComicVineError("ComicVine: bad reply")
        self.stub.search_volumes = broken
        self.imp.after_pass()
        self.run_queue()
        g = self.cat.import_guess(li._key(self.groo))
        self.assertEqual((g["state"], g["error"]), ("error", "ComicVine: bad reply"))
        del self.stub.search_volumes
        self.imp.after_pass()
        self.assertEqual(self.imp.status()["queue"], 0)
        self.now[0] += importer.RETRY_AFTER
        self.imp.after_pass()
        self.assertEqual(self.imp.status()["queue"], 1)

    def test_undo_takes_the_series_out_and_it_isnt_imported_again(self):
        self.imp.after_pass()
        self.run_queue()
        [b] = [b for b in self.journal.batches() if b["kind"] == "import"]
        self.assertEqual(self.journal.undo(b["id"]), [])
        self.assertNotIn("2", self.cat.comics_info())
        self.assertEqual(len(self.unmatched_in(self.groo)), 2)
        searches = self.stub.searches
        self.imp.after_pass()
        self.run_queue()
        self.assertNotIn("2", self.cat.comics_info())
        self.assertEqual(self.stub.searches, searches)

    def test_undo_refused_while_downloading_or_after_filing(self):
        self.imp.after_pass()
        self.run_queue()
        [b] = [b for b in self.journal.batches() if b["kind"] == "import"]
        self.busy.add("2")
        with self.assertRaises(journal_mod.UndoRefused) as e:
            self.journal.undo(b["id"])
        self.assertIn("being downloaded", str(e.exception))
        self.busy.clear()
        self.now[0] += 10
        f = self.journal.batch("file", "Filed Groo #3")
        staged = self.put(os.path.join(self.tmp.name, "stage"), "Groo 003.cbz")
        self.journal.move(f, staged, os.path.join(self.groo, "Groo 003.cbz"))
        with self.assertRaises(journal_mod.UndoRefused) as e:
            self.journal.undo(b["id"])
        self.assertIn("filed into", str(e.exception))
        self.assertIn("2", self.cat.comics_info())

    def test_undo_sticks_without_a_saved_guess(self):
        self.auto[0] = False
        out = self.imp.import_folder(self.groo, "2", None)  # by hand, before any guess was saved
        self.assertEqual(self.journal.undo(out["batch"]), [])
        self.auto[0] = True
        self.imp.after_pass()
        self.run_queue()
        self.assertNotIn("2", self.cat.comics_info())

    def test_undo_of_a_series_with_no_folder(self):  # Import from Mylar brings series Mylar never gave a folder
        self.cat.add_series("77", "Folderless", 2001, "Pub", None, None)
        b = self.journal.batch("import", "Imported 1 series from Mylar")
        self.journal.imported_many(b, [("77", "")])
        self.assertEqual(self.journal.undo(b), [])
        self.assertNotIn("77", self.cat.comics_info())
        self.assertIsNone(self.cat.import_guess(importer._key("")))  # no stray "undone" guess for a blank folder

    def test_undo_many_at_once(self):
        self.cat.add_series("77", "One", 2001, "Pub", self.groo, None)
        self.cat.add_series("78", "Two", 2002, "Pub", None, None)
        self.assertEqual(self.imp.unimport_many([{"comic_id": "77", "folder": self.groo},
                                                 {"comic_id": "78", "folder": ""}]), [])
        info = self.cat.comics_info()
        self.assertNotIn("77", info)
        self.assertNotIn("78", info)
        self.assertEqual(self.cat.import_guess(importer._key(self.groo))["state"], "undone")  # never auto-imported back
        self.assertIsNone(self.cat.import_guess(importer._key("")))

    def test_undo_sticks_when_the_folder_was_already_queued(self):
        self.imp.after_pass()
        self.run_queue()
        [b] = [b for b in self.journal.batches() if b["kind"] == "import"]
        self.assertEqual(self.journal.undo(b["id"]), [])
        key = li._key(self.groo)
        folder, files = self.imp._add_folders()[key]
        self.imp._queue[key] = (folder, files, False)  # queued before the undo landed
        self.run_queue()
        self.assertNotIn("2", self.cat.comics_info())
        self.assertEqual(self.cat.import_guess(key)["state"], "undone")

    def test_undo_refused_after_filing_into_the_series_new_folder(self):
        self.imp.after_pass()
        self.run_queue()
        [b] = [b for b in self.journal.batches() if b["kind"] == "import"]
        moved = os.path.join(self.lib, "Epic", "Groo Moved")
        self.cat._write(lambda c: c.execute("update series set location = ? where comic_id = '2'", (moved,)))
        self.now[0] += 10
        f = self.journal.batch("file", "Filed Groo #3")
        staged = self.put(os.path.join(self.tmp.name, "stage"), "Groo 003.cbz")
        self.journal.move(f, staged, os.path.join(moved, "Groo 003.cbz"))
        with self.assertRaises(journal_mod.UndoRefused):
            self.journal.undo(b["id"])

    def test_a_library_root_is_never_a_series_folder(self):
        self.assertFalse(self.imp._auto_ok(self.lib, {"confidence": "sure", "best": "77"}))
        with self.assertRaises(importer.ImportError_) as e:
            self.imp.import_folder(self.lib, "2", None)
        self.assertEqual(e.exception.status, 400)

    def test_unreachable_comicvine_waits_instead_of_failing(self):
        def down(*a, **k):
            raise comicvine.ComicVineUnreachable("ComicVine didn't answer")
        self.stub.search_volumes = down
        self.imp.after_pass()
        self.assertFalse(self.imp.step())
        self.assertEqual(self.imp.status()["queue"], 1)
        g = self.cat.import_guess(li._key(self.groo))
        self.assertTrue(g is None or g["state"] != "error")

    def test_import_by_hand_with_wanted_missing(self):
        self.auto[0] = False
        self.imp.after_pass()
        self.run_queue()
        out = self.imp.import_folder(self.groo, "2", None, want_missing=True)
        self.assertIn("Groo", out["message"])
        self.assertEqual((out["matched"], out["left"]), (2, []))
        self.assertTrue(out["batch"])
        with self.assertRaises(importer.ImportError_) as e:
            self.imp.import_folder(self.groo, "2", None)
        self.assertEqual(e.exception.status, 409)

    def test_import_sure(self):
        self.auto[0] = False
        self.imp.after_pass()
        self.run_queue()
        out = self.imp.import_sure()
        self.assertEqual(out["imported"], 1)
        self.assertIn("2", self.cat.comics_info())
        self.assertEqual(self.imp.import_sure()["imported"], 0)


class TestImportFrom(ImporterCase):
    def setUp(self):
        super().setUp()
        self.outside = os.path.join(self.tmp.name, "Elsewhere")
        self.src_folder = os.path.join(self.outside, "Groo stuff (1985)")
        self.a = self.write(self.src_folder, "Groo 001 (1985).cbz", b"one" * 100)
        self.b = self.write(self.src_folder, "Groo 002 (1985).cbz", b"two" * 100)
        self.write(os.path.join(self.outside, "empty"), "readme.txt", b"x")
        # the library's own Groo folder is out of the way, so the volume isn't already imported
        self.auto[0] = False

    def write(self, folder, name, data):
        os.makedirs(folder, exist_ok=True)
        p = os.path.join(folder, name)
        with open(p, "wb") as f:
            f.write(data)
        return p

    def test_scan_guesses_folders(self):
        out = self.imp.scan(self.outside)
        self.assertEqual([f["folder"] for f in out["folders"]], [self.src_folder])
        self.run_queue()
        self.assertEqual(self.imp.scan_result(self.outside)["folders"][0]["guess"]["confidence"], "sure")

    def test_scan_needs_a_folder(self):
        with self.assertRaises(importer.ImportError_) as e:
            self.imp.scan(os.path.join(self.tmp.name, "nope"))
        self.assertEqual(e.exception.status, 400)

    def test_copy_in_then_originals(self):
        self.imp.scan(self.outside)
        self.run_queue()
        out = self.imp.copy_in(self.src_folder, "2", None, False)
        target = os.path.join(self.lib, "Epic", "Groo", "V1985")
        self.assertEqual(out["copied"], 2)
        self.assertEqual(out["skipped"], [])
        with open(os.path.join(target, "Groo 001 (1985).cbz"), "rb") as f:
            self.assertEqual(f.read(), b"one" * 100)
        self.assertTrue(os.path.isfile(self.a))
        self.assertEqual({r[0]: r[2] for r in self.cat.index_inputs()[0]}["2"], target)
        done = self.imp.originals(out["batch"])
        self.assertEqual(done["recycled"], 2)
        self.assertEqual(sorted(self.recycled), sorted([self.a, self.b]))

    def test_copy_in_beside_a_series_of_the_same_name(self):
        taken = os.path.join(self.lib, "Epic", "Groo", "V1985")
        self.cat.add_series("77", "Groo", "1985", "Epic", taken, None)
        self.imp.scan(self.outside)
        self.run_queue()
        out = self.imp.copy_in(self.src_folder, "2", "trade", False)
        self.assertEqual(out["target"], os.path.join(self.lib, "Epic", "Groo TPB", "V1985"))
        self.assertEqual({r[0]: r[2] for r in self.cat.index_inputs()[0]}["77"], taken)

    def test_scan_refuses_a_folder_holding_the_library(self):
        with self.assertRaises(importer.ImportError_) as e:
            self.imp.scan(self.tmp.name)  # the library is inside it
        self.assertEqual(e.exception.status, 400)

    def test_undone_copy_in_with_kept_copies_isnt_imported_again(self):
        self.imp.scan(self.outside)
        self.run_queue()
        out = self.imp.copy_in(self.src_folder, "2", None, False)
        os.remove(self.a)
        os.remove(self.b)  # originals gone: the undo keeps the copies
        self.journal.undo(out["batch"])
        self.ix.run_once()
        self.auto[0] = True
        self.imp.after_pass()
        self.run_queue()
        self.assertNotIn("2", self.cat.comics_info())

    def test_originals_compare_bytes_not_sizes(self):
        self.imp.scan(self.outside)
        self.run_queue()
        out = self.imp.copy_in(self.src_folder, "2", None, False)
        with open(os.path.join(out["target"], "Groo 002 (1985).cbz"), "wb") as f:
            f.write(b"TWO" * 100)  # same size, other bytes
        with self.assertRaises(importer.ImportError_):
            self.imp.originals(out["batch"])
        self.assertEqual(self.recycled, [])

    def test_originals_on_a_network_share_stay(self):
        self.imp.scan(self.outside)
        self.run_queue()
        out = self.imp.copy_in(self.src_folder, "2", None, False)
        was = importer._on_network
        importer._on_network = lambda p: True
        try:
            with self.assertRaises(importer.ImportError_) as e:
                self.imp.originals(out["batch"])
        finally:
            importer._on_network = was
        self.assertIn("network", e.exception.message)
        self.assertEqual(self.recycled, [])


class TestFoldersPage(ImporterCase):
    """The Unmatched folders page, with the importer behind it."""
    def setUp(self):
        super().setUp()
        self.auto[0] = False
        self.svc.importer = self.imp

    def test_plans_carry_the_guess(self):
        plans = {li._key(p["folder"]): p for p in self.svc.folders()["folders"]}
        self.assertIsNone(plans[li._key(self.groo)]["guess"])
        self.imp.after_pass()
        self.run_queue()
        g = {li._key(p["folder"]): p for p in self.svc.folders()["folders"]}[li._key(self.groo)]["guess"]
        self.assertEqual((g["state"], g["confidence"], g["matched"], g["count"], g["best"]["volume_id"]),
                         ("done", "sure", 2, 2, "2"))
        self.assertNotIn("candidates", g)

    def test_cv_answers_from_the_guess(self):
        self.imp.after_pass()
        self.run_queue()
        searches = self.stub.searches
        r = self.svc.cv(self.groo)
        self.assertEqual((r["best"], [v["volume_id"] for v in r["results"]]), ("2", ["2", "9"]))
        self.assertEqual(self.stub.searches, searches)
        self.svc.cv(self.groo, "Groo the Wanderer")  # a name typed by hand still asks ComicVine
        self.assertEqual(self.stub.searches, searches + 1)

    def test_add_goes_through_the_importer(self):
        r = self.svc.apply({"path": self.groo, "action": "add", "volume_id": "2", "want_missing": True})
        self.assertTrue(r["batch"])
        self.assertEqual(self.journal.kind_of(r["batch"]), "import")
        statuses = {i["issue_id"]: i["status"] for i in self.cat.gallery("2", "2026-12-25", True)}
        self.assertEqual(statuses, {"g1": "Have", "g2": "Wanted"})


if __name__ == "__main__":
    unittest.main()


class TestDownloading(unittest.TestCase):
    def test_a_download_counts_until_it_is_filed(self):
        d = importer.downloading
        self.assertTrue(d([{"comic_id": "2", "state": "downloading", "filed": False}], "2"))
        self.assertTrue(d([{"comic_id": "2", "state": "finished", "filed": False}], "2"))  # done, not filed yet
        self.assertFalse(d([{"comic_id": "2", "state": "finished", "filed": True}], "2"))
        self.assertFalse(d([{"comic_id": "2", "state": "failed", "filed": False}], "2"))
        self.assertFalse(d([{"comic_id": "3", "state": "downloading", "filed": False}], "2"))
