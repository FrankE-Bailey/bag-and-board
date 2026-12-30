import os
import tempfile
import threading
import unittest
import zipfile
from unittest import mock

import catalogue
import reader
from tests.test_library import jpeg, png, rar4, rar5


class ReaderCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cache = os.path.join(self.tmp.name, "cache")
        self.extracted = []
        self.r = reader.Reader(self.cache, extract=self.extract, max_books=2)

    def tearDown(self):
        self.tmp.cleanup()

    def extract(self, path, dest):
        """Stands in for unrar: writes each page the test archive holds, by name, into dest."""
        self.extracted.append(path)
        for name, data in self.contents[path]:
            full = os.path.join(dest, *name.split("/"))
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "wb") as f:
                f.write(data)

    def write(self, name, data):
        p = os.path.join(self.tmp.name, name)
        with open(p, "wb") as f:
            f.write(data)
        return p

    def zip(self, name, files):
        p = os.path.join(self.tmp.name, name)
        with zipfile.ZipFile(p, "w") as z:
            for n, data in files:
                z.writestr(n, data)
        return p


class TestPageOrder(unittest.TestCase):
    def test_natural_order_and_only_pages(self):
        names = ["p10.jpg", "p2.jpg", "P1.jpg", "__MACOSX/._p1.jpg", "._x.jpg", "info.txt", "Thumbs.db",
                 "sub/p3.png", "folder/"]
        self.assertEqual(reader.page_names(names), ["P1.jpg", "p2.jpg", "p10.jpg", "sub/p3.png"])

    def test_numbers_inside_names(self):
        self.assertEqual(reader.page_names(["Saga 001 - p100.jpg", "Saga 001 - p20.jpg", "Saga 001 - p3.webp"]),
                         ["Saga 001 - p3.webp", "Saga 001 - p20.jpg", "Saga 001 - p100.jpg"])


class TestZip(ReaderCase):
    def test_pages_and_bytes(self):
        p = self.zip("a.cbz", [("p2.jpg", jpeg(10, 20)), ("p10.png", png(5, 5)), ("p1.jpg", jpeg(1, 1)),
                               ("notes.txt", b"hi")])
        self.assertEqual(self.r.pages(p), ["p1.jpg", "p2.jpg", "p10.png"])
        data, ctype = self.r.page(p, 2)
        self.assertEqual((data, ctype), (png(5, 5), "image/png"))
        self.assertEqual(self.r.page(p, 0), (jpeg(1, 1), "image/jpeg"))

    def test_which_pages_are_wide(self):
        big = b"\xff\xd8\xff\xe1\xff\xff" + b"\x00" * 0xFFFD + jpeg(300, 200)[2:]  # its size is past the first 64 KB
        p = self.zip("a.cbz", [("p1.jpg", jpeg(100, 200)), ("p2.jpg", jpeg(300, 200)), ("p3.jpg", jpeg(200, 200)), ("p4.png", png(9, 5)),
                               ("p5.jpg", b"not a picture"), ("p6.jpg", big)])
        self.assertEqual(self.r.wide(p), [1, 3, 5])
        self.assertEqual(self.r.wide(p), [1, 3, 5])

    def test_page_out_of_range(self):
        p = self.zip("a.cbz", [("p1.jpg", jpeg(1, 1))])
        for n in (-1, 1, 99):
            with self.assertRaises(reader.ReadError) as e:
                self.r.page(p, n)
            self.assertEqual(e.exception.status, 404)

    def test_no_pages(self):
        p = self.zip("a.cbz", [("notes.txt", b"hi")])
        self.assertEqual(self.r.pages(p), [])

    def test_not_a_comic(self):
        p = self.write("a.cbz", b"not an archive at all")
        with self.assertRaises(reader.ReadError) as e:
            self.r.pages(p)
        self.assertEqual(e.exception.status, 415)


