import os
import tempfile
import unittest
import zipfile

import filing
import packs


def issue(n, iid=None):
    return {"issue_id": iid or "i%d" % n, "number": str(n), "series": "Terra Obscura", "year": 2003, "annual": False,
            "format": "issues", "volume": None}


class Bin:
    def __init__(self):
        self.got = []

    def __call__(self, path):
        self.got.append(os.path.basename(path))
        os.remove(path)


class TestPacks(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.staging = self.tmp.name
        self.dir = os.path.join(self.staging, packs.folder_name("getcomics", "5-0"))
        os.makedirs(self.dir)

    def tearDown(self):
        self.tmp.cleanup()

    def pack(self, names, issues):
        with zipfile.ZipFile(os.path.join(self.dir, "Terra Obscura 001-006 (2003).zip"), "w") as z:
            for n in names:
                z.writestr("Terra Obscura 001-006/" + n, b"PK\x03\x04" + n.encode())
        packs.write_manifest(self.dir, {"comic_id": "C1", "name": "Terra Obscura 001-006 (2003).zip",
                                        "source": "getcomics", "issues": issues})

    def test_folder_name_is_stable_and_marked(self):
        self.assertEqual(packs.folder_name("getcomics", "5-0"), packs.folder_name("getcomics", "5-0"))
        self.assertTrue(packs.folder_name("getcomics", "5-0").startswith("pack."))
        self.assertTrue(packs.is_pack(self.dir) is False)  # no manifest yet

    def test_manifest_round_trip(self):
        self.pack([], [issue(3)])
        self.assertTrue(packs.is_pack(self.dir))
        self.assertEqual(packs.read_manifest(self.dir)["issues"][0]["issue_id"], "i3")

    def test_split_fills_issues_and_recycles_the_rest(self):
        self.pack(["Terra Obscura 00%d (2003) (digital).cbz" % n for n in range(1, 7)], [issue(3), issue(4)])
        rec = Bin()
        out = packs.split(self.dir, self.staging, recycle=rec)
        self.assertEqual(out, {"i3": "Terra Obscura 003 (2003) (digital).cbz",
                               "i4": "Terra Obscura 004 (2003) (digital).cbz"})
        self.assertEqual(filing.staged(os.path.join(self.staging, "i3")), ["Terra Obscura 003 (2003) (digital).cbz"])
        with open(os.path.join(self.staging, "i3", "Terra Obscura 003 (2003) (digital).cbz"), "rb") as f:
            self.assertEqual(f.read(), b"PK\x03\x04Terra Obscura 003 (2003) (digital).cbz")  # unchanged
        self.assertEqual(sorted(rec.got), ["Terra Obscura 001 (2003) (digital).cbz", "Terra Obscura 001-006 (2003).zip",
                                           "Terra Obscura 002 (2003) (digital).cbz", "Terra Obscura 005 (2003) (digital).cbz",
                                           "Terra Obscura 006 (2003) (digital).cbz"])
        self.assertFalse(os.path.exists(self.dir))

    def test_issue_missing_from_the_pack(self):
        self.pack(["Terra Obscura 001 (2003).cbz"], [issue(1), issue(2)])
        out = packs.split(self.dir, self.staging, recycle=Bin())
        self.assertEqual(out, {"i1": "Terra Obscura 001 (2003).cbz", "i2": None})

    def test_occupied_issue_folder_is_left_alone(self):
        self.pack(["Terra Obscura 003 (2003).cbz"], [issue(3)])
        os.makedirs(os.path.join(self.staging, "i3"))
        open(os.path.join(self.staging, "i3", "Terra Obscura 003 (2003) (other).cbr"), "wb").close()
        rec = Bin()
        out = packs.split(self.dir, self.staging, recycle=rec)
        self.assertEqual(out, {"i3": None})
        self.assertIn("Terra Obscura 003 (2003).cbz", rec.got)
        self.assertEqual(os.listdir(os.path.join(self.staging, "i3")), ["Terra Obscura 003 (2003) (other).cbr"])

    def test_best_copy_when_two_match(self):
        self.pack(["Terra Obscura 003 (2003).cbz", "Terra Obscura 003 (2003) (digital) (Zone-Empire).cbz"], [issue(3)])
        out = packs.split(self.dir, self.staging, recycle=Bin())
        self.assertEqual(out, {"i3": "Terra Obscura 003 (2003) (digital) (Zone-Empire).cbz"})

    def test_unpack_failure_raises_and_keeps_the_folder(self):
        with open(os.path.join(self.dir, "broken.zip"), "wb") as f:
            f.write(b"not a zip")
        packs.write_manifest(self.dir, {"comic_id": "C1", "name": "broken.zip", "source": "getcomics",
                                        "issues": [issue(3)]})
        with self.assertRaises(filing.FilingError):
            packs.split(self.dir, self.staging, recycle=Bin())
        self.assertTrue(os.path.exists(os.path.join(self.dir, "broken.zip")))


if __name__ == "__main__":
    unittest.main()
