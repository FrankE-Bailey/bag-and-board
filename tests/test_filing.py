import os
import shutil
import struct
import tempfile
import unittest
from unittest import mock
import zipfile

import filetypes
import filing
import library_index
from filing import Checked, FilingError, check, staged, unpack, wrong_with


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

    def test_a_fault_outside_the_pages_is_not_damage(self):
        # old scans whose archive has a bad extra block: unrar says 3, though every page's checksum is right
        p = os.path.join(self.d, "X 001.cbr")
        with open(p, "wb") as f:
            f.write(b"Rar!\x1a\x07\x00 fake")
        names = b"X\\p01.jpg\nX\\p02.jpg\nX\n"
        good = b"Testing archive X 001.cbr\n\nTesting     X      OK\nTesting     X\\p01.jpg   \x08\x08\x08\x08  0%\x08\x08\x08\x08 50%  OK \n"
        both = good + b"Testing     X\\p02.jpg   99%\x08\x08\x08\x08100%  OK \nTotal errors: 1\n"
        got = check(p, measure=lambda path: 1500, unrar="unrar", run=Run({"t": (3, both), "lb": (3, names)}))
        self.assertEqual(got.kind, "scan")
        for out in (good + b"X\\p02.jpg - checksum error\nTotal errors: 1\n", both + b"Unexpected end of archive\n"):
            with self.assertRaises(FilingError) as e:
                check(p, measure=lambda path: 1500, unrar="unrar", run=Run({"t": (3, out), "lb": (3, names)}))
            self.assertEqual(e.exception.kind, "damaged")

    def test_a_zip_named_cbr_is_checked_as_what_it_is(self):
        p = cbz(os.path.join(self.d, "X 001.cbr"))
        self.assertEqual(check(p, run=Run({"t": (10, b"")})).kind, "digital")  # unrar isn't asked

    def test_why_a_check_failed(self):
        p = os.path.join(self.d, "X 001.cbr")
        with open(p, "wb") as f:
            f.write(b"Rar!\x1a\x07\x00 fake")
        for code, kind in ((3, "damaged"), (10, "damaged"), (6, "problem"), (8, "problem")):
            with self.assertRaises(FilingError) as e:
                check(p, unrar="unrar", run=Run({"t": (code, b"")}))
            self.assertEqual(e.exception.kind, kind, code)
        with self.assertRaises(FilingError) as e:
            check(p, unrar=None)
        self.assertEqual(e.exception.kind, "problem")
        with self.assertRaises(FilingError) as e:
            check(os.path.join(self.d, "gone.cbz"))
        self.assertEqual(e.exception.kind, "problem")

    def test_cb7_and_pdf_are_refused(self):
        for name, head, said in (("X 001.pdf", b"%PDF", "a PDF"), ("Y 001.CB7", b"7z", "a .cb7")):
            p = os.path.join(self.d, name)
            with open(p, "wb") as f:
                f.write(head)
            for judge in (check, wrong_with):  # wrong_with: the library check, which mustn't call it damaged
                with mock.patch.object(filing.pdf, "engine", None), self.assertRaises(FilingError) as e:
                    judge(p)
                self.assertEqual((str(e.exception), e.exception.kind),
                                 ("%s is %s, which Bag & Board can't open" % (name, said), "unreadable"))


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

    def zip_of(self, name, entries):
        with zipfile.ZipFile(os.path.join(self.d, name), "w") as z:
            for n, data in entries.items():
                z.writestr(n, data)

    def test_zip_of_comics_extracted_unchanged_and_recycled(self):
        inner = cbz(os.path.join(self.tmp.name, "src", "X 001.cbz"))
        with open(inner, "rb") as f:
            raw = f.read()
        self.zip_of("X 001-002 (2020).zip", {"X 001-002/X 001.cbz": raw, "X 001-002/X 002.cbr": b"Rar!\x1a\x07rest",
                                             "readme.txt": b"hi"})
        self.assertEqual(staged(self.d), ["X 001-002 (2020).zip"])
        rec = Bin()
        got = unpack(self.d, unrar=None, run=Run({}), recycle=rec)
        self.assertEqual(sorted(os.path.basename(p) for p in got), ["X 001.cbz", "X 002.cbr"])
        self.assertEqual(rec.got, ["X 001-002 (2020).zip"])
        with open(os.path.join(self.d, "X 001.cbz"), "rb") as f:
            self.assertEqual(f.read(), raw)  # the comic's bytes are never changed

    def test_zip_of_pages_becomes_cbz(self):
        self.zip_of("X 001.zip", {"p01.jpg": b"j", "p02.jpg": b"j"})
        got = unpack(self.d, unrar=None, run=Run({}), recycle=Bin())
        self.assertEqual(got, [os.path.join(self.d, "X 001.cbz")])

    def test_zip_of_nothing_raises(self):
        self.zip_of("X.zip", {"a.txt": b"x"})
        with self.assertRaises(FilingError):
            unpack(self.d, unrar=None, run=Run({}), recycle=Bin())

    def test_zip_name_clash_raises(self):
        cbz(os.path.join(self.d, "X 001.cbz"))
        self.zip_of("pack.zip", {"X 001.cbz": b"PK\x03\x04other"})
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
    def test_confirm_says_when_it_is_from_a_series_of_the_same_name(self):
        why = filing.confirm("Batman 402 (1985).cbz", None, dict(BATMAN, years=[1986], rivals=[1985]))
        self.assertEqual(why, "going by its year, it's from another series called Batman")

    def test_confirm_one_story(self):
        why = "it's only one story from the issue (A story only), not the whole comic"
        self.assertEqual(filing.confirm("Batman 402 (1986) (A story only) (digital).cbz", {"Number": "402 (A Story)"}, BATMAN), why)
        self.assertEqual(filing.confirm("Batman 402 (1986) (digital).cbz", {"Number": "402 (A Story)"}, BATMAN),
                         "it's only one story from the issue (A Story), not the whole comic")
        self.assertIsNone(filing.confirm("Batman 402 (1986) (digital).cbz", {"Number": "402"}, BATMAN))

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

    def test_comicinfo_naming_only_the_parent_series(self):
        hidden = {"series": "Young Hellboy: The Hidden Land", "number": "4", "year": 2021, "volume": None}
        name = "Young Hellboy - The Hidden Land 004 (2021) (digital).cbr"
        for series in ("Young Hellboy", "Young Hellboy (2021)"):
            self.assertIsNone(filing.confirm(name, {"Series": series, "Number": "4"}, hidden), series)
        self.assertEqual(filing.confirm(name, {"Series": "Young Hellboy", "Number": "3"}, hidden), "ComicInfo.xml says #3")
        for info in ({"Series": "Young Hellboy"},  # no number to back it up
                     {"Series": "Hellboy", "Number": "4"},
                     {"Series": "The Hidden Land", "Number": "4"},
                     {"Series": "Young Hellboy: Assault on Castle Death", "Number": "4"}):
            self.assertIn("says the series is", filing.confirm(name, info, hidden) or "", info)

    def test_comicinfo_parent_series_needs_the_whole_name_on_the_file(self):
        hidden = {"series": "Young Hellboy: The Hidden Land", "number": "4", "year": 2021, "volume": None,
                  "aliases": ["Young Hellboy"]}
        other = dict(hidden, aliases=["Hidden Land"])
        info = {"Series": "Young Hellboy", "Number": "4"}
        self.assertIsNone(filing.confirm("Young Hellboy 004 (2021).cbr", info, hidden))  # a name given to it: as before
        self.assertIn("says the series is", filing.confirm("Hidden Land 004 (2021).cbr", info, other) or "")

    def test_comicinfo_series_with_its_years(self):
        name = "Batman 402 (1986).cbz"
        for series in ("Batman (1986-)", "Batman (1986)", "Batman (1940-2011)", "Batman (1986 - )"):
            self.assertIsNone(filing.confirm(name, {"Series": series, "Number": "402"}, BATMAN), series)
        self.assertIn("Detective Comics", filing.confirm(name, {"Series": "Detective Comics (1937-)"}, BATMAN))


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


