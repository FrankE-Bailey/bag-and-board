"""Planning how to match a whole unmatched folder to a series."""
import os
import tempfile
import unittest

import catalogue
import library_index as li
from editing import EditError, Editor
from journal import Journal
from unmatched import ApplyError, UnmatchedFolders, best_volume, folder_identity, folder_plan, order_plans
from tests.paths import P, same_whatever_the_case

PROV = P(r"q:\L\Avatar Press\Providence\V2015")
IMAGE_INV = P(r"q:\L\Image\Invincible\V2003")
SKYBOUND_INV = P(r"q:\L\Skybound\Invincible\V2003")
MEGA_1990 = P(r"q:\L\Rebellion\Megazine\V1990")
ZOT = P(r"q:\L\Eclipse\Zot\V1984")
BROWN = P(r"q:\L\Little Brown & Co\The Adventures of Tintin (1974)")

SERIES = {
    "PROV": {"name": "Providence", "year": "2015", "publisher": "Avatar Press", "location": PROV},
    "INV": {"name": "Invincible", "year": "2003", "publisher": "Image", "location": IMAGE_INV},
    "MEGA92": {"name": "Megazine", "year": "1992", "publisher": "Rebellion", "location": P(r"q:\L\Rebellion\Megazine\V1992")},
    "ZOT": {"name": "Zot", "year": "1984", "publisher": "Eclipse", "location": ZOT},
    "TIN": {"name": "The Adventures of Tintin", "year": "1974", "publisher": "Little Brown & Co",
            "location": P("q:/L/Little Brown & Co./The Adventures of Tintin (1974)")},
}
SERIES_ROWS = [(c, s["name"], s["location"]) for c, s in SERIES.items()]
ISSUES = [("PROV", "p%d" % n, 0, str(n), "2015-01-01", None, None) for n in range(1, 13)]
ISSUES += [("INV", "i%d" % n, 0, str(n), "2003-01-01", None, None) for n in range(1, 4)]
ISSUES += [("MEGA92", "m%d" % n, 0, str(n), "1992-01-01", None, None) for n in range(1, 4)]
ISSUES += [("ZOT", "z1", 0, "1", "1984-01-01", None, None)]
ISSUES += [("TIN", "t1", 0, "1", "1974-01-01", None, None)]
IDX = li.SeriesIndex.build(SERIES_ROWS, ISSUES, {})


def files(folder, names, reason="folder isn't a series"):
    return [{"path": os.path.join(folder, n), "size": 10, "reason": reason} for n in names]


def prov_files(n):
    return files(PROV, ["Providence %03d (2015).cbz" % i for i in range(1, n + 1)])


class TestIdentity(unittest.TestCase):
    def test_identity(self):
        self.assertEqual(folder_identity(P(r"q:\L\Avatar Press\Providence\V2015")), ("Providence", "2015", "Avatar Press"))
        self.assertEqual(folder_identity(P(r"q:\L\Fantagraphics\Omaha the Cat Dancer\v1994")),
                         ("Omaha the Cat Dancer", "1994", "Fantagraphics"))
        self.assertEqual(folder_identity(P(r"q:\L\Little Brown & Co\The Adventures of Tintin (1974)")),
                         ("The Adventures of Tintin", "1974", "Little Brown & Co"))
        self.assertEqual(folder_identity(P(r"q:\L\Heavy Metal\Heavy Metal Magazine\V1977\new")), ("new", None, "V1977"))

    def test_nothing_above(self):
        self.assertEqual(folder_identity("Providence"), ("Providence", None, None))
        self.assertEqual(folder_identity(os.path.join(os.path.abspath(os.sep), "Providence (2015)")), ("Providence", "2015", None))


