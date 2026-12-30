import os
import struct
import tempfile
import time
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


def rar4_block(typ, name=b"", data=b""):
    """One more RAR4 block, for the end of an archive: 0x7a named RR is a recovery record."""
    return struct.pack("<HBHH", 0, typ, 0x8000, 32 + len(name)) + struct.pack(
        "<IIBIIBBHI", len(data), len(data), 2, 0, 0, 29, 0x30, len(name), 0) + name + data


RAR4_END = 7  # bytes of end block rar4() writes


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


class TestIsScan(unittest.TestCase):
    def test_is_scan_threshold(self):
        self.assertTrue(library.is_scan(1999))
        self.assertFalse(library.is_scan(2000))
        self.assertFalse(library.is_scan(None))


if __name__ == "__main__":
    unittest.main()


class TestCoverImage(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, name, data):
        p = os.path.join(self.tmp.name, name)
        with open(p, "wb") as f:
            f.write(data)
        return p

    def test_cover_image_cbz_first_sorted(self):
        p = os.path.join(self.tmp.name, "x.cbz")
        with zipfile.ZipFile(p, "w") as z:
            z.writestr("ComicInfo.xml", "<x/>")
            z.writestr("b/p002.jpg", jpeg(1, 2))
            z.writestr("b/p001.jpg", jpeg(3, 4))
            z.writestr("b/p010.jpg", jpeg(5, 6))
        self.assertEqual(library.cover_image(p), jpeg(3, 4))

    def test_cover_image_unreadable_is_none(self):
        self.assertIsNone(library.cover_image(self.write("bad.cbz", b"not an archive")))
        self.assertIsNone(library.cover_image(os.path.join(self.tmp.name, "missing.cbz")))
        self.assertIsNone(library.cover_image(self.write("x.pdf", b"%PDF")))
        p = os.path.join(self.tmp.name, "empty.cbz")
        with zipfile.ZipFile(p, "w") as z:
            z.writestr("info.txt", "no pages")
        self.assertIsNone(library.cover_image(p))

    def test_cover_image_cbr(self):
        p = self.write("x.cbr", rar4([("x/02.jpg", jpeg(1, 2), True), ("x/01.jpg", jpeg(3, 4), True)]))
        self.assertEqual(library.cover_image(p, unrar=lambda *a: self.fail("unrar wasn't needed")), jpeg(3, 4))
        p = self.write("y.cbr", rar5([("00.jpg", b"PACKED", False), ("01.jpg", b"P2", False)]))
        asked = []
        self.assertEqual(library.cover_image(p, unrar=lambda path, name: asked.append(name) or png(1, 1)), png(1, 1))
        self.assertEqual(asked, ["00.jpg"])

    def test_cover_image_encrypted_page_is_not_handed_to_unrar(self):
        # unrar would sit at a password prompt; an encrypted page can't be shown anyway
        data = bytearray(rar4([("00.jpg", b"SECRET", False)]))
        i = data.index(b"\x74\x00\x80")  # the file header's type and flags
        data[i + 1:i + 3] = (0x8004).to_bytes(2, "little")
        p = self.write("enc.cbr", bytes(data))
        asked = []
        self.assertIsNone(library.cover_image(p, unrar=lambda path, name: asked.append(name) or png(1, 1)))
        self.assertEqual(asked, [])

    def test_unrar_whole_gives_up_on_a_hung_unrar(self):
        import threading
        killed = threading.Event()

        class Hung:
            def __init__(self, args, **kw):
                self.args, self.kw = args, kw
                self.stdout = self

            def read(self, n):
                killed.wait(10)  # a real unrar blocked on a prompt: nothing comes until it's killed
                return b""

            def kill(self):
                killed.set()

            def wait(self, timeout=None):
                return 0
        made = []
        old = (library.subprocess.Popen, library.UNRAR, library.UNRAR_TIMEOUT)
        library.subprocess.Popen = lambda args, **kw: made.append(Hung(args, **kw)) or made[-1]
        library.UNRAR, library.UNRAR_TIMEOUT = "unrar", 0.2
        try:
            t = time.monotonic()
            self.assertEqual(library._unrar_whole("x.cbr", "00.jpg"), b"")
            self.assertLess(time.monotonic() - t, 5)
        finally:
            library.subprocess.Popen, library.UNRAR, library.UNRAR_TIMEOUT = old
        self.assertIn("-p-", made[0].args)  # never ask for a password
        self.assertIs(made[0].kw.get("stdin"), library.subprocess.DEVNULL)

    def test_cover_image_cbr_in_a_folder_asks_unrar_with_this_systems_separator(self):
        # the header reader spells folders with "/", but unrar on Windows only finds "dir\\00.jpg"
        p = self.write("z.cbr", rar4([("Some Release (Digital)/01.jpg", b"P2", False),
                                      ("Some Release (Digital)/00.jpg", b"PACKED", False)]))
        asked = []
        library.cover_image(p, unrar=lambda path, name: asked.append(name) or png(1, 1))
        self.assertEqual(asked, ["Some Release (Digital)" + os.sep + "00.jpg"])