import threading
import time

import catalogue
import store
from activity import Activity
from journal import Journal


def library_index_key(path):
    import library_index
    return library_index._key(path)


class FakeLib:
    def __init__(self, root):
        self.root, self.have, self.noted, self.rows, self.woken = root, {}, [], {}, 0

    def add(self, path, iid="i1", height=1450, variant=None, tags=(), comic_id="X", annual=0):
        import library_index
        key = library_index._key(path)
        self.rows[key] = dict(key=key, path=path, comic_id=comic_id, issue_id=iid, annual=annual, height=height,
                              size=os.path.getsize(path), tags=list(tags), grp=None, variant=variant,
                              kind="digital" if height >= 2000 else "scan")
        if not variant:
            self.have.setdefault((comic_id, iid, annual), []).append(
                {"path": path, "kind": self.rows[key]["kind"], "height": height})
        return key

    def row(self, key):
        r = self.rows.get(key)
        return dict(r) if r else None

    def rows_for(self, comic_id=None):
        return [dict(r) for r in self.rows.values() if comic_id in (None, r["comic_id"])]

    def roots_now(self):
        return (self.root,)

    def forget(self, keys):
        for k in keys:
            self.rows.pop(k, None)
            for files in self.have.values():
                files[:] = [h for h in files if library_index_key(h["path"]) != k]

    def wake(self):
        self.woken += 1

    def copies_of(self, key):  # as the library index weighs them
        import library_index
        row = self.rows.get(key)
        if row is None:
            return []
        if not row["variant"]:
            return [dict(r) for r in self.rows.values() if not r["variant"]
                    and (r["comic_id"], r["issue_id"], r["annual"]) == (row["comic_id"], row["issue_id"], row["annual"])]
        return [dict(r) for r in self.rows.values()
                if r["variant"] and library_index._twin_key(r) == library_index._twin_key(row)]

    def files_for(self, comic_id, issue_id, annual):
        return list(self.have.get((comic_id, issue_id, annual), []))

    def note(self, issue_id, path, height, comic_id=None, annual=None):
        self.noted.append((issue_id, path, height, comic_id, annual))
        if os.path.basename(os.path.dirname(path)).lower() != "variants":
            self.have.setdefault((comic_id, issue_id, 1 if annual else 0), []).append(
                {"path": path, "kind": "digital" if (height or 0) >= 2000 else "scan", "height": height})



class FilerCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = self.tmp.name
        self.root, self.staging = os.path.join(t, "lib"), os.path.join(t, "staging")
        os.makedirs(os.path.join(t, "bin"))
        self.binned = []

        def recycle(path):
            self.binned.append(os.path.basename(path))
            shutil.move(path, os.path.join(t, "bin", "%d-%s" % (len(self.binned), os.path.basename(path))))
        self.recycle = recycle
        db = os.path.join(t, "app.db")
        self.cat = catalogue.Catalogue(db)
        c = store.open_db(db)
        with c:
            c.execute("insert into series (comic_id, name, year, publisher, location) values ('X', 'X', '2011', 'Image', null)")
            c.execute("insert into issues (issue_id, comic_id, series_name, number, int_number, status, issue_date, "
                      "release_date, annual, deleted, source) values ('i1', 'X', 'X', '1', 1, 'Wanted', '2011-06-01', "
                      "'2011-04-20', 0, 0, 'mylar')")
        c.close()
        self.lib, self.feed = FakeLib(self.root), Activity()
        self.journal = Journal(db, recycle=recycle)
        self.filer = filing.Filer(self.cat, self.lib, self.journal, self.staging, lambda: filing.naming.DEFAULT_TEMPLATE,
                                  feed=self.feed, recycle=recycle)
        self.folder = os.path.join(self.root, "Image", "X", "V2011")

    def tearDown(self):
        self.tmp.cleanup()

    def stage(self, name, height=3056, extra=None):
        return cbz(os.path.join(self.staging, "i1", name), height, extra=extra)

    def file(self, **kw):
        return self.filer.file("i1", "X", False, **kw)

    def said(self):
        return [e["msg"] for e in self.feed.since(0)]


