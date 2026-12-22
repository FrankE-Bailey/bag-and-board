import json
import os
import struct
import tempfile
import threading
import unittest
import zipfile

import library


def jpeg(w, h):
    # just enough of a JPEG for its size to be read: SOI, then a baseline frame header
    return b"\xff\xd8\xff\xe0\x00\x04ab\xff\xc0\x00\x11\x08" + struct.pack(">HH", h, w) + b"\x03" + b"\x00" * 64


def png(w, h):
    return b"\x89PNG\r\n\x1a\n\x00\x00\x00\x0dIHDR" + struct.pack(">II", w, h) + b"\x08\x02\x00\x00\x00"


def rar4(files, solid=False):
    """A RAR4 archive built by hand: files are (name, data, stored). CRCs are left zero (not checked)."""
    out = b"Rar!\x1a\x07\x00" + struct.pack("<HBHH", 0, 0x73, 0x08 if solid else 0, 13) + b"\x00" * 6
    for name, data, stored in files:
        nb = name.encode()
        out += struct.pack("<HBHH", 0, 0x74, 0x8000, 32 + len(nb))
        out += struct.pack("<IIBIIBBHI", len(data), len(data), 2, 0, 0, 29, 0x30 if stored else 0x33, len(nb), 0x20)
        out += nb + data
    return out + struct.pack("<HBHH", 0, 0x7B, 0x4000, 7)


def _v(n):
    out = b""
    while True:
        b, n = n & 0x7F, n >> 7
        out += bytes([b | (0x80 if n else 0)])
        if not n:
            return out