class TestRar(ReaderCase):
    def test_stored_pages_are_read_in_place(self):
        p = self.write("a.cbr", rar4([("p2.jpg", jpeg(2, 2), True), ("p1.jpg", jpeg(1, 1), True)]))
        self.assertEqual(self.r.pages(p), ["p1.jpg", "p2.jpg"])
        self.assertEqual(self.r.page(p, 1), (jpeg(2, 2), "image/jpeg"))
        self.assertEqual(self.extracted, [])  # no unpacking for pages kept as they are

    def test_a_clipped_end_still_opens(self):
        p = self.write("a.cbr", rar4([("p1.jpg", jpeg(1, 1), False)])[:-7] + b"\x0c\x1f\xd5\x00\x80\x40\x00\x01")
        self.contents = {p: [("p1.jpg", jpeg(1, 1))]}
        with mock.patch.object(reader.library, "_unrar_names", lambda path: ["p1.jpg"]):
            self.assertEqual(self.r.pages(p), ["p1.jpg"])
            self.assertEqual(self.r.page(p, 0), (jpeg(1, 1), "image/jpeg"))

    def test_a_beginning_gone_still_opens(self):
        p = self.write("a.cbr", rar4([("p1.jpg", jpeg(1, 1), False)])[6:])
        self.contents = {p: [("p1.jpg", jpeg(1, 1))]}
        with mock.patch.object(reader.library, "_unrar_names", lambda path: ["p1.jpg"]):  # unrar finds its pages all the same
            self.assertEqual(self.r.page(p, 0), (jpeg(1, 1), "image/jpeg"))

    def test_wide_pages_of_a_rar(self):
        stored = self.write("a.cbr", rar4([("p1.jpg", jpeg(1, 2), True), ("p2.jpg", jpeg(4, 2), True)]))
        self.assertEqual((self.r.wide(stored), self.extracted), ([1], []))
        files = [("x/p1.jpg", jpeg(4, 2)), ("x/p2.jpg", jpeg(1, 2)), ("x/p3.jpg", jpeg(4, 2))]
        packed = self.write("b.cbr", rar5([(n, d, False) for n, d in files]))
        self.contents = {packed: files}
        self.r.page(packed, 0)
        self.assertEqual(self.r.wide(packed), [0, 2])
        self.assertEqual(self.extracted, [packed])

    def test_wide_pages_beside_a_damaged_one(self):
        files = [("p1.jpg", jpeg(4, 2)), ("p2.jpg", jpeg(4, 2)), ("p3.jpg", jpeg(4, 2))]
        packed = self.write("b.cbr", rar5([(n, d, False) for n, d in files]))
        self.contents = {packed: [files[0], files[2]]}  # unrar left the bad page out
        self.assertEqual(self.r.wide(packed), [0, 2])
        z = self.zip("a.cbz", files)
        with zipfile.ZipFile(z) as f:
            at = f.getinfo("p2.jpg").header_offset
        with open(z, "r+b") as f:  # the page's own header is gone
            f.seek(at)
            f.write(b"\0" * 8)
        self.assertEqual(self.r.wide(z), [0, 2])

    def test_packed_pages_unpack_the_book_once(self):
        files = [("x/p2.jpg", jpeg(2, 2)), ("x/p1.jpg", jpeg(1, 1)), ("x/p10.jpg", jpeg(3, 3))]
        p = self.write("b.cbr", rar5([(n, d, False) for n, d in files]))
        self.contents = {p: files}
        self.assertEqual(self.r.pages(p), ["x/p1.jpg", "x/p2.jpg", "x/p10.jpg"])
        self.assertEqual(self.r.page(p, 2), (jpeg(3, 3), "image/jpeg"))
        self.assertEqual(self.r.page(p, 0), (jpeg(1, 1), "image/jpeg"))
        self.assertEqual(self.extracted, [p])

    def test_only_the_newest_books_stay_unpacked(self):
        books = []
        for n in range(3):
            files = [("p1.jpg", jpeg(n + 1, 1))]
            p = self.write("%d.cbr" % n, rar4([(a, d, False) for a, d in files]))
            books.append(p)
            self.contents = dict(getattr(self, "contents", {}), **{p: files})
            self.r.page(p, 0)
        self.assertEqual(len(os.listdir(self.cache)), 2)  # max_books
        self.r.page(books[0], 0)  # unpacked again
        self.assertEqual(self.extracted, books + [books[0]])

    def test_books_opened_at_the_same_moment_keep_their_order(self):
        with mock.patch("reader.time.time_ns", return_value=1_700_000_000_000_000_000):  # a clock that moves in steps
            for _ in range(5):
                a, b, c = (self.packed("%s%d.cbr" % (n, _)) for n in "abc")
                self.extracted.clear()
                for p in (a, b, c, b, c):
                    self.r.page(p, 0)
                self.assertEqual(self.extracted, [a, b, c])

    def packed(self, name, pages=1):
        files = [("p%d.jpg" % (n + 1), jpeg(n + 1, 1)) for n in range(pages)]
        p = self.write(name, rar4([(a, d, False) for a, d in files]))
        self.contents = dict(getattr(self, "contents", {}), **{p: files})
        return p

    def test_a_book_still_being_unpacked_is_never_trimmed(self):
        slow, others = self.packed("slow.cbr", 2), [self.packed("%d.cbr" % n) for n in range(4)]
        half, go = threading.Event(), threading.Event()

        def extract(path, dest):
            if path != slow:
                return self.extract(path, dest)
            for name, data in self.contents[path]:
                with open(os.path.join(dest, name), "wb") as f:
                    f.write(data)
                if name == "p1.jpg":  # halfway: other books finish, and trim, now
                    half.set()
                    go.wait(10)
        self.r.extract = extract
        got = []
        t = threading.Thread(target=lambda: got.append(self.r.page(slow, 0)))
        t.start()
        self.assertTrue(half.wait(10))
        for p in others:
            self.r.page(p, 0)
        go.set()
        t.join(10)
        self.assertEqual(got, [(jpeg(1, 1), "image/jpeg")])
        self.assertEqual(self.r.page(slow, 1), (jpeg(2, 1), "image/jpeg"))

    def test_a_book_missing_pages_is_unpacked_again(self):
        p = self.packed("a.cbr", 3)
        self.r.page(p, 0)
        folder = os.path.join(self.cache, os.listdir(self.cache)[0])
        os.remove(os.path.join(folder, "p2.jpg"))
        self.assertEqual(self.r.page(p, 1), (jpeg(2, 1), "image/jpeg"))
        self.assertEqual(self.extracted, [p, p])

    def test_a_page_unrar_never_gives_is_only_tried_twice(self):
        p = self.packed("a.cbr", 2)
        self.contents[p] = self.contents[p][:1]
        for _ in range(3):
            with self.assertRaises(reader.ReadError) as e:
                self.r.page(p, 1)
            self.assertEqual(e.exception.status, 415)
        self.assertEqual(self.r.page(p, 0), (jpeg(1, 1), "image/jpeg"))
        self.assertEqual(self.extracted, [p, p])

    def test_the_archive_itself_is_never_changed(self):
        data = rar4([("p1.jpg", jpeg(1, 1), False)])
        p = self.write("c.cbr", data)
        self.contents = {p: [("p1.jpg", jpeg(1, 1))]}
        before = os.stat(p).st_mtime_ns
        self.r.page(p, 0)
        with open(p, "rb") as f:
            self.assertEqual(f.read(), data)
        self.assertEqual(os.stat(p).st_mtime_ns, before)