class TestPlan(unittest.TestCase):
    def test_linked_folder_is_a_rematch(self):
        p = folder_plan(PROV, prov_files(12), IDX, SERIES)
        self.assertEqual((p["action"], p["confidence"], p["paired"], p["count"]), ("rematch", "high", 12, 12))
        self.assertIsNone(p["pinned_from"])
        self.assertEqual(p["suggestion"]["comic_id"], "PROV")

    @same_whatever_the_case
    def test_linked_folder_spelled_differently(self):
        folder = P(r"Q:\l\LITTLE BROWN & CO.\The Adventures of Tintin (1974)")
        p = folder_plan(folder, files(folder, ["The Adventures of Tintin 001 (1974).cbz"]), IDX, SERIES)
        self.assertEqual((p["action"], p["suggestion"]["comic_id"]), ("rematch", "TIN"))

    def test_series_elsewhere_is_a_link(self):
        p = folder_plan(SKYBOUND_INV, files(SKYBOUND_INV, ["Invincible 001.cbz", "Invincible 002.cbz", "Invincible 003.cbz"]),
                        IDX, SERIES)
        self.assertEqual((p["action"], p["suggestion"]["comic_id"], p["pinned_from"]), ("link", "INV", IMAGE_INV))
        self.assertEqual(p["confidence"], "high")

    def test_other_year_is_medium(self):
        fs = files(MEGA_1990, ["Megazine 001.cbz", "Megazine 002.cbz"])
        p = folder_plan(MEGA_1990, fs, IDX, SERIES)
        self.assertEqual((p["action"], p["confidence"]), ("link", "medium"))

    def test_no_series_is_add(self):
        folder = P(r"q:\L\Epic\Groo\V1985")
        p = folder_plan(folder, files(folder, ["Groo 1.cbz", "Groo 2.cbz", "Groo Special.cbz"]), IDX, SERIES)
        self.assertEqual((p["action"], p["suggestion"], p["confidence"]), ("add", None, "low"))
        self.assertEqual([x["number"] for x in p["pairs"]], ["1", "2", None])
        self.assertEqual((p["name"], p["year"], p["publisher"], p["paired"]), ("Groo", "1985", "Epic", 0))

    def test_pairs_flag_conflicts_and_reasons(self):
        fs = files(PROV, ["Providence 001.cbz", "Providence 001 (c2c).cbr", "Providence Extra.cbz", "Providence 002.cbz"])
        p = folder_plan(PROV, fs, IDX, SERIES)
        a, b, c, d = p["pairs"]
        self.assertEqual((a["issue_id"], a["conflict"], b["conflict"]), ("p1", True, True))
        self.assertEqual((d["issue_id"], d["conflict"]), ("p2", False))
        self.assertEqual(c, {"path": fs[2]["path"], "size": 10, "reason": "no issue number in the name"})
        self.assertEqual(p["paired"], 3)

    def test_forced_series(self):
        fs = files(MEGA_1990, ["Megazine 001.cbz"])
        p = folder_plan(MEGA_1990, fs, IDX, SERIES, comic_id="MEGA92")
        self.assertEqual(p["suggestion"]["comic_id"], "MEGA92")

    def test_linked_with_odd_files_is_files(self):
        fs = files(ZOT, ["Zot 001.cbz"]) + files(ZOT, ["Zot 000.5.cbz"], "no #0.5 in this series")
        p = folder_plan(ZOT, fs, IDX, SERIES)
        self.assertEqual(p["action"], "files")
        self.assertEqual(p["confidence"], "medium")

    def test_owner_beats_name_candidates(self):
        series = dict(SERIES, OTHER={"name": "Providence", "year": "2015", "publisher": "Avatar Press", "location": P(r"q:\L\Else")})
        idx = li.SeriesIndex.build(SERIES_ROWS + [("OTHER", "Providence", P(r"q:\L\Else"))], ISSUES, {})
        self.assertEqual(folder_plan(PROV, prov_files(2), idx, series)["suggestion"]["comic_id"], "PROV")

    def test_subfolder_of_the_series_folder_is_files_never_link(self):
        home = P(r"q:\L\Heavy Metal\Heavy Metal Magazine\V1977")
        series = dict(SERIES, HM={"name": "Heavy Metal Magazine", "year": "1977", "publisher": "Heavy Metal", "location": home})
        issues = ISSUES + [("HM", "h%d" % n, 0, str(n), "1977-01-01", None, None) for n in (1, 2)]
        idx = li.SeriesIndex.build(SERIES_ROWS + [("HM", "Heavy Metal Magazine", home)], issues, {})
        folder = os.path.join(home, "new")
        fs = files(folder, ["Heavy Metal Magazine 001.cbz", "Heavy Metal Magazine 002.cbz", "Heavy Metal Magazine 009.cbz"],
                   "not in its series folder")
        p = folder_plan(folder, fs, idx, series)
        self.assertEqual((p["action"], p["suggestion"]["comic_id"], p["pinned_from"]), ("files", "HM", None))
        self.assertEqual([x.get("issue_id") for x in p["pairs"]], ["h1", "h2", None])
        if os.path.normcase("A") == "a":
            upper = folder_plan(os.path.join(home.upper(), "NEW"), fs, idx, series)
            self.assertEqual(upper["action"], "files")
        # a sibling whose name only starts like the series folder is still a link
        sib = home + " extra"
        p = folder_plan(sib, files(sib, ["Heavy Metal Magazine 001.cbz"]), idx, series)
        self.assertEqual(p["action"], "link")

    def test_catalogue_name_with_an_accent(self):
        folder = P(r"q:\L\Epic\Sergio Aragones Groo the Wanderer\V1985")
        series = dict(SERIES, GROO={"name": "Sergio Aragonés Groo the Wanderer", "year": "1985", "publisher": "Marvel",
                                    "location": None})
        p = folder_plan(folder, files(folder, ["Sergio Aragones Groo the Wanderer 001.cbz"]), IDX, series)
        self.assertEqual((p["action"], p["suggestion"]["comic_id"]), ("link", "GROO"))

    def test_name_from_files_when_folder_name_is_unknown(self):
        folder = P(r"q:\L\Misc\stuff")
        p = folder_plan(folder, files(folder, ["Invincible 001.cbz", "Invincible 002.cbz"]), IDX, SERIES)
        self.assertEqual((p["action"], p["suggestion"]["comic_id"], p["confidence"]), ("link", "INV", "medium"))