class TestFiler(FilerCase):
    def test_new_issue_filed(self):
        self.stage("X 001 (2011) (digital).cbz")
        out = self.file(source="dc")
        target = os.path.join(self.folder, "X 001 (2011) (digital).cbz")
        self.assertEqual((out.state, out.paths), ("filed", [target]))
        self.assertTrue(os.path.isfile(target))
        self.assertFalse(os.path.exists(os.path.join(self.staging, "i1")))
        self.assertEqual(self.lib.noted, [("i1", target, 3056, "X", False)])
        [b] = self.journal.batches()
        self.assertEqual(b["kind"], "file")
        self.assertEqual([e["op"] for e in b["entries"]], ["mkdir", "mkdir", "mkdir", "mkdir", "move"])
        self.assertTrue(any("filed as X 001 (2011) (digital).cbz in " + os.path.join("Image", "X", "V2011") in m
                            for m in self.said()))
        self.assertIn("filed", [e["event"] for e in self.feed.since(0)])  # for notifications

    def test_a_lettered_number_is_filed(self):
        c = store.open_db(self.cat.path)
        with c:
            c.execute("update issues set number = '1AI'")
        c.close()
        self.stage("X 001AI (2011) (Digital) (Shadowcat-Empire.cbz")
        out = self.file()
        self.assertEqual(out.state, "filed", out.message)
        self.assertTrue(os.path.basename(out.paths[0]).startswith("X 001AI (2011)"), out.paths)
        self.assertEqual(library_index.describe(out.paths[0], 1, 3056)["variant"], None)
        self.stage("X 001 (2011) (Digital).cbz")  # the plain number is another issue
        self.assertEqual(self.file().state, "held")

    def test_upgrade_replaces_scan(self):
        old = cbz(os.path.join(self.folder, "X 001 (2011).cbr"), 1450)
        self.lib.have[("X", "i1", 0)] = [{"path": old, "kind": "scan", "height": 1450}]
        self.stage("X 001 (2011) (digital).cbz")
        out = self.file()
        self.assertEqual(out.state, "filed")
        self.assertFalse(os.path.exists(old))
        self.assertEqual(self.binned, ["X 001 (2011).cbr"])
        self.assertTrue(os.path.isfile(os.path.join(self.folder, "X 001 (2011) (digital).cbz")))
        self.assertTrue(any("upgraded: replaced X 001 (2011).cbr (scan, 1450 px) with X 001 (2011) (digital).cbz" in m
                            for m in self.said()))

    def damaged_copy(self, name, height=3056):
        old = cbz(os.path.join(self.root, "Image", "X", "V2011", name), height)
        self.lib.add(old, height=height)
        self.filer.damaged = lambda p: p == old
        return old

    def test_a_sound_copy_replaces_a_damaged_one(self):
        old = self.damaged_copy("X 001 (old).cbz")
        self.stage("X 001 (2011) (scan).cbz", 1450)  # even a scan for a digital copy
        out = self.file()
        self.assertEqual(out.state, "filed", out.message)
        self.assertIn("replaced the damaged X 001 (old).cbz", out.message)
        self.assertEqual(self.binned, ["X 001 (old).cbz"])
        self.assertFalse(os.path.exists(old))
        self.assertTrue(os.path.isfile(out.paths[0]))

    def test_a_kind_switched_off_is_held(self):
        filetypes.use(lambda: {"cbz": False})
        self.addCleanup(filetypes.use, None)
        p = self.stage("X 001 (2011) (digital).cbz")
        out = self.file()
        self.assertEqual((out.state, out.message),
                         ("held", "X 001 (2011) (digital).cbz is a .cbz, which is switched off in Settings, File types"))
        self.assertIsNone(filing.wrong_with(p))  # one in the library is still a sound comic
        self.assertEqual(self.filer.file_loose(p, "X", "i1", False).state, "filed")  # and one you add yourself is filed

    def test_a_replacement_with_the_same_name(self):
        self.stage("X 001 (2011) (digital).cbz")
        name = os.path.basename(self.file().paths[0])
        folder = os.path.dirname(self.lib.files_for("X", "i1", 0)[0]["path"])
        old = os.path.join(folder, name)
        self.filer.damaged = lambda p: True
        self.stage("X 001 (2011) (digital).cbz", extra={"new.txt": "a sound one"})
        out = self.file()
        self.assertEqual((out.state, out.paths), ("filed", [old]), out.message)
        self.assertEqual((self.binned, os.listdir(folder)), ([name], [name]))
        with zipfile.ZipFile(old) as z:
            self.assertIn("new.txt", z.namelist())
        # undone: the sound copy waits in staging, held, and the damaged one is there to be restored under its own name
        batch = next(b for b in self.journal.batches() if any(e["op"] == "recycle" for e in b["entries"]))
        self.assertEqual(self.filer.undo(batch["id"]), ["Restore %s from the Recycle Bin" % old])
        self.assertEqual((os.listdir(folder), sorted(os.listdir(os.path.join(self.staging, "i1")))),
                         ([], sorted([filing.HOLD_MARK, "X 001 (2011) (digital).cbz"])))

    def test_the_damaged_copy_stays_when_the_recycle_bin_fails(self):
        self.stage("X 001 (2011) (digital).cbz")
        old = self.file().paths[0]
        with open(old, "rb") as f:
            before = f.read()
        self.filer.damaged = lambda p: True
        self.stage("X 001 (2011) (digital).cbz", extra={"new.txt": "a sound one"})

        def fails(path):
            raise OSError("no Recycle Bin")
        self.journal._recycle = self.filer._recycle = fails
        out = self.file()
        self.assertEqual(out.state, "held")
        with open(old, "rb") as f:
            self.assertEqual(f.read(), before)
        self.assertEqual(os.listdir(os.path.dirname(old)), [os.path.basename(old)])
        self.assertIn("X 001 (2011) (digital).cbz", os.listdir(os.path.join(self.staging, "i1")))  # kept, to try again

    def test_a_sound_copy_beside_the_damaged_one_decides(self):
        self.damaged_copy("X 001 (old).cbz")
        self.lib.add(cbz(os.path.join(self.root, "Image", "X", "V2011", "X 001 (good).cbz")), height=3056)
        self.stage("X 001 (2011) (digital).cbz")
        self.assertEqual(self.file().state, "binned")

    def test_upgrade_keeps_a_scan_that_holds_other_issues(self):
        old = cbz(os.path.join(self.folder, "X 001-003 (2011).cbz"), 1450)
        self.lib.have[("X", "i1", 0)] = [{"path": old, "kind": "scan", "height": 1450}]
        self.filer.cat.bundle_of = lambda key: "1-3" if key == filing.library_index._key(old) else None
        self.stage("X 001 (2011) (digital).cbz")
        out = self.file()
        self.assertEqual((out.state, self.binned, os.path.isfile(old)), ("filed", [], True))
        self.assertIn("holds other issues", out.message)

    def test_not_better_is_binned(self):
        have = cbz(os.path.join(self.folder, "X 001 (2011) (digital).cbz"), 3056)
        self.lib.have[("X", "i1", 0)] = [{"path": have, "kind": "digital", "height": 3056}]
        self.stage("X 001 (2011).cbz", 1450)
        out = self.file()
        self.assertEqual(out.state, "binned")
        self.assertIn("you already have a digital copy", out.message)
        self.assertEqual(self.binned, ["X 001 (2011).cbz"])

    def test_copies_that_are_gone_dont_count(self):
        # the index can lag (an undo, a file moved by hand): a copy no longer on disk is no reason to bin a download
        self.lib.have[("X", "i1", 0)] = [{"path": os.path.join(self.folder, "gone.cbz"), "kind": "digital", "height": 3056}]
        self.stage("X 001 (2011) (digital).cbz")
        self.assertEqual(self.file().state, "filed")
        self.assertEqual(self.binned, [])

    def test_recycle_failure_holds_instead_of_raising(self):
        import subprocess
        have = cbz(os.path.join(self.folder, "X 001 (2011) (digital).cbz"), 3056)
        self.lib.have[("X", "i1", 0)] = [{"path": have, "kind": "digital", "height": 3056}]
        self.stage("X 001 (2011).cbz", 1450)

        def broken(path):
            raise subprocess.CalledProcessError(1, "powershell")
        self.filer._recycle = broken
        self.journal._recycle = broken
        out = self.file()
        self.assertEqual(out.state, "held")
        self.assertIn("Recycle Bin", out.message)

    def test_tidy_failure_still_filed(self):
        import subprocess
        self.stage("X 001 (2011) (digital).cbz")
        with open(os.path.join(self.staging, "i1", "info.nfo"), "w") as f:
            f.write("x")

        def broken(path):
            raise subprocess.TimeoutExpired("powershell", 120)
        self.filer._recycle = broken
        self.assertEqual(self.file().state, "filed")

    def test_upgrade_keeps_the_scan_when_the_move_fails(self):
        old = cbz(os.path.join(self.folder, "X 001 (2011).cbr"), 1450)
        self.lib.have[("X", "i1", 0)] = [{"path": old, "kind": "scan", "height": 1450}]
        self.stage("X 001 (2011) (digital).cbz")
        with mock.patch.object(self.journal, "move", side_effect=OSError(28, "No space left")):
            out = self.file()
        self.assertEqual(out.state, "held")
        self.assertTrue(os.path.isfile(old))
        self.assertEqual(self.binned, [])

    def test_source_kept_after_copy_counts_as_filed(self):
        import journal as jmod
        self.stage("X 001 (2011) (digital).cbz")
        real = self.journal.move

        def move(batch, src, dst):
            real(batch, src, dst)
            raise jmod.SourceKept(13, "staging copy in use")
        with mock.patch.object(self.journal, "move", side_effect=move):
            out = self.file()
        self.assertEqual(out.state, "filed")
        self.assertIn("staging copy couldn't be removed", out.message)

    def test_wrong_issue_is_held(self):
        self.stage("X 002 (2011).cbz")
        out = self.file()
        self.assertEqual(out.state, "held")
        with open(os.path.join(self.staging, "i1", filing.HOLD_MARK), encoding="utf-8") as f:
            self.assertIn("doesn't match X #1", f.read())
        self.assertTrue(os.path.isfile(os.path.join(self.staging, "i1", "X 002 (2011).cbz")))

    def test_issue_and_variant_in_one_folder(self):
        self.stage("X 001 (2011) (digital).cbz")
        self.stage("X 001 (2011) (VC - Greg Capullo).cbz")
        self.assertEqual(self.file().state, "filed")
        self.assertTrue(os.path.isfile(os.path.join(self.folder, "X 001 (2011) (digital).cbz")))
        self.assertTrue(os.path.isfile(os.path.join(self.folder, "Variants", "X 001 (2011) (VC - Greg Capullo).cbz")))

    def test_one_bad_file_holds_without_blocking_the_other(self):
        self.stage("X 001 (2011) (digital).cbz")
        self.stage("Y 009 (1999).cbz")
        out = self.file()
        self.assertEqual(out.state, "held")
        self.assertTrue(os.path.isfile(os.path.join(self.folder, "X 001 (2011) (digital).cbz")))
        self.assertEqual(sorted(os.listdir(os.path.join(self.staging, "i1"))), [filing.HOLD_MARK, "Y 009 (1999).cbz"])

    def test_target_exists_is_held(self):
        cbz(os.path.join(self.folder, "X 001 (2011).cbz"), 1000)  # different bytes, and not in the index
        self.stage("X 001 (2011).cbz", 1450)
        out = self.file()
        self.assertEqual(out.state, "held")
        self.assertIn("already in", out.message)

    def test_identical_target_is_binned(self):
        p = self.stage("X 001 (2011).cbz", 1450)
        os.makedirs(self.folder)
        shutil.copy(p, os.path.join(self.folder, "X 001 (2011).cbz"))
        out = self.file()
        self.assertEqual(out.state, "binned")
        self.assertIn("already filed", out.message)

    def test_path_too_long_is_held(self):
        c = store.open_db(self.cat.path)
        with c:
            c.execute("update series set location = ?", (os.path.join(self.root, "d" * 120, "e" * 120),))
        c.close()
        self.stage("X 001 (2011).cbz")
        out = self.file()
        self.assertEqual(out.state, "held")
        self.assertIn("path too long", out.message)

    def test_filing_and_rename_share_one_lock(self):
        self.stage("X 001 (2011) (digital).cbz")
        done = []
        self.filer.lock.acquire()
        t = threading.Thread(target=lambda: done.append(self.file().state))
        t.start()
        time.sleep(0.3)
        self.assertEqual(done, [])
        self.filer.lock.release()
        t.join(10)
        self.assertEqual(done, ["filed"])


