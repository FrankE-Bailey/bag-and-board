"""The library check: every comic tested once, in the background, and the damaged ones remembered."""
import os
import struct
import subprocess
import tempfile
import unittest
import zipfile

import damage
import filing
import store
from tests.test_filing import Run, cbz
from tests.test_library import RAR4_END, rar4, rar4_block


def spoil(path, page):
    """Change one byte inside a page of a .cbz, as a bad disk or a cut-off transfer does."""
    with zipfile.ZipFile(path) as z:
        at = z.getinfo(page).header_offset + 30 + len(page) + 20
    with open(path, "r+b") as f:
        f.seek(at)
        b = f.read(1)
        f.seek(at)
        f.write(bytes([b[0] ^ 255]))
    return path


class TestWrong(unittest.TestCase):
    """filing.wrong_with: what is wrong with a comic, in words; None for a sound one."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.p = lambda n: os.path.join(self.tmp.name, n)

    def tearDown(self):
        self.tmp.cleanup()

    def rar(self, code, said, names=b"p01.jpg\np02.jpg\n"):
        with open(self.p("X 001.cbr"), "wb") as f:
            f.write(b"Rar!\x1a\x07\x00 fake")
        return filing.wrong_with(self.p("X 001.cbr"), unrar="unrar", run=Run({"t": (code, said), "lb": (3 if code else 0, names)}))

    def test_a_sound_comic(self):
        self.assertIsNone(filing.wrong_with(cbz(self.p("X 001.cbz"))))
        self.assertIsNone(self.rar(0, b""))

    def test_a_bad_page_is_named(self):
        p = cbz(self.p("X 001.cbz"), pages=4)
        names = sorted(zipfile.ZipFile(p).namelist())
        spoil(p, names[1])
        self.assertEqual(filing.wrong_with(p), "page 2 of 4 is bad")
        spoil(p, names[3])
        self.assertEqual(filing.wrong_with(p), "pages 2 and 4 of 4 are bad")

    def test_a_zip_cut_short(self):
        p = cbz(self.p("X 001.cbz"))
        with open(p, "r+b") as f:
            f.truncate(os.path.getsize(p) // 2)
        self.assertEqual(filing.wrong_with(p), "it's cut short, or not a whole archive")

    def test_a_fault_outside_the_pages(self):
        p = cbz(self.p("X 001.cbz"), extra={"zz.txt": "a note of some length, for a byte to be changed in it"})
        self.assertIsNone(filing.wrong_with(spoil(p, "zz.txt")))
        with zipfile.ZipFile(self.p("Y 001.cbz"), "w") as z:
            z.writestr("readme.txt", "no pages")
        with self.assertRaises(filing.FilingError):  # it may be a zip of comics: not called damaged, so never replaced
            filing.wrong_with(self.p("Y 001.cbz"))

    def test_a_rar(self):
        one = b"Testing     p01.jpg   100%  OK \n"
        self.assertEqual(self.rar(3, one + b"p02.jpg - checksum error\nTotal errors: 1\n"), "page 2 of 2 is bad")
        self.assertEqual(self.rar(3, one + b"Unexpected end of archive\n"), "it's cut short: 1 page can still be read")
        self.assertEqual(self.rar(11, b""), "it's password-protected")

    def tail(self, end, said=b"Unexpected end of archive\n", files=("p01.jpg", "p02.jpg"), bad=()):
        """What's said of a .cbr whose blocks after its last file are `end`, unrar having passed all but the `bad`."""
        p = self.p("X 001.cbr")
        with open(p, "wb") as f:
            f.write(rar4([(n, b"x" * 50, True) for n in files])[:-RAR4_END] + end)
        out = b"".join(b"Testing     %s   100%%  OK \n" % n.encode() for n in files if n not in bad) + said
        run = Run({"t": (3, out), "lb": (1, "\n".join(files).encode())})
        return filing.wrong_with(p, unrar="unrar", run=run)

    def test_only_the_repair_data_is_cut_short(self):
        rr = rar4_block(0x7a, b"RR", b"r" * 100)
        self.assertIsNone(self.tail(rr[:-60]))
        self.assertIsNone(self.tail(rr + b"\x9c" * 9))
        self.assertIsNone(self.tail(struct.pack("<HBHHI", 0, 0x78, 0x8000, 26, 900) + b"r" * 40))  # an older WinRAR's
        self.assertIsNone(self.tail(b"", said=b"Unexpected end of archive\nTruncated at the service block: recovery record\n"))

    def test_only_scraps_after_the_last_file(self):
        files = ("p01.jpg", "p02.jpg", "scan.nfo")
        self.assertIsNone(self.tail(b"\x0c\x1f\x70" + b"p" * 10, files=files, bad=("scan.nfo",)))

    def test_a_page_may_be_gone_after_the_last_one(self):
        whole = "it's cut short: 2 pages can still be read"
        self.assertEqual(self.tail(b""), whole)
        self.assertEqual(self.tail(rar4_block(0x74, b"p03.jpg", b"x")[:20]), whole)  # the start of another file
        self.assertEqual(self.tail(b"\x0c\x1f\x70" + b"p" * 100), whole)  # more than scraps

    def test_a_page_cut_off_is_damage_though_unrar_warns_too(self):
        rr = rar4_block(0x7a, b"RR", b"r" * 100)
        self.assertEqual(self.tail(rr[:-60], bad=("p02.jpg",)), "it's cut short: 1 page can still be read")
        self.assertEqual(self.tail(b"", bad=("p02.jpg",)), "it's cut short: 1 page can still be read")

    def test_a_zip_missing_its_beginning(self):
        p = cbz(self.p("X 001.cbz"), pages=4)
        with open(p, "rb") as f:
            data = f.read()
        with open(p, "wb") as f:
            f.write(data[40:])
        self.assertIsNotNone(filing.wrong_with(p))

    def test_trouble_that_isnt_the_files(self):
        with self.assertRaises(filing.FilingError):
            self.rar(6, b"")


