import json
import os
import struct
import tempfile
import unittest
import zipfile

import library


def jpeg(w, h):
    # just enough of a JPEG for its size to be read: SOI, then a baseline frame header
    return b"\xff\xd8\xff\xe0\x00\x04ab\xff\xc0\x00\x11\x08" + struct.pack(">HH", h, w) + b"\x03" + b"\x00" * 64


def png(w, h):
    return b"\x89PNG\r\n\x1a\n\x00\x00\x00\x0dIHDR" + struct.pack(">II", w, h) + b"\x08\x02\x00\x00\x00"


class TestPageHeight(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def cbz(self, name, pages, extra=()):
        p = os.path.join(self.tmp.name, name)
        with zipfile.ZipFile(p, "w") as z:
            for i, data in enumerate(pages):
                z.writestr("p%03d.jpg" % i, data)
            for n, data in extra:
                z.writestr(n, data)
        return p

    def test_digital_pages(self):
        p = self.cbz("Batman 402 (1986).cbz", [jpeg(1987, 3056)] * 24, [("ComicInfo.xml", "<x/>")])
        self.assertEqual(library.page_height(p), 3056)

    def test_middle_page_decides(self):
        # the cover and a back-page ad can be any size
        p = self.cbz("Batman 450 (1990).cbz", [jpeg(2000, 3000)] + [jpeg(946, 1437)] * 21 + [jpeg(2000, 3000)])
        self.assertEqual(library.page_height(p), 1437)

    def test_png_pages(self):
        self.assertEqual(library.page_height(self.cbz("x.cbz", [png(1988, 3057)] * 3)), 3057)

    def test_cbr_that_is_really_a_zip(self):
        self.assertEqual(library.page_height(self.cbz("x.cbr", [jpeg(965, 1513)] * 5)), 1513)

    def test_rar_goes_to_the_rar_reader(self):
        p = os.path.join(self.tmp.name, "x.cbr")
        with open(p, "wb") as f:
            f.write(b"Rar!\x1a\x07\x00 not a zip")
        seen = []
        h = library.page_height(p, read_rar=lambda path: seen.append(path) or [jpeg(1000, 1500)])
        self.assertEqual((h, seen), (1500, [p]))

    def test_unreadable_is_none(self):
        p = os.path.join(self.tmp.name, "broken.cbz")
        with open(p, "wb") as f:
            f.write(b"nothing")
        self.assertIsNone(library.page_height(p, read_rar=lambda path: []))
        self.assertIsNone(library.page_height(os.path.join(self.tmp.name, "gone.cbz")))
        self.assertIsNone(library.page_height(self.cbz("empty.cbz", [])))


def issue(iid, path, comic="C", number="1"):
    return dict(issue_id=iid, comic_id=comic, series="Batman", number=number, year=1990, annual=False,
                status="Downloaded", path=path)


class TestLibraryScan(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cache = os.path.join(self.tmp.name, "library.json")
        self.files = {}

    def tearDown(self):
        self.tmp.cleanup()

    def file(self, name, height):
        p = os.path.join(self.tmp.name, name)
        with zipfile.ZipFile(p, "w") as z:
            for i in range(3):
                z.writestr("p%d.jpg" % i, jpeg(1000, height))
        return p

    def test_scans_and_digital(self):
        scan, dig = self.file("a.cbz", 1437), self.file("b.cbz", 3056)
        issues = [issue("i1", scan, number="1"), issue("i2", dig, number="2"), issue("i3", None, number="3")]
        lib = library.LibraryScan(lambda: issues, self.cache)
        lib.run_once()
        self.assertEqual([(i["issue_id"], i["height"]) for i in lib.scans()], [("i1", 1437)])
        self.assertEqual(lib.scans("other"), [])
        st = lib.status()
        self.assertEqual((st["state"], st["done"], st["total"], st["scans"], st["digital"]), ("done", 2, 2, 1, 1))

    def test_cache_skips_unchanged_files(self):
        scan = self.file("a.cbz", 1437)
        library.LibraryScan(lambda: [issue("i1", scan)], self.cache).run_once()
        with open(self.cache, encoding="utf-8") as f:
            self.assertEqual(list(json.load(f).values())[0][2], 1437)
        measured = []
        lib = library.LibraryScan(lambda: [issue("i1", scan)], self.cache,
                                  measure=lambda p: measured.append(p) or 9999)
        lib.run_once()
        self.assertEqual(measured, [])
        self.assertEqual(lib.scans()[0]["height"], 1437)
        os.utime(scan, (1, 1))  # changed file: measured again
        lib.run_once()
        self.assertEqual(measured, [scan])
        self.assertEqual(lib.scans(), [])

    def test_note_marks_an_upgraded_file(self):
        scan = self.file("a.cbz", 1437)
        issues = [issue("i1", scan)]
        lib = library.LibraryScan(lambda: issues, self.cache)
        lib.run_once()
        new = self.file("a digital.cbz", 3056)
        issues[0] = issue("i1", new)
        lib.note("i1", new, 3056)
        self.assertEqual(lib.scans(), [])

    def test_unmeasurable_files_are_neither(self):
        p = os.path.join(self.tmp.name, "x.pdf")
        open(p, "wb").close()
        lib = library.LibraryScan(lambda: [issue("i1", p)], self.cache)
        lib.run_once()
        self.assertEqual((lib.scans(), lib.status()["unknown"]), ([], 1))

    def test_is_scan_threshold(self):
        self.assertTrue(library.is_scan(1999))
        self.assertFalse(library.is_scan(2000))
        self.assertFalse(library.is_scan(None))


if __name__ == "__main__":
    unittest.main()