class TestLibraryTools(FilerCase):
    def setUp(self):
        super().setUp()
        c = store.open_db(self.cat.path)
        with c:
            c.execute("update series set location = ?", (self.folder,))
        c.close()

    def put(self, name, height=1450, folder=None):
        return cbz(os.path.join(folder or self.folder, name), height)

    def test_rename_preview_only_lists_changes(self):
        self.lib.add(self.put("X 001 (2011).cbz"))
        k = self.lib.add(self.put("X 1.cbr"))
        self.lib.add(self.put("X 001 (VC - Z).cbz", folder=os.path.join(self.folder, "Variants")), variant="VC - Z")
        self.assertEqual(self.filer.rename_preview(), [{"key": k, "path": os.path.join(self.folder, "X 1.cbr"),
                                                        "new_name": "X 001 (2011).cbr"}])
        self.assertEqual(self.filer.rename_preview("other"), [])

    def test_rename_apply_journals_and_undoes(self):
        k = self.lib.add(self.put("X 1.cbr"))
        out = self.filer.rename_apply([k])
        self.assertEqual((out["renamed"], out["problems"]), (1, []))
        new = os.path.join(self.folder, "X 001 (2011).cbr")
        self.assertTrue(os.path.isfile(new))
        self.assertEqual(self.lib.noted[-1][:2], ("i1", new))
        self.assertEqual(self.journal.batches()[0]["kind"], "rename")
        self.assertEqual(self.filer.undo(out["batch"]), [])
        self.assertTrue(os.path.isfile(os.path.join(self.folder, "X 1.cbr")))
        self.assertIsNone(self.lib.row(library_index_key(new)))  # gone from the index now
        self.assertGreater(self.lib.woken, 0)  # and the name it's back under is matched by a pass now

    def test_rename_never_overwrites(self):
        k = self.lib.add(self.put("X 1.cbr"))
        self.put("X 001 (2011).cbr", 3000)
        out = self.filer.rename_apply([k])
        self.assertEqual(out["renamed"], 0)
        self.assertIn("already", out["problems"][0])
        self.assertTrue(os.path.isfile(os.path.join(self.folder, "X 1.cbr")))
        self.assertEqual(self.filer.rename_apply(["nope"])["problems"], ["nope isn't in the library index"])

    def test_keep_duplicate_recycles_the_others(self):
        keep = self.lib.add(self.put("X 001 (2011) (digital).cbz", 3056), height=3056)
        self.lib.add(self.put("X 001 (2011).cbr"))
        self.lib.add(self.put("X 001 (VC - Z).cbz", folder=os.path.join(self.folder, "Variants")), variant="VC - Z")
        out = self.filer.keep_duplicate(keep)
        self.assertEqual((out["recycled"], out["problems"]), (1, []))
        self.assertEqual(self.binned, ["X 001 (2011).cbr"])
        self.assertTrue(os.path.isfile(os.path.join(self.folder, "Variants", "X 001 (VC - Z).cbz")))
        self.assertEqual(self.journal.batches()[0]["kind"], "duplicate")
        self.assertEqual(self.filer.undo(out["batch"]),
                         ["Restore %s from the Recycle Bin" % os.path.join(self.folder, "X 001 (2011).cbr")])

    def test_keep_one_of_a_variant_cover_held_twice(self):
        v = os.path.join(self.folder, "Variants")
        main = self.lib.add(self.put("X 001 (2011) (digital).cbz", 3056), height=3056)
        keep = self.lib.add(self.put("X 001 (2011) (Erik M. Gist Variant).cbz", folder=v), variant="Erik M. Gist Variant")
        self.lib.add(self.put("X - 001 (2011) (Erik M Gist Variant).cbz", folder=v), variant="Erik M Gist Variant")
        self.lib.add(self.put("X 001 (2011) (Games Workshop Variant).cbz", folder=v), variant="Games Workshop Variant")
        out = self.filer.keep_duplicate(keep)
        self.assertEqual((out["recycled"], self.binned), (1, ["X - 001 (2011) (Erik M Gist Variant).cbz"]))
        self.assertTrue(os.path.isfile(self.lib.rows[main]["path"]))  # the issue itself is untouched
        self.assertTrue(os.path.isfile(os.path.join(v, "X 001 (2011) (Games Workshop Variant).cbz")))

    def identical_pair(self):
        """X #1 held twice byte for byte (the tagged name is the better one), a third copy that differs, and a
        variant cover held twice."""
        v = os.path.join(self.folder, "Variants")
        plain = self.put("X 001 (2011).cbz", 3056)
        tagged = os.path.join(self.folder, "X 001 (2011) (digital) (Zone-Empire).cbz")
        shutil.copy(plain, tagged)
        other = self.put("X 001 (2011) (c2c).cbr", 1800)
        cover = self.put("X 001 (2011) (Erik M. Gist Variant).cbz", folder=v)
        twin = os.path.join(v, "X 001 (2011) (Erik M Gist Variant).cbz")  # the same cover, less fully named
        shutil.copy(cover, twin)
        for path in (plain, tagged, other):
            self.lib.add(path, height=3056 if path != other else 1800)
        self.lib.add(cover, variant="Erik M. Gist Variant")
        self.lib.add(twin, variant="Erik M Gist Variant")
        return plain, tagged, other, cover, twin

    def test_identical_copies_are_resolved(self):
        plain, tagged, other, cover, twin = self.identical_pair()
        out = self.filer.resolve_identical()
        self.assertEqual((out["groups"], out["recycled"], out["problems"]), (2, 2, []))
        self.assertEqual(sorted(self.binned), sorted([os.path.basename(plain), os.path.basename(twin)]))
        for kept in (tagged, other, cover):
            self.assertTrue(os.path.isfile(kept))
        self.assertEqual(self.journal.batches()[0]["kind"], "duplicate")
        self.assertNotIn(library_index._key(plain), self.lib.rows)  # off the Duplicates page at once
        self.assertEqual(self.filer.resolve_identical(), dict(groups=0, recycled=0, problems=[], batch=None))

    def test_identical_copies_keep_the_template_name_on_a_tie(self):
        named = self.put("X 001 (2011).cbz", 3056)  # what the naming template makes
        odd = os.path.join(self.folder, "X 001 (0000) (Odd Scan Name).cbz")
        shutil.copy(named, odd)
        self.lib.add(named, height=3056)
        self.lib.add(odd, height=3056)
        self.assertEqual(library_index._score(self.lib.rows[library_index._key(named)]),
                         library_index._score(self.lib.rows[library_index._key(odd)]))
        self.filer.resolve_identical()
        self.assertEqual(self.binned, [os.path.basename(odd)])

    def test_copies_brought_back_by_an_undo_are_left_alone(self):
        plain, tagged, other, cover, twin = self.identical_pair()
        out = self.filer.resolve_identical()
        self.filer.undo(out["batch"])
        shutil.copy(tagged, plain)  # Frank restores them from the Recycle Bin
        shutil.copy(cover, twin)
        self.lib.add(plain, height=3056)
        self.lib.add(twin, variant="Erik M Gist Variant")
        self.assertEqual(self.filer.resolve_identical()["recycled"], 0)

    def test_identical_sweep_after_a_pass(self):
        class Feed:
            def __init__(self):
                self.said = []

            def add(self, src, msg, **kw):
                self.said.append((src, msg))
        plain, tagged, other, cover, twin = self.identical_pair()
        feed, on = Feed(), [False]
        sweep = filing.IdenticalSweep(self.filer, lambda: on[0], feed, threaded=False)
        sweep.after_pass()
        self.assertEqual((self.binned, feed.said), ([], []))  # switched off in Settings
        on[0] = True
        sweep.after_pass()
        self.assertEqual(len(self.binned), 2)
        self.assertEqual(feed.said, [("library", "Removed 2 identical copies of 2 issues or covers to the Recycle Bin "
                                                 "(undo it in Filing history)")])
        sweep.after_pass()
        self.assertEqual(len(feed.said), 1)  # nothing more to say

    def test_keep_duplicate_refuses_a_missing_file(self):
        keep = self.lib.add(self.put("X 001 (2011) (digital).cbz", 3056), height=3056)
        self.lib.add(self.put("X 001 (2011).cbr"))
        os.remove(os.path.join(self.folder, "X 001 (2011) (digital).cbz"))  # undone, but the index still lists it
        with self.assertRaises(ValueError):
            self.filer.keep_duplicate(keep)
        self.assertEqual(self.binned, [])

    def test_move_variant(self):
        k = self.lib.add(self.put("X 001 (VC - Z).cbz"), variant="VC - Z")
        out = self.filer.move_variant(k)
        target = os.path.join(self.folder, "Variants", "X 001 (VC - Z).cbz")
        self.assertEqual(out["path"], target)
        self.assertTrue(os.path.isfile(target))
        self.assertEqual(self.journal.batches()[0]["kind"], "variant")
        with self.assertRaises(ValueError):
            self.filer.move_variant(self.lib.add(self.put("X 001 (2011).cbz")))

    def test_undoing_a_filing_holds_it_in_staging(self):
        self.stage("X 001 (2011) (digital).cbz")
        self.file()
        b = self.journal.batches()[0]["id"]
        self.assertEqual(self.filer.undo(b), [])
        with open(os.path.join(self.staging, "i1", filing.HOLD_MARK), encoding="utf-8") as f:
            self.assertEqual(f.read(), "undone")

    def test_undoing_a_filing_drops_it_from_the_index(self):
        # Star Trek (2023): three filings undone, and the books still showed as had until the next pass, hours later
        self.stage("X 001 (2011) (digital).cbz")
        self.file()
        filed = self.lib.noted[-1][1]
        self.lib.add(filed, height=3056)
        self.assertEqual(self.filer.undo(self.journal.batches()[0]["id"]), [])
        self.assertIsNone(self.lib.row(library_index_key(filed)))
        self.assertEqual(self.lib.files_for("X", "i1", 0), [])