class TestLibraryCheck(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self.tmp.name, "app.db")
        self.wrong, self.looked, self.slept, self.on = {}, [], [], {}
        c = store.open_db(self.db)
        with c:
            c.execute("insert into series (comic_id, name, year) values ('X', 'X', '2011')")
            c.execute("insert into issues (comic_id, issue_id, annual, number, status, source) values ('X', 'i1', 0, '1', 'Downloaded', 'cv')")
        c.close()
        self.a, self.b = self.add("X 001.cbz", "i1"), self.add("Y 001.cbz", None)
        self.chk = self.new()
        self.chk.set_running(True)

    def tearDown(self):
        self.tmp.cleanup()

    def new(self):
        test = self

        class Cat:
            def settings_get(self, k, d=None):
                return test.on.get(k, d)

            def settings_set(self, k, v):
                test.on[k] = v

        def examine(path):
            self.looked.append(os.path.basename(path))
            w = self.wrong.get(os.path.basename(path))
            if isinstance(w, Exception):
                raise w
            return w
        return damage.LibraryCheck(self.db, Cat(), examine=examine, sleep=self.slept.append, clock=lambda: 1000.0)

    def add(self, name, iid, variant=None):
        p = os.path.join(self.tmp.name, name)
        with open(p, "wb") as f:
            f.write(b"x" * 10)
        self.row(p, iid, variant)
        return p

    def row(self, p, iid, variant=None):
        st = os.stat(p)
        c = store.open_db(self.db)
        with c:
            c.execute("insert or replace into files (key, path, size, mtime, comic_id, issue_id, annual, variant, kind) "
                      "values (?, ?, ?, ?, ?, ?, 0, ?, 'digital')",
                      (os.path.normcase(p), p, st.st_size, int(st.st_mtime), "X" if iid else None, iid, variant))
        c.close()

    def test_off_until_started(self):
        self.chk.set_running(False)
        self.assertEqual((self.chk.run_once(), self.looked), (0, []))
        self.assertFalse(self.new().status()["running"])

    def test_each_file_once_and_again_when_it_changes(self):
        self.assertEqual(self.chk.run_once(), 2)
        self.assertEqual(self.chk.run_once(), 0)
        self.assertEqual(self.new().run_once(), 0)  # remembered over a restart
        with open(self.a, "wb") as f:
            f.write(b"y" * 20)
        self.row(self.a, "i1")
        self.looked.clear()
        self.assertEqual((self.chk.run_once(), self.looked), (1, ["X 001.cbz"]))

    def test_the_damaged_ones(self):
        self.wrong["X 001.cbz"] = "page 2 of 4 is bad"
        self.chk.run_once()
        got = self.chk.damaged()
        self.assertEqual([(f["name"], f["wrong"], f["series"], f["number"], f["issue_id"], f["left"]) for f in got],
                         [("X 001.cbz", "page 2 of 4 is bad", "X", "1", "i1", False)])
        st = self.chk.status()
        self.assertEqual((st["checked"], st["total"], st["damaged"]), (2, 2, 1))
        self.assertTrue(self.chk.is_damaged(self.a))
        self.assertFalse(self.chk.is_damaged(self.b))

    def test_is_damaged_looks_again_before_saying_so(self):
        self.wrong["X 001.cbz"] = "page 2 of 4 is bad"
        self.chk.run_once()
        self.wrong.clear()  # the drive was at fault, not the file
        self.assertFalse(self.chk.is_damaged(self.a))
        self.assertEqual(self.chk.damaged(), [])

    def test_a_file_that_went_or_was_replaced_is_off_the_list(self):
        self.wrong.update({"X 001.cbz": "bad", "Y 001.cbz": "bad"})
        self.chk.run_once()
        os.remove(self.b)
        self.assertEqual([f["name"] for f in self.chk.damaged()], ["X 001.cbz"])
        with open(self.a, "wb") as f:
            f.write(b"a sound copy, longer")
        self.row(self.a, "i1")
        self.assertEqual(self.chk.damaged(), [])

    def test_left_alone(self):
        self.wrong["X 001.cbz"] = "bad"
        self.chk.run_once()
        self.assertTrue(self.chk.leave(os.path.normcase(self.a), True))
        self.assertEqual(self.chk.status()["damaged"], 0)
        self.assertTrue(self.chk.damaged()[0]["left"])
        self.assertFalse(self.chk.leave("nope", True))

    def test_trouble_reading_is_not_damage(self):
        self.wrong["X 001.cbz"] = filing.FilingError("can't be read: the drive went")
        self.chk.run_once()
        st = self.chk.status()
        self.assertEqual((self.chk.damaged(), st["checked"], st["untested"]), ([], 1, 1))
        self.assertEqual(self.chk.run_once(), 0)  # not over and over
        self.wrong.clear()
        self.assertEqual(self.new().run_once(), 1)  # tried again after a restart

    def test_pausing_stops_between_files(self):
        self.chk.sleep = lambda s: self.chk.set_running(False)
        self.assertEqual(self.chk.run_once(), 1)

    def test_one_file_now(self):
        self.chk.set_running(False)
        self.wrong["X 001.cbz"] = "bad"
        self.assertEqual(self.chk.check(os.path.normcase(self.a)), "bad")
        self.assertEqual(self.chk.status()["damaged"], 1)
        with self.assertRaises(KeyError):
            self.chk.check("nope")

    def test_unrar_runs_below_everything_else(self):
        flags = []
        damage.gently(["x"], run=lambda a, **k: flags.append(k["creationflags"]), creationflags=1)
        self.assertEqual(flags, [1 | getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)])


if __name__ == "__main__":
    unittest.main()