def vol(vid, name, year, publisher, issues=1):
    return {"volume_id": vid, "name": name, "start_year": year, "publisher": publisher, "issues": issues,
            "cover_url": None, "deck": None}


class TestBestVolume(unittest.TestCase):
    RS = [vol("1", "Groo the Wanderer", 1982, "Pacific"), vol("2", "Sergio Aragones Groo the Wanderer", 1985, "Epic"),
          vol("3", "Sergio Aragones Groo the Wanderer", 1985, "Marvel")]

    def test_best_volume(self):
        self.assertEqual(best_volume(self.RS, "Sergio Aragones Groo the Wanderer", "1985", "Epic"), "2")
        self.assertIsNone(best_volume(self.RS, "Cheval Noir", "1989", "Dark Horse Comics"))
        self.assertEqual(best_volume(self.RS[:1], "Groo the Wanderer", None, None), "1")

    def test_year_beats_publisher_and_publisher_may_be_contained(self):
        rs = [vol("a", "Zot", "1984", "Eclipse"), vol("b", "Zot", "1990", "Dark Horse Comics", 99)]
        self.assertEqual(best_volume(rs, "Zot", "1990", "Dark Horse"), "b")
        self.assertEqual(best_volume(rs, "Zot", "1984", "Dark Horse"), "a")

    def test_accents_are_folded(self):
        # the folder drops the accent ComicVine keeps: "Aragones" / "Aragonés"
        rs = [vol("3508", "Sergio Aragonés Groo the Wanderer", "1985", "Marvel", 120),
              vol("50872", "Sergio Aragones' Groo The Wanderer - Artist's Edition", "2012", "IDW Publishing")]
        self.assertEqual(best_volume(rs, "Sergio Aragones Groo the Wanderer", "1985", "Epic"), "3508")
        self.assertEqual(best_volume([vol("9", "Elan", "2001", None)], "Élan", "2001", None), "9")

    def test_more_issues_then_cv_order(self):
        rs = [vol("a", "Zot", 1984, None, 5), vol("b", "Zot", 1984, None, 9), vol("c", "Zot", 1984, None, 9)]
        self.assertEqual(best_volume(rs, "Zot", None, None), "b")


class TestOrder(unittest.TestCase):
    def test_order(self):
        def mk(folder, conf, count):
            return {"folder": folder, "confidence": conf, "count": count}
        plans = [mk("b", "low", 9), mk("z", "medium", 1), mk("a", "high", 1), mk("c", "high", 5), mk("A2", "high", 5)]
        self.assertEqual([p["folder"] for p in order_plans(plans)], ["A2", "c", "a", "z", "b"])


class StubCV:
    """ComicVine, never the network: one volume, Groo (1985) from Epic, with two issues."""
    api_key = "k"

    def __init__(self):
        self.searches = 0

    def search_volumes(self, name, limit=20, priority="user"):
        self.searches += 1
        return [vol("2", "Groo", "1985", "Epic", 2), vol("9", "Groo", "2001", "Image", 1)]

    def volume(self, vid, priority="user"):
        return vol(vid, "Groo", "1985", "Epic", 2)

    def volume_issues(self, vid, priority="user"):
        return [{"issue_id": "g%d" % n, "number": str(n), "cover_date": "1985-0%d-01" % n, "store_date": None,
                 "cover_url": None, "name": None} for n in (1, 2)]