LOST_INFO = {"series": "The Unbelievable Gwenpool: Lost In The Plot", "number": "1", "year": 2018, "volume": None,
             "format": "trade", "count": 1}


class TestConfirmTrades(unittest.TestCase):
    def test_confirm_accepts_trade_names(self):
        kileko = "Gwenpool, The Unbelievable v05 - Lost In The Plot (2018) (Digital) (Kileko-Empire).cbr"
        self.assertIsNone(filing.confirm(kileko, None, LOST_INFO))
        self.assertIn("doesn't match", filing.confirm("001 The Unbelievable Gwenpool 024.cbr", None, LOST_INFO))

    def test_trade_comicinfo_names_the_parent(self):
        # a trade's ComicInfo.xml often says the parent series and the volume number: the name already decided it
        kileko = "Gwenpool, The Unbelievable v05 - Lost In The Plot (2018) (Digital) (Kileko-Empire).cbr"
        self.assertIsNone(filing.confirm(kileko, {"Series": "The Unbelievable Gwenpool", "Number": "5"}, LOST_INFO))


class TestTradeFiling(FilerCase):
    NAME = "The Unbelievable Gwenpool: Lost In The Plot"

    def setUp(self):
        super().setUp()
        c = store.open_db(self.cat.path)
        with c:
            c.execute("update series set name = ?, format = 'trade'", (self.NAME,))
            c.execute("update issues set series_name = ?, issue_date = '2018-01-01', release_date = '2018-01-01'",
                      (self.NAME,))
        c.close()
        self.folder = filing.naming.series_folder(self.root, "Image", self.NAME, "2011")

    def test_trade_filed_with_its_volume(self):
        self.stage("Gwenpool, The Unbelievable v05 - Lost In The Plot (2018) (Digital) (Kileko-Empire).cbz")
        out = self.file(source="dc")
        self.assertEqual(out.state, "filed", self.said())
        name = os.path.basename(out.paths[0])
        self.assertTrue(name.startswith("The Unbelievable Gwenpool Vol. 05 - Lost In The Plot (2018)"), name)
        self.assertEqual(name, "The Unbelievable Gwenpool Vol. 05 - Lost In The Plot (2018) (Digital) (Kileko-Empire).cbz")
        self.assertEqual(self.cat.filing_info("X", "i1", 0)["trade_volume"], 5)


