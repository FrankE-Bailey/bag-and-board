"""Planning how to match a whole unmatched folder to a series."""
import unittest

import library_index as li
from unmatched import best_volume, folder_identity, folder_plan, order_plans

PROV = r"q:\L\Avatar Press\Providence\V2015"
IMAGE_INV = r"q:\L\Image\Invincible\V2003"
SKYBOUND_INV = r"q:\L\Skybound\Invincible\V2003"
MEGA_1990 = r"q:\L\Rebellion\Megazine\V1990"
ZOT = r"q:\L\Eclipse\Zot\V1984"
BROWN = r"q:\L\Little Brown & Co\The Adventures of Tintin (1974)"

SERIES = {
    "PROV": {"name": "Providence", "year": "2015", "publisher": "Avatar Press", "location": PROV},
    "INV": {"name": "Invincible", "year": "2003", "publisher": "Image", "location": IMAGE_INV},
    "MEGA92": {"name": "Megazine", "year": "1992", "publisher": "Rebellion", "location": r"q:\L\Rebellion\Megazine\V1992"},
    "ZOT": {"name": "Zot", "year": "1984", "publisher": "Eclipse", "location": ZOT},
    "TIN": {"name": "The Adventures of Tintin", "year": "1974", "publisher": "Little Brown & Co",
            "location": "q:/L/Little Brown & Co./The Adventures of Tintin (1974)"},
}
SERIES_ROWS = [(c, s["name"], s["location"]) for c, s in SERIES.items()]
ISSUES = [("PROV", "p%d" % n, 0, str(n), "2015-01-01", None, None) for n in range(1, 13)]
ISSUES += [("INV", "i%d" % n, 0, str(n), "2003-01-01", None, None) for n in range(1, 4)]
ISSUES += [("MEGA92", "m%d" % n, 0, str(n), "1992-01-01", None, None) for n in range(1, 4)]
ISSUES += [("ZOT", "z1", 0, "1", "1984-01-01", None, None)]
ISSUES += [("TIN", "t1", 0, "1", "1974-01-01", None, None)]
IDX = li.SeriesIndex.build(SERIES_ROWS, ISSUES, {})


def files(folder, names, reason="folder isn't a series"):
    return [{"path": folder + "\\" + n, "size": 10, "reason": reason} for n in names]


def prov_files(n):
    return files(PROV, ["Providence %03d (2015).cbz" % i for i in range(1, n + 1)])


class TestIdentity(unittest.TestCase):
    def test_identity(self):
        self.assertEqual(folder_identity(r"q:\L\Avatar Press\Providence\V2015"), ("Providence", "2015", "Avatar Press"))
        self.assertEqual(folder_identity(r"q:\L\Fantagraphics\Omaha the Cat Dancer\v1994"),
                         ("Omaha the Cat Dancer", "1994", "Fantagraphics"))
        self.assertEqual(folder_identity(r"q:\L\Little Brown & Co\The Adventures of Tintin (1974)"),
                         ("The Adventures of Tintin", "1974", "Little Brown & Co"))
        self.assertEqual(folder_identity(r"q:\L\Heavy Metal\Heavy Metal Magazine\V1977\new"), ("new", None, "V1977"))

    def test_nothing_above(self):
        self.assertEqual(folder_identity("Providence"), ("Providence", None, None))
        self.assertEqual(folder_identity(r"q:\Providence (2015)"), ("Providence", "2015", None))


class TestPlan(unittest.TestCase):
    def test_linked_folder_is_a_rematch(self):
        p = folder_plan(PROV, prov_files(12), IDX, SERIES)
        self.assertEqual((p["action"], p["confidence"], p["paired"], p["count"]), ("rematch", "high", 12, 12))
        self.assertIsNone(p["pinned_from"])
        self.assertEqual(p["suggestion"]["comic_id"], "PROV")

    def test_linked_folder_spelled_differently(self):
        folder = r"Q:\l\LITTLE BROWN & CO.\The Adventures of Tintin (1974)"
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
        folder = r"q:\L\Epic\Groo\V1985"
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
        series = dict(SERIES, OTHER={"name": "Providence", "year": "2015", "publisher": "Avatar Press", "location": r"q:\L\Else"})
        idx = li.SeriesIndex.build(SERIES_ROWS + [("OTHER", "Providence", r"q:\L\Else")], ISSUES, {})
        self.assertEqual(folder_plan(PROV, prov_files(2), idx, series)["suggestion"]["comic_id"], "PROV")

    def test_name_from_files_when_folder_name_is_unknown(self):
        folder = r"q:\L\Misc\stuff"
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

    def test_more_issues_then_cv_order(self):
        rs = [vol("a", "Zot", 1984, None, 5), vol("b", "Zot", 1984, None, 9), vol("c", "Zot", 1984, None, 9)]
        self.assertEqual(best_volume(rs, "Zot", None, None), "b")


class TestOrder(unittest.TestCase):
    def test_order(self):
        def mk(folder, conf, count):
            return {"folder": folder, "confidence": conf, "count": count}
        plans = [mk("b", "low", 9), mk("z", "medium", 1), mk("a", "high", 1), mk("c", "high", 5), mk("A2", "high", 5)]
        self.assertEqual([p["folder"] for p in order_plans(plans)], ["A2", "c", "a", "z", "b"])


if __name__ == "__main__":
    unittest.main()
