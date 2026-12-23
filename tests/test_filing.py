import os
import shutil
import struct
import tempfile
import unittest
import zipfile

import filing
from filing import Checked, FilingError, check, staged, unpack


def png(height, width=1000):
    return b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR" + struct.pack(">II", width, height) + b"\x08\x02\0\0\0"


def cbz(path, height=3056, pages=3, extra=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with zipfile.ZipFile(path, "w") as z:
        for i in range(pages):
            z.writestr("p%02d.png" % i, png(height))
        for name, data in (extra or {}).items():
            z.writestr(name, data)
    return path


class Run:
    """A stand-in for subprocess.run calling unrar: answers by command, and records the calls."""
    def __init__(self, answers):
        self.answers, self.calls = answers, []

    def __call__(self, args, **kw):
        self.calls.append(args)
        out = self.answers.get(args[1], (0, b""))
        if callable(out):
            out = out(args)
        code, stdout = out
        return type("R", (), {"returncode": code, "stdout": stdout, "stderr": b""})()


class Bin:
    def __init__(self):
        self.got = []

    def __call__(self, path):
        self.got.append(os.path.basename(path))
        os.remove(path)


class TestCheck(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def test_cbz_checked(self):
        self.assertEqual(check(cbz(os.path.join(self.d, "X 001.cbz"))), Checked(3056, "digital", None))
        self.assertEqual(check(cbz(os.path.join(self.d, "Y 001.cbz"), 1450)).kind, "scan")
        p = cbz(os.path.join(self.d, "Z 001 (digital).cbz"))
        self.assertEqual(check(p, measure=lambda path: None).kind, "digital")

    def test_broken_cbz_raises(self):
        p = cbz(os.path.join(self.d, "X 001.cbz"))
        with open(p, "r+b") as f:
            f.truncate(os.path.getsize(p) // 2)
        with self.assertRaises(FilingError):
            check(p)
        empty = os.path.join(self.d, "E 001.cbz")
        with zipfile.ZipFile(empty, "w") as z:
            z.writestr("readme.txt", "no pages")
        with self.assertRaises(FilingError):
            check(empty)

    def test_comicinfo_read(self):
        p = cbz(os.path.join(self.d, "A 001.cbz"),
                extra={"ComicInfo.xml": "<ComicInfo><Series>Batman</Series><Number>402</Number></ComicInfo>"})
        self.assertEqual(check(p).info, {"Series": "Batman", "Number": "402", "Volume": None, "Year": None})
        bad = cbz(os.path.join(self.d, "B 001.cbz"), extra={"ComicInfo.xml": "<ComicInfo><Series>"})
        self.assertIsNone(check(bad).info)
        big = cbz(os.path.join(self.d, "C 001.cbz"), extra={"ComicInfo.xml": "<ComicInfo>" + "x" * (2 << 20) + "</ComicInfo>"})
        self.assertIsNone(check(big).info)

    def test_cbr_uses_unrar_test(self):
        p = os.path.join(self.d, "X 001.cbr")
        with open(p, "wb") as f:
            f.write(b"Rar!\x1a\x07\x00 fake")
        ok = Run({"t": (0, b""), "lb": (0, b"p01.jpg\np02.jpg\n")})
        self.assertEqual(check(p, measure=lambda path: 3056, unrar="unrar", run=ok).kind, "digital")
        self.assertEqual([c[1] for c in ok.calls], ["t", "lb"])
        with self.assertRaises(FilingError):
            check(p, measure=lambda path: 3056, unrar="unrar", run=Run({"t": (3, b"")}))

    def test_cb7_and_pdf_only_need_bytes(self):
        empty = os.path.join(self.d, "X 001.pdf")
        open(empty, "wb").close()
        with self.assertRaises(FilingError):
            check(empty)
        p = os.path.join(self.d, "Y 001.cb7")
        with open(p, "wb") as f:
            f.write(b"7z")
        self.assertEqual(check(p, measure=lambda path: None).kind, "unknown")


class TestUnpack(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = os.path.join(self.tmp.name, "i1")
        os.makedirs(self.d)

    def tearDown(self):
        self.tmp.cleanup()

    def touch(self, name, data=b"x"):
        with open(os.path.join(self.d, name), "wb") as f:
            f.write(data)

    def test_rar_set_extracted_and_recycled(self):
        self.touch("x.part1.rar")
        self.touch("x.part2.rar")

        def extract(args):
            cbz(os.path.join(self.d, "X 001.cbz"))
            return 0, b""
        run, rec = Run({"lb": (0, b"X 001.cbz\n"), "e": extract}), Bin()
        self.assertEqual(sorted(staged(self.d)), ["x.part1.rar", "x.part2.rar"])
        got = unpack(self.d, unrar="unrar", run=run, recycle=rec)
        self.assertEqual(got, [os.path.join(self.d, "X 001.cbz")])
        self.assertEqual(sorted(rec.got), ["x.part1.rar", "x.part2.rar"])
        self.assertEqual(sorted(os.listdir(self.d)), ["X 001.cbz"])
        first = [c for c in run.calls if c[1] == "e"][0]
        self.assertIn(os.path.join(self.d, "x.part1.rar"), first)

    def test_image_only_rar_becomes_cbr(self):
        self.touch("X 001.rar")
        got = unpack(self.d, unrar="unrar", run=Run({"lb": (0, b"p01.jpg\np02.jpg\n")}), recycle=Bin())
        self.assertEqual(got, [os.path.join(self.d, "X 001.cbr")])

    def test_unrar_missing_raises(self):
        self.touch("x.rar")
        with self.assertRaises(FilingError):
            unpack(self.d, unrar=None, run=Run({}), recycle=Bin())

    def test_plain_comics_pass_through(self):
        cbz(os.path.join(self.d, "X 001.cbz"))
        self.touch("info.nfo")
        self.assertEqual(unpack(self.d, unrar=None, run=Run({}), recycle=Bin()), [os.path.join(self.d, "X 001.cbz")])
        self.assertEqual(filing.HOLD_MARK, ".held")


if __name__ == "__main__":
    unittest.main()


BATMAN = {"series": "Batman", "number": "402", "year": 1986, "volume": None}


class TestConfirm(unittest.TestCase):
    def test_confirm(self):
        self.assertIsNone(filing.confirm("Batman 402 (1986) (digital).cbz", None, BATMAN))
        for name in ("Batman 403 (1986).cbz", "Batman 402 (2016).cbz", "Superman 402 (1986).cbz"):
            why = filing.confirm(name, None, BATMAN)
            self.assertIn("Batman #402", why, name)

    def test_confirm_comicinfo_disagrees(self):
        name = "Batman 402 (1986).cbz"
        self.assertEqual(filing.confirm(name, {"Number": "403"}, BATMAN), "ComicInfo.xml says #403")
        self.assertIn("Detective Comics", filing.confirm(name, {"Series": "Detective Comics", "Number": "402"}, BATMAN))
        self.assertIsNone(filing.confirm(name, {"Series": "Batman", "Number": "402.0"}, BATMAN))


class TestDecide(unittest.TestCase):
    D, S, U = Checked(3056, "digital", None), Checked(1450, "scan", None), Checked(None, "unknown", None)

    def test_decide(self):
        scan = {"path": "q:\\a.cbr", "kind": "scan", "height": 1450}
        taller = {"path": "q:\\b.cbr", "kind": "scan", "height": 1700}
        digital = {"path": "q:\\c.cbz", "kind": "digital", "height": 3056}
        self.assertEqual(filing.decide(self.D, False, [])[:2], ("file", None))
        self.assertEqual(filing.decide(self.S, False, [])[:2], ("file", None))
        self.assertEqual(filing.decide(self.D, False, [scan])[:2], ("upgrade", "q:\\a.cbr"))
        self.assertEqual(filing.decide(self.D, False, [scan, taller])[:2], ("upgrade", "q:\\b.cbr"))
        self.assertEqual(filing.decide(self.D, False, [scan, taller], upgrade_from="q:\\a.cbr")[:2], ("upgrade", "q:\\a.cbr"))
        self.assertEqual(filing.decide(self.D, False, [dict(scan, kind="unknown")])[:2], ("upgrade", "q:\\a.cbr"))
        action, old, why = filing.decide(self.D, False, [digital])
        self.assertEqual((action, old), ("not better", None))
        self.assertIn("digital", why)
        self.assertEqual(filing.decide(self.S, False, [scan])[:2], ("not better", None))
        self.assertEqual(filing.decide(self.U, False, [scan])[:2], ("not better", None))
        self.assertEqual(filing.decide(self.S, True, [digital])[:2], ("variant", None))