class TestTradeRename(FilerCase):
    def setUp(self):
        super().setUp()
        c = store.open_db(self.cat.path)
        with c:
            c.execute("update series set name = 'The Walking Dead', format = 'trade', location = ?", (self.folder,))
            c.execute("update issues set series_name = 'The Walking Dead', number = '5', int_number = 5")
            c.execute("insert into issues (issue_id, comic_id, series_name, number, int_number, status, issue_date, "
                      "release_date, annual, deleted, source) values ('i2', 'X', 'The Walking Dead', '6', 6, 'Wanted', "
                      "'2011-09-01', null, 0, 0, 'mylar')")
        c.close()

    def test_rename_offers_trade_names(self):
        k = self.lib.add(cbz(os.path.join(self.folder, "The Walking Dead 005 (2011).cbr"), 1450))
        self.assertEqual([(x["key"], x["new_name"]) for x in self.filer.rename_preview()],
                         [(k, "The Walking Dead Vol. 05 (2011).cbr")])


class TestConfirmTradeRuns(unittest.TestCase):
    def test_numbered_run_keeps_the_comicinfo_number_check(self):
        twd = {"series": "The Walking Dead", "number": "5", "year": 2006, "volume": None, "format": "trade", "count": 32}
        name = "The Walking Dead Vol. 05 (2006).cbz"
        self.assertIsNone(filing.confirm(name, {"Series": "The Walking Dead", "Number": "5"}, twd))
        self.assertEqual(filing.confirm(name, {"Number": "6"}, twd), "ComicInfo.xml says #6")