class TestUnrarExtract(unittest.TestCase):
    """unrar leaves out the pages that fail their checksum, so what it wrote is good, whatever its error code."""

    def run_unrar(self, code, writes):
        with tempfile.TemporaryDirectory() as d:
            def run(args, **kw):
                for n in writes:
                    with open(os.path.join(d, n), "wb") as f:
                        f.write(b"x")
                return mock.Mock(returncode=code)
            with mock.patch.object(reader.library, "UNRAR", "unrar"), mock.patch.object(reader.subprocess, "run", run):
                reader._unrar_extract("a.cbr", d)

    def test_pages_that_came_out_are_kept(self):
        self.run_unrar(3, ["p01.jpg"])

    def test_nothing_came_out(self):
        for code, writes in ((3, []), (3, ["info.txt"]), (9, ["p01.jpg"])):  # 9: the disk is full, so more is missing
            with self.assertRaises(reader.ReadError):
                self.run_unrar(code, writes)


class TestReadState(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        path = os.path.join(self.tmp.name, "app.db")
        catalogue.Catalogue(path)
        self.now = [100.0]
        self.s = reader.ReadState(path, clock=lambda: self.now[0])

    def tearDown(self):
        self.tmp.cleanup()

    def test_position_then_finished_at_the_last_page(self):
        self.assertIsNone(self.s.get("10", "101", 0))
        self.assertEqual(self.s.save("10", "101", 0, 3, 20), {"page": 3, "pages": 20, "finished": False, "updated": 100.0})
        self.now[0] = 200.0
        self.assertTrue(self.s.save("10", "101", 0, 19, 20)["finished"])
        self.assertTrue(self.s.save("10", "101", 0, 0, 20)["finished"])  # reading it again keeps it read
        self.assertEqual(self.s.get("10", "101", 0)["page"], 0)

    def test_bad_positions(self):
        for page, pages in ((-1, 5), (5, 5), (0, 0), ("1", 5), (True, 5)):
            with self.assertRaises(reader.ReadError, msg=(page, pages)):
                self.s.save("10", "101", 0, page, pages)

    def test_mark_and_series_map(self):
        self.s.save("10", "101", 0, 2, 20)
        self.s.mark("10", "102", 0, True)
        self.s.mark("10", "101", 1, True)
        self.s.save("20", "201", 0, 1, 5)
        got = self.s.series("10")
        self.assertEqual(sorted(got), ["101:0", "101:1", "102:0"])
        self.assertEqual((got["101:0"]["finished"], got["102:0"]["finished"]), (False, True))
        self.s.mark("10", "102", 0, False)
        self.assertNotIn("102:0", self.s.series("10"))

    def test_unread_forgets_the_issue_altogether(self):
        self.s.save("10", "101", 0, 7, 20)
        self.s.mark("10", "101", 0, False)
        self.assertIsNone(self.s.get("10", "101", 0))
        self.assertEqual(self.s.recent(), [])  # so Continue reading doesn't offer it

    def test_reset_forgets_one_series_only(self):
        self.s.save("10", "101", 0, 2, 20)
        self.s.mark("10", "102", 0, True)
        self.s.mark("10", "101", 1, True)
        self.s.save("20", "201", 0, 1, 5)
        self.assertEqual(self.s.reset("10"), 3)
        self.assertEqual(self.s.series("10"), {})
        self.assertEqual(list(self.s.series("20")), ["201:0"])
        self.assertEqual(self.s.reset("10"), 0)


if __name__ == "__main__":
    unittest.main()