def rar5(files, solid=False):
    def block(typ, flags, body, data=b""):
        head = _v(typ) + _v(flags) + (_v(len(data)) if flags & 2 else b"") + body
        return b"\x00" * 4 + _v(len(head)) + head + data
    out = b"Rar!\x1a\x07\x01\x00" + block(1, 0, _v(4 if solid else 0))
    for name, data, stored in files:
        nb = name.encode()
        out += block(2, 2, _v(0) + _v(len(data)) + _v(0) + _v(0 if stored else 3 << 7) + _v(0) + _v(len(nb)) + nb, data)
    return out + block(5, 0, _v(0))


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

    def test_the_cover_is_skipped(self):
        # a cover can be any size: the second page decides
        p = self.cbz("Batman 450 (1990).cbz", [jpeg(2000, 3000)] + [jpeg(946, 1437)] * 21 + [jpeg(2000, 3000)])
        self.assertEqual(library.page_height(p), 1437)

    def test_an_odd_second_page_is_checked_against_the_third(self):
        # some digital releases have a small title or recap page second: one scan-sized page isn't enough
        p = self.cbz("Maestros 001 (2017).cbz", [jpeg(1988, 3056), jpeg(900, 1371), jpeg(1988, 3056), jpeg(1988, 3056)])
        self.assertEqual(library.page_height(p), 3056)
        p = self.cbz("scan.cbz", [jpeg(2000, 3000), jpeg(946, 1437), jpeg(946, 1440)])
        self.assertEqual(library.page_height(p), 1440)
        p = self.write("x.cbr", rar4([("00.jpg", jpeg(1988, 3056), True), ("01.jpg", jpeg(900, 1371), True),
                                      ("02.jpg", jpeg(1988, 3056), True)]))
        self.assertEqual(library.page_height(p, read_rar=self.no_unrar, unrar_page=self.no_unrar), 3056)

    def write(self, name, data):
        p = os.path.join(self.tmp.name, name)
        with open(p, "wb") as f:
            f.write(data)
        return p

    def no_unrar(self, *a):
        raise AssertionError("unrar wasn't needed")

    def test_stored_rar4_page_is_read_without_unrar(self):
        p = self.write("x.cbr", rar4([("x/00.jpg", jpeg(2000, 3000), True), ("x/01.jpg", jpeg(946, 1437), True),
                                      ("x/02.jpg", jpeg(946, 1437), True)]))
        self.assertEqual(library.page_height(p, read_rar=self.no_unrar, unrar_page=self.no_unrar), 1437)

    def test_stored_rar5_page_is_read_without_unrar(self):
        p = self.write("x.cbr", rar5([("00.jpg", jpeg(2000, 3000), True), ("01.jpg", jpeg(1987, 3056), True)]))
        self.assertEqual(library.page_height(p, read_rar=self.no_unrar, unrar_page=self.no_unrar), 3056)

    def test_packed_page_is_unpacked_from_a_one_page_slice(self):
        # unrar reads through a whole archive even for one page: give it a tiny archive holding only that page
        for build, sig in ((rar4, b"Rar!\x1a\x07\x00"), (rar5, b"Rar!\x1a\x07\x01\x00")):
            p = self.write("x.cbr", build([("info.nfo", b"hello", False), ("00.jpg", b"COVER-DATA", False),
                                           ("01.jpg", b"PAGE-ONE-DATA", False), ("02.jpg", b"PAGE-TWO", False)]))
            sliced = []
            h = library.page_height(p, read_rar=self.no_unrar, unrar_page=self.no_unrar,
                                    unrar_slice=lambda b: sliced.append(b) or jpeg(1988, 3056))
            self.assertEqual(h, 3056)  # digital-sized, so the third page isn't needed
            self.assertEqual(len(sliced), 1)
            b = sliced[0]
            self.assertTrue(b.startswith(sig))
            self.assertIn(b"01.jpg", b)
            self.assertTrue(b.endswith(b"PAGE-ONE-DATA"))
            for other in (b"00.jpg", b"COVER-DATA", b"02.jpg", b"info.nfo"):
                self.assertNotIn(other, b)

    def test_slice_is_a_valid_archive_for_this_reader(self):
        p = self.write("x.cbr", rar4([("00.jpg", b"C", False), ("01.jpg", jpeg(965, 1513), True)]))
        sliced = []
        library.page_height(p, unrar_page=self.no_unrar, read_rar=self.no_unrar,
                            unrar_slice=lambda b: sliced.append(b) or b"")
        self.assertEqual(sliced, [])  # stored pages need no slice at all

    def test_solid_archive_needs_the_whole_archive(self):
        # in a solid archive a page depends on the ones before it, so it can't be cut out
        for build in (rar4, rar5):
            p = self.write("x.cbr", build([("00.jpg", b"C", False), ("01.jpg", b"P", False)], solid=True))
            calls = []
            h = library.page_height(p, read_rar=self.no_unrar, unrar_slice=self.no_unrar,
                                    unrar_page=lambda path, name: calls.append((path, name)) or jpeg(965, 1513))
            self.assertEqual((h, calls), (1513, [(p, "01.jpg")]))

    def test_single_page_rar(self):
        p = self.write("x.cbr", rar4([("00.jpg", jpeg(1000, 1600), True)]))
        self.assertEqual(library.page_height(p, read_rar=self.no_unrar, unrar_page=self.no_unrar), 1600)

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

    def test_files_are_measured_in_parallel(self):
        files = [self.file("f%d.cbz" % i, 1437) for i in range(4)]
        together = threading.Barrier(4, timeout=5)  # one at a time, this would time out and break

        def measure(path):
            together.wait()
            return 1437
        lib = library.LibraryScan(lambda: [issue("i%d" % i, f, number=str(i)) for i, f in enumerate(files)],
                                  self.cache, measure=measure, workers=4)
        lib.run_once()
        self.assertEqual([i["issue_id"] for i in lib.scans()], ["i0", "i1", "i2", "i3"])
        self.assertEqual(lib.status()["done"], 4)

    def test_is_scan_threshold(self):
        self.assertTrue(library.is_scan(1999))
        self.assertFalse(library.is_scan(2000))
        self.assertFalse(library.is_scan(None))


if __name__ == "__main__":
    unittest.main()