class TestRenameKeepsTradeVolume(FilerCase):
    def test_vol_kept_when_the_catalogue_has_none(self):
        name = "The Unbelievable Gwenpool: Lost In The Plot"
        c = store.open_db(self.cat.path)
        with c:
            c.execute("update series set name = ?, format = 'trade', location = ?", (name, self.folder))
            c.execute("update issues set series_name = ?, issue_date = '2018-01-01'", (name,))
        c.close()
        self.lib.add(cbz(os.path.join(self.folder, "The Unbelievable Gwenpool Vol. 05 - Lost In The Plot (2018).cbz"), 3000))
        self.assertEqual(self.filer.rename_preview(), [])


class TestConfirmOfCount(unittest.TestCase):
    def test_number_with_an_of_count(self):
        astro = {"series": "Astro Hustle", "number": "1", "year": 2019, "volume": None}
        name = "Astro Hustle 01 (of 04) (2019) (digital) (Son of Ultron-Empire).cbr"
        for n in ("01 (of 04)", "1 of 4", "#1 (of 4)"):
            self.assertIsNone(filing.confirm(name, {"Number": n, "Series": "Astro Hustle"}, astro), n)
        self.assertEqual(filing.confirm(name, {"Number": "02 (of 04)"}, astro), "ComicInfo.xml says #02 (of 04)")


RAR = b"Rar!\x1a\x07\x00"


