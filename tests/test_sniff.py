import os
import tempfile
import unittest

import sniff

ZIP, RAR = b"PK\x03\x04", b"Rar!\x1a\x07\x00"


class TestSniff(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, name, data):
        p = os.path.join(self.tmp.name, name)
        open(p, "wb").write(data)
        return p

    def test_sniff(self):
        self.assertEqual(sniff.sniff(self.write("a.cbz", ZIP + b"x")), "zip")
        self.assertEqual(sniff.sniff(self.write("a.cbr", RAR)), "rar")
        self.assertIsNone(sniff.sniff(self.write("b.cbz", b"<html>")))
        self.assertIsNone(sniff.sniff(os.path.join(self.tmp.name, "missing.cbz")))

    def test_fix_extension_renames_only(self):
        p = self.write("Y 001.cbz", RAR + b"pages")
        q = sniff.fix_extension(p)
        self.assertEqual(q, os.path.join(self.tmp.name, "Y 001.cbr"))
        self.assertEqual(open(q, "rb").read(), RAR + b"pages")
        z = self.write("Z 001.cbr", ZIP)
        self.assertEqual(sniff.fix_extension(z), os.path.join(self.tmp.name, "Z 001.cbz"))
        right = self.write("R 001.cbr", RAR)
        self.assertEqual(sniff.fix_extension(right), right)
        self.write("W 001.cbr", RAR)
        clash = self.write("W 001.cbz", RAR)
        self.assertEqual(sniff.fix_extension(clash), clash)