class FoldersCase(unittest.TestCase):
    """A real library in a temp folder: Providence linked after the last pass (stale), Invincible matched in its
    Image folder with more of it in a Skybound folder, Zot with odd files, and Groo in no series."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.lib = os.path.join(self.tmp.name, "Comics")
        j = lambda *a: os.path.join(self.lib, *a)
        self.prov, self.image, self.sky = j("Avatar Press", "Providence", "V2015"), j("Image", "Invincible", "V2003"), \
            j("Skybound", "Invincible", "V2003")
        self.zot, self.groo = j("Eclipse", "Zot", "V1984"), j("Epic", "Groo", "V1985")
        self.cat = catalogue.Catalogue(os.path.join(self.tmp.name, "app.db"))
        self.series("INV", "Invincible", "2003", "Image", self.image, 4)
        self.series("ZOT", "Zot", "1984", "Eclipse", self.zot, 2)
        for n in (1, 2, 3):
            self.put(self.prov, "Providence %03d (2015).cbz" % n)
        self.put(self.image, "Invincible 001.cbz")
        self.put(self.image, "Invincible 002.cbz")
        self.put(self.sky, "Invincible 003.cbz")
        self.put(self.sky, "Invincible 004.cbz")
        self.zot1, self.zot2 = self.put(self.zot, "Zot 001.cbz"), self.put(self.zot, "Zot 010.cbz")  # no #10: hand-matched
        self.zot_x = self.put(self.zot, "Zot Special.cbz")
        self.put(self.groo, "Groo 001.cbz")
        self.put(os.path.join(self.groo, "Variants"), "Groo 002 (Variant).cbz")
        self.ix = li.LibraryIndex(self.cat, (self.lib,), measure=lambda p: None)
        self.ix.run_once()
        self.series("PROV", "Providence", "2015", "Avatar Press", self.prov, 3)  # linked after the pass: stale
        self.woken = []
        journal = Journal(self.cat.path, revert=lambda changes: editor.revert(changes))
        editor = self.editor = Editor(self.cat, journal, lambda: (self.lib,), lambda: self.woken.append(1))
        self.stub = StubCV()
        self.svc = UnmatchedFolders(self.ix, self.cat, editor, self.stub, lambda: (self.lib,))

    def tearDown(self):
        self.tmp.cleanup()

    def series(self, cid, name, year, publisher, location, n):
        self.cat.add_series(cid, name, year, publisher, location, None)
        self.cat.add_cv_issues(cid, [{"issue_id": "%s%d" % (cid.lower(), i), "number": str(i),
                                      "cover_date": "%s-01-01" % year, "store_date": None, "cover_url": None}
                                     for i in range(1, n + 1)], 0.0)

    def put(self, folder, name):
        os.makedirs(folder, exist_ok=True)
        p = os.path.join(folder, name)
        with open(p, "wb") as f:
            f.truncate(30 * 2 ** 20)  # sparse: big without the disk
        return p

    def unmatched_in(self, folder):
        return [f["path"] for f in self.ix.unmatched() if li._key(li._folder_of(f["path"])) == li._key(folder)]


class TestFolders(FoldersCase):
    def test_one_plan_per_series_folder(self):
        plans = {li._key(p["folder"]): p for p in self.svc.folders()["folders"]}
        self.assertEqual(set(plans), {li._key(f) for f in (self.prov, self.sky, self.zot, self.groo)})
        self.assertEqual(plans[li._key(self.groo)]["count"], 2)  # the variant cover joins its series folder
        self.assertEqual((plans[li._key(self.sky)]["action"], plans[li._key(self.sky)]["pinned_from"]),
                         ("link", self.image))
        self.assertEqual(plans[li._key(self.prov)]["action"], "rematch")
        self.assertEqual(self.svc.folders()["folders"][0]["confidence"], "high")

    def test_plan_for_a_series_picked_by_hand(self):
        self.assertEqual(self.svc.plan(self.groo, "ZOT")["suggestion"]["comic_id"], "ZOT")
        with self.assertRaises(LookupError):
            self.svc.plan(self.groo, "NOPE")
        with self.assertRaises(ValueError):
            self.svc.plan(self.image, "INV")  # nothing unmatched there

    def test_rematch_resolves_a_stale_folder(self):
        r = self.svc.apply({"path": self.prov, "action": "rematch"})
        self.assertEqual((r["ok"], r["matched"], r["left"], r["batch"]), (True, 3, [], None))
        self.assertEqual(r["comic_id"], "PROV")  # for the page's Open series button
        self.assertEqual(self.unmatched_in(self.prov), [])

    def test_twice_is_409(self):
        self.svc.apply({"path": self.prov, "action": "rematch"})
        with self.assertRaises(ApplyError) as e:
            self.svc.apply({"path": self.prov, "action": "rematch"})
        self.assertEqual((e.exception.status, e.exception.message), (409, "Nothing left to match in that folder"))

    def test_link_pins_the_old_folders_matches_first(self):
        r = self.svc.apply({"path": self.sky, "action": "link", "comic_id": "INV"})
        self.assertEqual(self.cat.series_detail("INV")["location"], self.sky)
        self.assertEqual({x["how"] for x in self.ix.rows_for("INV") if x["path"].startswith(self.image)}, {"assigned"})
        self.assertEqual((r["matched"], r["left"], r["comic_id"]), (2, [], "INV"))
        self.assertTrue(r["batch"])  # journaled: undone from Filing history
        self.assertIn("Invincible", r["message"])
        self.ix.run_once()
        self.assertEqual(self.unmatched_in(self.sky) + self.unmatched_in(self.image), [])
        self.assertEqual(len([x for x in self.ix.rows_for("INV") if x["issue_id"]]), 4)

    def test_link_refused_leaves_the_folder(self):
        class Refuses:
            def set_series(self, cid, body):
                raise EditError(409, "Series X (2001) already uses that folder")
        svc = UnmatchedFolders(self.ix, self.cat, Refuses(), None, lambda: (self.lib,))
        with self.assertRaises(ApplyError) as e:
            svc.apply({"path": self.sky, "action": "link", "comic_id": "INV"})
        self.assertEqual((e.exception.status, e.exception.message), (409, "Series X (2001) already uses that folder"))
        self.assertEqual(self.cat.series_detail("INV")["location"], self.image)  # pinned hand matches may stay
        self.assertEqual(len(self.unmatched_in(self.sky)), 2)

    def test_link_refuses_a_folder_another_series_uses(self):
        self.series("SKY", "Sky Thing", "2010", "Skybound", self.sky, 1)
        with self.assertRaises(ApplyError) as e:
            self.svc.apply({"path": self.sky, "action": "link", "comic_id": "INV"})
        self.assertEqual((e.exception.status, e.exception.message), (409, "Sky Thing (2010) already uses that folder"))
        self.assertEqual({x["how"] for x in self.ix.rows_for("INV")}, {"number"})  # nothing pinned
        self.assertEqual(self.cat.series_detail("INV")["location"], self.image)

    def test_assign_refusals_are_409(self):
        def refuse(path, *a, **k):
            raise ValueError("it moved")
        self.ix.assign = refuse
        with self.assertRaises(ApplyError) as e:
            self.svc.apply({"path": self.zot, "action": "files",
                            "issues": [{"path": self.zot2, "comic_id": "ZOT", "issue_id": "zot2", "annual": 0}]})
        self.assertEqual((e.exception.status, e.exception.message), (409, self.zot2 + ": it moved"))
        with self.assertRaises(ApplyError) as e:
            self.svc.apply({"path": self.sky, "action": "link", "comic_id": "INV"})
        self.assertEqual(e.exception.status, 409)
        self.assertTrue(e.exception.message.endswith(": it moved"))

    def test_link_checks_before_pinning(self):
        for svc, body, status in (
                (UnmatchedFolders(self.ix, self.cat, None, None, lambda: ()), {"comic_id": "INV"}, 503),
                (self.svc, {"comic_id": "NOPE"}, 404), (self.svc, {}, 400)):
            with self.assertRaises(ApplyError) as e:
                svc.apply(dict(body, path=self.sky, action="link"))
            self.assertEqual(e.exception.status, status)
        self.assertEqual({x["how"] for x in self.ix.rows_for("INV")}, {"number"})  # nothing pinned

    def test_add_links_this_folder(self):
        r = self.svc.apply({"path": self.groo, "action": "add", "volume_id": "2"})
        self.assertEqual(r["comic_id"], "2")
        self.assertEqual(self.cat.series_detail("2")["location"], self.groo)
        self.assertEqual((r["matched"], r["left"], r["batch"]), (2, [], None))
        self.assertIn("Added Groo (1985)", r["message"])

    def test_add_refuses_a_folder_a_series_uses(self):
        with self.assertRaises(ApplyError) as e:
            self.svc.apply({"path": self.zot, "action": "add", "volume_id": "2"})
        self.assertEqual((e.exception.status, e.exception.message), (409, "Zot (1984) already uses that folder"))
        self.assertNotIn("2", self.cat.comics_info())

    def test_add_refused(self):
        with self.assertRaises(ApplyError) as e:
            self.svc.apply({"path": self.groo, "action": "add", "volume_id": "INV"})
        self.assertEqual(e.exception.status, 409)  # already in the catalogue

    def test_files_all_or_nothing(self):
        before = self.ix.status()["unmatched"]
        good = {"path": self.zot2, "comic_id": "ZOT", "issue_id": "zot2", "annual": 0}
        for bad in ({"path": self.zot_x, "comic_id": "ZOT", "issue_id": "nope", "annual": 0},
                    {"path": os.path.join(self.zot, "gone.cbz"), "comic_id": "ZOT", "issue_id": "zot1", "annual": 0},
                    {"path": self.zot_x, "comic_id": "ZOT"}):
            with self.assertRaises(ApplyError) as e:
                self.svc.apply({"path": self.zot, "action": "files", "issues": [good, bad]})
            self.assertEqual(e.exception.status, 400)
            self.assertEqual(self.ix.status()["unmatched"], before)
        with self.assertRaises(ApplyError) as e:
            self.svc.apply({"path": self.zot, "action": "files", "issues": [
                good, {"path": os.path.join(self.prov, "Providence 001 (2015).cbz"), "comic_id": "ZOT", "issue_id": "zot1"}]})
        self.assertIn("isn't in that folder", e.exception.message)

    def test_files_assigns(self):
        r = self.svc.apply({"path": self.zot, "action": "files",
                            "issues": [{"path": self.zot2, "comic_id": "ZOT", "issue_id": "zot2", "annual": 0}]})
        self.assertEqual((r["matched"], r["left"]), (1, [{"path": self.zot_x, "reason": "no issue number in the name"}]))
        self.assertEqual(self.ix.row(li._key(self.zot2))["how"], "assigned")

    def test_unknown_action(self):
        with self.assertRaises(ApplyError) as e:
            self.svc.apply({"path": self.zot, "action": "burn"})
        self.assertEqual(e.exception.status, 400)

    @same_whatever_the_case
    def test_cv_is_cached_and_keyless_is_clear(self):
        r = self.svc.cv(self.groo)
        self.svc.cv(self.groo.upper())
        self.assertEqual(self.stub.searches, 1)
        self.assertEqual(r["best"], "2")
        self.assertEqual([(x["format"], x["in_catalogue"]) for x in r["results"]], [("issues", False), ("oneshot", False)])
        with self.assertRaises(RuntimeError) as e:
            UnmatchedFolders(self.ix, self.cat, self.editor, None, lambda: ()).cv(self.groo)
        self.assertIn("needs a ComicVine key", str(e.exception))

    def test_cv_by_another_name(self):
        names = []
        search = self.stub.search_volumes
        self.stub.search_volumes = lambda name, **k: names.append(name) or search(name, **k)
        r = self.svc.cv(self.zot, "  Groo ")
        self.assertEqual((names, r["best"]), (["Groo"], "2"))  # scored on the name, with the folder's year 1984: Epic's 1985 wins on issues
        self.svc.cv(self.zot, "GROO")
        self.svc.cv(self.zot)
        self.assertEqual(names, ["Groo", "Zot"])  # cached per folder and name, case ignored
        r = self.svc.cv(self.groo, "Groo")
        self.assertEqual(r["best"], "2")
        for bad in ("", " x ", "   "):
            with self.assertRaises(ValueError):
                self.svc.cv(self.zot, bad)
        with self.assertRaises(RuntimeError) as e:
            UnmatchedFolders(self.ix, self.cat, self.editor, None, lambda: ()).cv(self.groo, "Groo")
        self.assertIn("needs a ComicVine key", str(e.exception))


if __name__ == "__main__":
    unittest.main()
