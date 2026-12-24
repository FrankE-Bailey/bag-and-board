import os
import subprocess
import tempfile
import unittest
import zipfile
from unittest import mock

import convert

ZIP_MAGIC, RAR_MAGIC = b"PK\x03\x04", b"Rar!\x1a\x07\x00"
PAGES = ["X 001/01.jpg", "X 001/02.jpg", "X 001/03.jpg", "ComicInfo.xml"]


class FakeUnrar:
    """Stands in for unrar: 'lb' lists PAGES, 'x' writes them into the destination folder."""
    def __init__(self, rc=0, pages=PAGES):
        self.rc, self.pages, self.calls = rc, pages, []

    def __call__(self, args, **kw):
        self.calls.append(args)
        if args[1] == "lb":
            return subprocess.CompletedProcess(args, 0, ("\n".join(self.pages) + "\n").encode(), b"")
        if args[1] == "x":
            dest = args[-1]
            assert dest.endswith(os.sep)
            if self.rc == 0:
                for p in self.pages:
                    full = os.path.join(dest, *p.split("/"))
                    os.makedirs(os.path.dirname(full), exist_ok=True)
                    with open(full, "wb") as f:
                        f.write(b"\xff\xd8page " + p.encode())
            return subprocess.CompletedProcess(args, self.rc, b"", b"")
        raise AssertionError(args)


def write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)
    return path


class TestConvert(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = os.path.join(self.tmp.name, "stage")
        self.work = os.path.join(self.tmp.name, "work")
        os.makedirs(self.work)
        self.cbr = write(os.path.join(self.dir, "X 001 (2020).cbr"), RAR_MAGIC + b"rest")

    def tearDown(self):
        self.tmp.cleanup()

    def leftovers(self):
        return sorted(os.listdir(self.dir)), os.listdir(self.work)

    def test_sniff(self):
        self.assertEqual(convert.sniff(write(os.path.join(self.dir, "a.cbz"), ZIP_MAGIC + b"x")), "zip")
        self.assertEqual(convert.sniff(self.cbr), "rar")
        self.assertIsNone(convert.sniff(write(os.path.join(self.dir, "b.cbz"), b"<html>")))
        self.assertIsNone(convert.sniff(os.path.join(self.dir, "missing.cbz")))

    def test_fix_extension_both_ways(self):
        rar_named_cbz = write(os.path.join(self.dir, "Y 001.cbz"), RAR_MAGIC)
        self.assertEqual(convert.fix_extension(rar_named_cbz), os.path.join(self.dir, "Y 001.cbr"))
        zip_named_cbr = write(os.path.join(self.dir, "Z 001.cbr"), ZIP_MAGIC)
        self.assertEqual(convert.fix_extension(zip_named_cbr), os.path.join(self.dir, "Z 001.cbz"))
        self.assertEqual(convert.fix_extension(self.cbr), self.cbr)  # already right
        # the right name is taken: leave it as it is
        write(os.path.join(self.dir, "W 001.cbr"), RAR_MAGIC)
        clash = write(os.path.join(self.dir, "W 001.cbz"), RAR_MAGIC)
        self.assertEqual(convert.fix_extension(clash), clash)

    def test_converts_pages_in_order(self):
        run = FakeUnrar()
        out = convert.to_cbz(self.cbr, self.work, unrar="unrar", run=run)
        self.assertEqual(out, os.path.join(self.dir, "X 001 (2020).cbz"))
        self.assertTrue(os.path.isfile(self.cbr))  # the source is left for the caller
        with zipfile.ZipFile(out) as z:
            self.assertEqual(z.namelist(), PAGES)
            self.assertTrue(all(i.compress_type == zipfile.ZIP_STORED for i in z.infolist()))
            self.assertEqual(z.read("X 001/02.jpg"), b"\xff\xd8page X 001/02.jpg")
        x = [c for c in run.calls if c[1] == "x"][0]
        self.assertEqual(x[:6], ["unrar", "x", "-p-", "-inul", "-y", self.cbr])
        self.assertEqual(self.leftovers(), (["X 001 (2020).cbr", "X 001 (2020).cbz"], []))

    def test_bad_rar_leaves_original(self):
        with self.assertRaises(convert.ConvertError) as e:
            convert.to_cbz(self.cbr, self.work, unrar="unrar", run=FakeUnrar(rc=3))
        self.assertIn("3", str(e.exception))
        self.assertEqual(self.leftovers(), (["X 001 (2020).cbr"], []))

    def test_no_pages(self):
        with self.assertRaises(convert.ConvertError) as e:
            convert.to_cbz(self.cbr, self.work, unrar="unrar", run=FakeUnrar(pages=["notes.txt"]))
        self.assertIn("holds no pages", str(e.exception))
        self.assertEqual(self.leftovers(), (["X 001 (2020).cbr"], []))

    def test_write_failure_cleans_up(self):
        real, n = zipfile.ZipFile.write, [0]

        def flaky(z, *a, **kw):
            n[0] += 1
            if n[0] == 2:
                raise OSError(28, "No space left on device")
            return real(z, *a, **kw)
        with mock.patch.object(zipfile.ZipFile, "write", flaky):
            with self.assertRaises(convert.ConvertError) as e:
                convert.to_cbz(self.cbr, self.work, unrar="unrar", run=FakeUnrar())
        self.assertIn("No space left", str(e.exception))
        self.assertEqual(self.leftovers(), (["X 001 (2020).cbr"], []))

    def test_existing_cbz_refused(self):
        write(os.path.join(self.dir, "X 001 (2020).cbz"), ZIP_MAGIC)
        with self.assertRaises(convert.ConvertError) as e:
            convert.to_cbz(self.cbr, self.work, unrar="unrar", run=FakeUnrar())
        self.assertIn("X 001 (2020).cbz already exists", str(e.exception))

    def test_no_unrar(self):
        with self.assertRaises(convert.ConvertError):
            convert.to_cbz(self.cbr, self.work, unrar=None, run=FakeUnrar())


class TestListingNeverAsksForAPassword(TestConvert):  # review M2
    def test_lb_has_no_password_prompt(self):
        run = FakeUnrar()
        convert.to_cbz(self.cbr, self.work, unrar="unrar", run=run)
        self.assertIn("-p-", [c for c in run.calls if c[1] == "lb"][0])
