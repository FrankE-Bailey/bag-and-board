import io
import os
import tempfile
import threading
import unittest
from unittest import mock

import filing
import filetypes
import library
import pdf
import reader
from tests.pdfs import Image, make, needs_pdf


class Folder(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def at(self, name):
        return os.path.join(self.tmp.name, name)


@needs_pdf
class TestOpening(Folder):
    def test_cover_height_and_pages(self):
        p = make(self.at("Bät 001.pdf"), (200, 300), (1988, 3056), (900, 600))
        im = Image.open(io.BytesIO(library.cover_image(p)))
        self.assertAlmostEqual(im.width * 3, im.height * 2, delta=6)  # its shape kept
        self.assertGreater(im.getpixel((5, 5))[0], 200)  # the red page
        self.assertAlmostEqual(library.page_height(p), 3056, delta=3)  # the second page's own picture, not the paper's size
        r = reader.Reader(self.at("cache"))
        self.assertEqual((r.pages(p), r.count(p)), (["page 001.jpg", "page 002.jpg", "page 003.jpg"], 3))
        self.assertEqual(r.wide(p), [2])
        data, ctype = r.page(p, 1)
        im = Image.open(io.BytesIO(data))
        self.assertEqual((ctype, im.format), ("image/jpeg", "JPEG"))
        self.assertAlmostEqual(im.height, 3056, delta=3)
        with self.assertRaises(reader.ReadError) as e:
            r.page(p, 3)
        self.assertEqual(e.exception.status, 404)
        os.rename(p, self.at("moved.pdf"))  # nothing holds it open

    def test_a_scan_is_measured_as_one(self):
        self.assertAlmostEqual(library.page_height(make(self.at("a.pdf"), (950, 1450), (950, 1450), (950, 1450))), 1450, delta=3)

    def test_without_pillow_a_page_is_a_png(self):
        p = make(self.at("a.pdf"), (20, 30))
        with mock.patch.object(pdf, "Image", None):
            self.assertEqual(pdf.names(p), ["page 001.png"])
            data, ctype = pdf.page(p, 0)
        im = Image.open(io.BytesIO(data))
        im.load()
        self.assertEqual((ctype, im.format, im.getpixel((3, 3))[0] > 200, im.getpixel((3, 3))[2] < 60), ("image/png", "PNG", True, True))

    def test_pages_asked_for_together(self):
        p = make(self.at("a.pdf"), *[(200, 300)] * 6)
        r, got = reader.Reader(self.at("cache")), []
        ts = [threading.Thread(target=lambda n=n: got.append(r.page(p, n % 6)[1])) for n in range(18)]
        [t.start() for t in ts]
        [t.join(30) for t in ts]
        self.assertEqual(got, ["image/jpeg"] * 18)

    def test_whole_and_damaged(self):
        p = make(self.at("a.pdf"), (200, 300), (200, 300))
        c = filing.check(p)
        self.assertEqual((c.kind, filing.wrong_with(p)), ("scan", None))
        with open(p, "rb") as f:
            whole = f.read()
        for name, data, said in (("cut.pdf", whole[:len(whole) // 2], "it's cut short"), ("no.pdf", b"not one at all %%EOF", "it can't be opened")):
            with open(self.at(name), "wb") as f:
                f.write(data)
            self.assertEqual(filing.wrong_with(self.at(name)), said)
            with self.assertRaises(filing.FilingError) as e:
                filing.check(self.at(name))
            self.assertEqual((str(e.exception), e.exception.kind), ("%s is damaged: %s" % (name, said), "damaged"))
            self.assertIsNone(library.cover_image(self.at(name)))
            self.assertIsNone(library.page_height(self.at(name)))
            with self.assertRaises(reader.ReadError):
                reader.Reader(self.at("cache")).pages(self.at(name))


class TestWithoutTheAddOn(Folder):
    def test_says_what_is_missing(self):
        p = self.at("a.pdf")
        with open(p, "wb") as f:
            f.write(b"%PDF-1.4 %%EOF")
        with mock.patch.object(pdf, "engine", None):
            self.assertEqual((library.cover_image(p), library.page_height(p)), (None, None))
            with self.assertRaises(reader.ReadError) as e:
                reader.Reader(self.at("cache")).pages(p)
            self.assertEqual(str(e.exception), "Reading a PDF needs pypdfium2, and it isn't installed")
            with self.assertRaises(filing.FilingError) as e:
                filing.wrong_with(p)
            self.assertEqual(e.exception.kind, "unreadable")


class TestSwitches(unittest.TestCase):
    def setUp(self):
        self.on = None
        filetypes.use(lambda: self.on)
        self.addCleanup(filetypes.use, None)

    def test_all_on_until_told_otherwise(self):
        with mock.patch.object(pdf, "engine", object()):
            self.assertEqual(filetypes.wanted(), ("cbr", "cbz", "pdf"))
            self.on = {"cbr": False}
            self.assertEqual(filetypes.wanted(), ("cbz", "pdf"))
            self.assertEqual([filetypes.refused(n) for n in ("a.CBR", "a.cbz", "a.pdf", "a.cb7", "a.zip", "A title", "pdf")],
                             ["a .cbr, which is switched off in Settings, File types", None, None,
                              "a .cb7, which Bag & Board can't open", None, None, None])
            self.on = {"pdf": False}
            self.assertEqual(filetypes.refused("a.pdf"), "a PDF, which is switched off in Settings, File types")
        with mock.patch.object(pdf, "engine", None):
            self.on = {"pdf": True}
            self.assertEqual((filetypes.wanted(), filetypes.refused("a.pdf")), (("cbr", "cbz"), "a PDF, which Bag & Board can't open"))

    def test_never_nothing_at_all(self):
        with mock.patch.object(pdf, "engine", None):
            self.on = {"cbr": False, "cbz": False, "pdf": True}  # the add-on was taken away
            self.assertEqual(filetypes.wanted(), ("cbr", "cbz"))

    def test_a_setting_that_cant_be_read(self):
        def broken():
            raise RuntimeError
        filetypes.use(broken)
        self.assertEqual(filetypes.wanted()[:2], ("cbr", "cbz"))

    def test_checking_what_is_saved(self):
        self.assertEqual(filetypes.checked({"cbr": False}), {"cbr": False, "cbz": True, "pdf": True})
        for bad in ({"cbr": False, "cbz": False, "pdf": False}, {"cbr": 1}, {"cb7": True}, [], None):
            with self.assertRaises(ValueError):
                filetypes.checked(bad)
        with mock.patch.object(pdf, "engine", None), self.assertRaises(ValueError):
            filetypes.checked({"cbr": False, "cbz": False, "pdf": True})


if __name__ == "__main__":
    unittest.main()