class TestFilingNeverAltersArchives(FilerCase):
    """Hub rule: an altered download is a repack. Filing moves and renames; the bytes (and so the TTH) never change."""
    def setUp(self):
        super().setUp()
        self.filer = filing.Filer(self.cat, self.lib, self.journal, self.staging,
                                  lambda: filing.naming.DEFAULT_TEMPLATE, feed=self.feed, recycle=self.recycle)
        real_check = filing.check

        def check(path, **kw):
            return Checked(3056, "digital", None) if path.lower().endswith(".cbr") else real_check(path, **kw)
        p = mock.patch.object(filing, "check", check)
        p.start()
        self.addCleanup(p.stop)

    @staticmethod
    def digest(path):
        import hashlib
        with open(path, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()

    def test_cbz_filed_byte_identical(self):
        before = self.digest(self.stage("X 001 (2011) (digital).cbz"))
        out = self.file()
        self.assertEqual(out.state, "filed")
        self.assertEqual(self.digest(out.paths[0]), before)

    def test_cbr_filed_byte_identical(self):
        p = os.path.join(self.staging, "i1", "X 001 (2011) (digital).cbr")
        os.makedirs(os.path.dirname(p))
        open(p, "wb").write(RAR + b"pages")
        before = self.digest(p)
        out = self.file()
        self.assertTrue(out.paths[0].endswith(".cbr"))
        self.assertEqual(self.digest(out.paths[0]), before)

    def test_misnamed_rar_only_renamed(self):
        p = os.path.join(self.staging, "i1", "X 001 (2011) (digital).cbz")
        os.makedirs(os.path.dirname(p))
        open(p, "wb").write(RAR + b"pages")
        before = self.digest(p)
        out = self.file()
        self.assertTrue(out.paths[0].endswith(".cbr"))
        self.assertEqual(self.digest(out.paths[0]), before)


class TestVariantDownloads(FilerCase):
    """A variant from a search downloads into its own staging folder, marked, and is filed into Variants."""
    SUB = "i1.v0badc0de"

    def stage_variant(self, name, label="Cover Only"):
        cbz(os.path.join(self.staging, self.SUB, name), 1450)
        with open(os.path.join(self.staging, self.SUB, filing.VARIANT_MARK), "w", encoding="utf-8") as f:
            f.write(label)

    def test_variant_folder_files_into_variants(self):
        self.stage_variant("X 001 (2011) (Cover Only) (ScanDog).cbz")
        out = self.filer.file("i1", "X", False, sub=self.SUB)
        self.assertEqual(out.state, "filed")
        self.assertTrue(os.path.isfile(os.path.join(self.folder, "Variants", "X 001 (2011) (Cover Only) (ScanDog).cbz")))
        self.assertFalse(os.path.exists(os.path.join(self.staging, self.SUB)))
        self.assertEqual(self.lib.noted[0][0], "i1")

    def test_marked_folder_is_a_variant_whatever_the_name(self):
        self.stage_variant("X 001 (2011) (Ross).cbz", "Alex Ross Variant Cover")
        self.assertEqual(self.filer.file("i1", "X", False, sub=self.SUB).state, "filed")
        self.assertEqual(os.listdir(os.path.join(self.folder, "Variants")), ["X 001 (2011) (Ross).cbz"])
        self.assertFalse(os.path.exists(os.path.join(self.folder, "X 001 (2011) (Ross).cbz")))

    def test_the_same_cover_under_another_name_isnt_filed_twice(self):
        v = os.path.join(self.folder, "Variants")
        have = cbz(os.path.join(v, "X 001 (2011) (Erik M. Gist Variant) (Digital).cbz"), 3056)
        self.lib.add(have, variant="Erik M. Gist Variant")
        os.makedirs(os.path.join(self.staging, self.SUB))
        shutil.copy(have, os.path.join(self.staging, self.SUB, "X - 001 (2011) (Erik M Gist Variant) (Digital).cbz"))
        with open(os.path.join(self.staging, self.SUB, filing.VARIANT_MARK), "w", encoding="utf-8") as f:
            f.write("Erik M Gist Variant")
        out = self.filer.file("i1", "X", False, sub=self.SUB)
        self.assertEqual(out.state, "binned")
        self.assertIn("you already have this cover", out.message)
        self.assertEqual(os.listdir(v), ["X 001 (2011) (Erik M. Gist Variant) (Digital).cbz"])

    def test_variant_never_replaces_the_issue(self):
        cbz(os.path.join(self.folder, "X 001 (2011) (Zone).cbz"), 1450)
        self.lib.have[("X", "i1", 0)] = [{"path": os.path.join(self.folder, "X 001 (2011) (Zone).cbz"), "kind": "scan", "height": 1450}]
        self.stage_variant("X 001 (2011) (Cover Only) (digital).cbz")
        self.assertEqual(self.filer.file("i1", "X", False, sub=self.SUB).state, "filed")
        self.assertTrue(os.path.isfile(os.path.join(self.folder, "X 001 (2011) (Zone).cbz")))
        self.assertEqual(self.binned, [filing.VARIANT_MARK])

    def test_undoing_a_filed_variant_keeps_it_a_variant(self):
        self.stage_variant("X 001 (2011) (Ross).cbz", "Alex Ross Variant Cover")
        self.filer.file("i1", "X", False, sub=self.SUB)
        self.assertEqual(self.filer.undo(self.journal.batches()[0]["id"]), [])
        sub = os.path.join(self.staging, self.SUB)
        self.assertTrue(os.path.isfile(os.path.join(sub, filing.HOLD_MARK)))
        self.assertTrue(os.path.isfile(os.path.join(sub, filing.VARIANT_MARK)))

    def _long_location(self, name, variant=True):
        """A series folder long enough that name in it (in Variants for a variant) is exactly MAX_PATH long."""
        base = os.path.join(self.root, "")
        extra = len(os.path.join("Variants", "")) if variant else 0
        loc = base + "p" * (filing.MAX_PATH - len(base) - 1 - extra - len(name))
        c = store.open_db(self.cat.path)
        with c:
            c.execute("update series set location = ?", (loc,))
        c.close()
        self.assertEqual(len(os.path.join(loc, "Variants" if variant else "", name)), filing.MAX_PATH)
        return loc

    def test_a_variant_too_long_drops_its_tags_but_keeps_its_label(self):
        name = "X 001 (2011) (Cover C Chippendale Variant) (Digital) (MikeNY76-Empire).cbz"
        loc = self._long_location(name)
        self.stage_variant(name, "Cover C Chippendale Variant")
        out = self.filer.file("i1", "X", False, sub=self.SUB)
        self.assertEqual(out.state, "filed", out.message)
        self.assertEqual(os.listdir(os.path.join(loc, "Variants")), ["X 001 (2011) (Cover C Chippendale Variant).cbz"])

    def test_two_shortened_variants_never_share_a_name(self):
        name = "X 001 (2011) (Cover C Chippendale Variant) (Digital) (MikeNY76-Empire).cbz"
        loc = self._long_location(name)
        cbz(os.path.join(loc, "Variants", "X 001 (2011) (Cover C Chippendale Variant).cbz"), 1000)  # other bytes
        self.stage_variant(name, "Cover C Chippendale Variant")
        out = self.filer.file("i1", "X", False, sub=self.SUB)
        self.assertEqual(out.state, "filed", out.message)
        self.assertEqual(sorted(os.listdir(os.path.join(loc, "Variants"))),
                         ["X 001 (2011) (Cover C Chippendale Variant) (2).cbz",
                          "X 001 (2011) (Cover C Chippendale Variant).cbz"])

    def test_a_shortened_variant_already_filed_is_binned(self):
        name = "X 001 (2011) (Cover C Chippendale Variant) (Digital) (MikeNY76-Empire).cbz"
        loc = self._long_location(name)
        self.stage_variant(name, "Cover C Chippendale Variant")
        os.makedirs(os.path.join(loc, "Variants"))
        shutil.copy(os.path.join(self.staging, self.SUB, name),
                    os.path.join(loc, "Variants", "X 001 (2011) (Cover C Chippendale Variant).cbz"))
        out = self.filer.file("i1", "X", False, sub=self.SUB)
        self.assertEqual(out.state, "binned", out.message)
        self.assertIn("already filed", out.message)

    def test_an_issue_too_long_drops_its_tags(self):
        name = "X 001 (2011) (Digital) (MikeNY76-Empire).cbz"
        loc = self._long_location(name, variant=False)
        self.stage(name)
        out = self.file()
        self.assertEqual(out.state, "filed", out.message)
        self.assertEqual(os.listdir(loc), ["X 001 (2011).cbz"])


class TestFileBundle(FilerCase):
    def setUp(self):
        super().setUp()
        c = store.open_db(self.cat.path)
        with c:
            for n in (2, 3, 9):
                c.execute("insert into issues (issue_id, comic_id, series_name, number, int_number, status, issue_date, annual, "
                          "deleted, source) values (?, 'X', 'X', ?, ?, 'Wanted', '2011-07-01', 0, 0, 'mylar')", ("i%d" % n, str(n), n))
        c.close()
        note = self.lib.note

        def noted(issue_id, path, *a):  # the real index writes the file's row, which a bundle hangs on
            note(issue_id, path, *a)
            c = store.open_db(self.cat.path)
            with c:
                c.execute("insert into files (key, path, comic_id, issue_id, annual, size, mtime, kind, how, seen_at) values "
                          "(?, ?, 'X', ?, 0, 1, 1, 'digital', 'assigned', 1)", (library_index._key(path), path, issue_id))
            c.close()
        self.lib.note = noted

    def test_a_bundle_is_filed_by_its_range_and_marked(self):
        self.stage("X 001-003 (2011) (digital).cbz", extra={"ComicInfo.xml": "<ComicInfo><Series>X</Series><Number>1-3</Number></ComicInfo>"})
        out = self.file()
        target = os.path.join(self.folder, "X 001-003 (2011) (digital).cbz")
        self.assertEqual((out.state, out.paths), ("filed", [target]), out.message)
        self.assertIn("a bundle: #1, #2, #3", out.message)
        self.assertEqual(self.cat.bundle_of(library_index._key(target)), "1-3")

    def test_a_range_without_the_issue_is_held(self):
        self.stage("X 002-003 (2011).cbz")
        self.assertEqual(self.file().state, "held")
