import os
import tempfile
import threading
import unittest

import covers

JPEG = b"\xff\xd8\xff\xe0" + b"j" * 40
PNG = b"\x89PNG\r\n\x1a\n" + b"p" * 40


class FakeCat:
    def __init__(self, urls=None, series_urls=None, issues=None):
        self.urls = urls or {}
        self.series_urls = series_urls or {}
        self.issues = issues or {}
        self.own = {}  # (cid, iid, annual) -> the file whose first page is shown instead
        self.own_series = {}

    def own_cover(self, cid, iid, annual):
        return self.own.get((cid, iid, 1 if annual else 0))

    def own_series_cover(self, cid):
        return self.own_series.get(cid)

    def issue_cover_url(self, cid, iid, annual):
        return self.urls.get((cid, iid, 1 if annual else 0))

    def series_cover_url(self, cid):
        return self.series_urls.get(cid)

    def gallery(self, cid, today, annuals_on, now=None):
        return self.issues.get(cid, [])


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class CoversCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = os.path.join(self.tmp.name, "covers")
        self.fetched = []
        self.reply = JPEG
        self.clock = Clock()

    def tearDown(self):
        self.tmp.cleanup()

    def fetch(self, url):
        self.fetched.append(url)
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply

    def make(self, cat, **kw):
        kw.setdefault("read_file", lambda p: None)
        return covers.Covers(cat, self.dir, fetch=self.fetch, clock=self.clock, **kw)


class TestCvUrl(unittest.TestCase):
    def test_cv_url_rewrites(self):
        dead = "https://comicvine1.cbsistatic.com/uploads/scale_small/6/67663/6657912-01.jpg"
        self.assertEqual(covers.cv_url(dead, "scale_large"),
                         "https://comicvine.gamespot.com/a/uploads/scale_large/6/67663/6657912-01.jpg")
        for seg in ("original", "scale_medium", "square_avatar", "screen_kubrick"):
            u = "https://comicvine.gamespot.com/a/uploads/%s/6/67663/1-01.jpg" % seg
            self.assertEqual(covers.cv_url(u, "scale_small"),
                             "https://comicvine.gamespot.com/a/uploads/scale_small/6/67663/1-01.jpg")
        self.assertEqual(covers.cv_url("https://example.com/x.jpg", "scale_small"), "https://example.com/x.jpg")


class TestIssueCovers(CoversCase):
    URL = "https://comicvine.gamespot.com/a/uploads/scale_small/1/a1.jpg"

    def test_fetch_once_then_cache(self):
        c = self.make(FakeCat(urls={("A", "a1", 0): self.URL}))
        p = c.issue("A", "a1", 0, "large")
        self.assertEqual(self.fetched, [self.URL.replace("scale_small", "scale_large")])
        with open(p, "rb") as f:
            self.assertEqual(f.read(), JPEG)
        self.assertTrue(p.endswith(".jpg"))
        self.assertEqual(c.issue("A", "a1", 0, "large"), p)
        self.assertEqual(len(self.fetched), 1)
        self.reply = PNG
        self.assertTrue(c.issue("A", "a1", 0, "small").endswith(".png"))  # each size is cached apart
        self.assertEqual(len(self.fetched), 2)

    def own(self):
        cat = FakeCat(urls={("A", "a1", 0): self.URL}, series_urls={"A": self.URL})
        self.pages = {"q:/a1.cbz": PNG}
        self.opened = []
        return cat, self.make(cat, read_file=lambda p: self.opened.append(p) or self.pages.get(p))

    def body(self, p):
        with open(p, "rb") as f:
            return f.read()

    def test_the_comics_own_cover_instead(self):
        cat, c = self.own()
        self.assertEqual(self.body(c.issue("A", "a1", 0, "small")), JPEG)
        cat.own[("A", "a1", 0)] = dict(key="k1", path="q:/a1.cbz", size=5, mtime=1)
        cat.own_series["A"] = ("a1", 0)
        for size in ("small", "large"):
            self.assertEqual(self.body(c.issue("A", "a1", 0, size)), PNG)
        self.assertEqual(self.body(c.series("A")), PNG)
        self.assertEqual(self.opened, ["q:/a1.cbz"])  # read once
        cat.own[("A", "a1", 0)].update(size=6)  # the file was replaced by a better one
        self.pages["q:/a1.cbz"] = PNG + b"new"
        self.assertEqual(self.body(c.issue("A", "a1", 0, "small")), PNG + b"new")
        cat.own.clear(), cat.own_series.clear()
        self.assertEqual(self.body(c.issue("A", "a1", 0, "small")), JPEG)
        self.assertEqual(self.body(c.series("A")), JPEG)

    def test_a_comic_that_cant_be_read_keeps_comicvines_cover(self):
        cat, c = self.own()
        cat.own[("A", "a1", 0)] = f = dict(key="k1", path="q:/gone.cbz", size=5, mtime=1)
        self.assertIsNone(c.own(f))
        self.assertEqual(self.body(c.issue("A", "a1", 0, "small")), JPEG)

    def test_not_an_image(self):
        self.reply = b"<!doctype html><html>busy</html>"
        c = self.make(FakeCat(urls={("A", "a1", 0): self.URL}))
        self.assertIsNone(c.issue("A", "a1", 0, "small"))
        self.assertFalse(os.path.exists(os.path.join(self.dir, "small", "A")) and
                         os.listdir(os.path.join(self.dir, "small", "A")))

    def test_fetch_failure_is_remembered(self):
        self.reply = OSError("timed out")
        c = self.make(FakeCat(urls={("A", "a1", 0): self.URL}))
        self.assertIsNone(c.issue("A", "a1", 0, "small"))
        self.clock.t += 599
        self.assertIsNone(c.issue("A", "a1", 0, "small"))
        self.assertEqual(len(self.fetched), 1)
        self.clock.t += 2
        self.reply = JPEG
        self.assertIsNotNone(c.issue("A", "a1", 0, "small"))
        self.assertEqual(len(self.fetched), 2)

    def test_new_url_fetches_new_cover(self):
        cat = FakeCat(urls={("A", "a1", 0): self.URL})
        c = self.make(cat)
        old = c.issue("A", "a1", 0, "small")
        cat.urls[("A", "a1", 0)] = "https://comicvine.gamespot.com/a/uploads/scale_small/1/a1-real.jpg"
        self.reply = PNG
        new = c.issue("A", "a1", 0, "small")
        self.assertNotEqual(new, old)
        with open(new, "rb") as f:
            self.assertEqual(f.read(), PNG)
        self.assertEqual(len(self.fetched), 2)

    def test_same_image_on_another_host_is_not_refetched(self):
        cat = FakeCat(urls={("A", "a1", 0): self.URL})
        c = self.make(cat)
        first = c.issue("A", "a1", 0, "small")
        cat.urls[("A", "a1", 0)] = "https://comicvine1.cbsistatic.com/uploads/scale_medium/1/a1.jpg"
        self.assertEqual(c.issue("A", "a1", 0, "small"), first)
        self.assertEqual(len(self.fetched), 1)

    def test_host_down_stops_fetching_for_a_while(self):
        # ComicVine down: after a few failures in a row, stop tying up server threads on it for a minute
        self.reply = OSError("timed out")
        urls = {("A", "a%d" % n, 0): "https://comicvine.gamespot.com/a/uploads/scale_small/1/a%d.jpg" % n
                for n in range(10)}
        c = self.make(FakeCat(urls=urls))
        for n in range(10):
            self.assertIsNone(c.issue("A", "a%d" % n, 0, "small"))
        self.assertEqual(len(self.fetched), covers.DOWN_AFTER)
        self.clock.t += covers.DOWN_FOR + 1
        self.reply = JPEG
        self.assertIsNotNone(c.issue("A", "a9", 0, "large"))  # a cover not remembered as failed
        self.assertEqual(len(self.fetched), covers.DOWN_AFTER + 1)

    def test_one_bad_image_does_not_count_as_host_down(self):
        self.reply = b"<html>not found</html>"
        urls = {("A", "a%d" % n, 0): "https://comicvine.gamespot.com/a/uploads/scale_small/1/a%d.jpg" % n
                for n in range(6)}
        c = self.make(FakeCat(urls=urls))
        for n in range(6):
            c.issue("A", "a%d" % n, 0, "small")
        self.assertEqual(len(self.fetched), 6)

    def test_concurrent_requests_fetch_once(self):
        gate = threading.Event()

        def slow(url):
            self.fetched.append(url)
            gate.wait(5)
            return JPEG
        c = covers.Covers(FakeCat(urls={("A", "a1", 0): self.URL}), self.dir, fetch=slow, clock=self.clock,
                          read_file=lambda p: None)
        got = []
        threads = [threading.Thread(target=lambda: got.append(c.issue("A", "a1", 0, "small"))) for _ in range(8)]
        for t in threads:
            t.start()
        threading.Timer(0.3, gate.set).start()
        for t in threads:
            t.join(10)
        self.assertEqual(len(self.fetched), 1)
        self.assertEqual(len(got), 8)
        self.assertEqual(len(set(got)), 1)
        self.assertIsNotNone(got[0])

    def test_file_fallback_when_no_url(self):
        issues = {"A": [dict(issue_id="aa1", annual=True, best=dict(path="q:\\A\\Annual 1.cbz")),
                        dict(issue_id="a2", annual=False, best=None)]}
        read = []
        c = self.make(FakeCat(issues=issues), read_file=lambda p: read.append(p) or PNG)
        p = c.issue("A", "aa1", 1, "large")
        self.assertEqual(read, ["q:\\A\\Annual 1.cbz"])
        self.assertIn(os.sep + "file" + os.sep, p)
        self.assertEqual(c.issue("A", "aa1", 1, "small"), p)  # one file cover serves both sizes
        self.assertEqual(len(read), 1)
        self.assertIsNone(c.issue("A", "a2", 0, "small"))  # no URL and no file
        self.assertEqual(self.fetched, [])

    def test_unsafe_ids_refused(self):
        c = self.make(FakeCat(urls={("..", "a1", 0): self.URL}))
        self.assertIsNone(c.issue("..", "a1", 0, "small"))
        self.assertIsNone(c.issue("A", "a/../../x", 0, "small"))
        self.assertIsNone(c.issue("A", "a1", 0, "huge"))
        self.assertEqual(self.fetched, [])


class TestSeriesCovers(CoversCase):
    def test_series_from_its_url(self):
        c = self.make(FakeCat(series_urls={"A": "https://comicvine.gamespot.com/a/uploads/scale_large/A.jpg"}))
        self.assertIsNotNone(c.series("A"))
        self.assertEqual(self.fetched, ["https://comicvine.gamespot.com/a/uploads/scale_small/A.jpg"])

    def test_series_falls_back_to_first_issue(self):
        cat = FakeCat(urls={("B", "b1", 0): "https://comicvine.gamespot.com/a/uploads/scale_small/b1.jpg"},
                      issues={"B": [dict(issue_id="b1", annual=False, best=None)]})
        c = self.make(cat)
        self.assertIsNotNone(c.series("B"))
        self.assertEqual(self.fetched, ["https://comicvine.gamespot.com/a/uploads/scale_small/b1.jpg"])
        self.assertIsNone(c.series("C"))


class Drip:
    """A response that hands out a byte at a time while the clock moves on."""
    def __init__(self, clock, step):
        self.clock, self.step, self.n = clock, step, 0

    def read(self, size=-1):
        self.clock.t += self.step
        self.n += 1
        return b"x"


class TestReadAll(unittest.TestCase):
    def test_slow_drip_stops_at_the_deadline(self):
        clock = Clock()
        r = Drip(clock, 1.0)
        with self.assertRaises(TimeoutError):
            covers._read_all(r, clock() + covers.TIMEOUT, clock)
        self.assertLessEqual(r.n, covers.TIMEOUT + 1)

    def test_reads_to_the_end(self):
        class Two:
            parts = [b"ab", b"cd", b""]

            def read(self, size=-1):
                return self.parts.pop(0)
        self.assertEqual(covers._read_all(Two(), 10.0, lambda: 0.0), b"abcd")


class TestFileCovers(CoversCase):
    def test_file_cover_cached(self):
        read = []
        c = self.make(FakeCat(), read_file=lambda p: read.append(p) or PNG)
        got = c.file(r"q:\lib\a\variants\x.cbz", r"Q:\Lib\A\Variants\x.cbz", "small")
        self.assertTrue(got.startswith(os.path.join(self.dir, "file-key")))
        self.assertEqual(c.file(r"q:\lib\a\variants\x.cbz", r"Q:\Lib\A\Variants\x.cbz", "large"), got)
        self.assertEqual(read, [r"Q:\Lib\A\Variants\x.cbz"])  # read once, both sizes served from the cache
        with open(got, "rb") as f:
            self.assertEqual(f.read(), PNG)

    def test_unreadable_file_cover(self):
        c = self.make(FakeCat())
        self.assertIsNone(c.file("k", r"Q:\x.cbz", "small"))
        self.assertIsNone(c.file("k", r"Q:\x.cbz", "huge"))
        self.assertEqual(self.fetched, [])


def picture(w, h, fmt="JPEG"):
    import io
    from PIL import Image
    out = io.BytesIO()
    Image.new("RGB", (w, h), (200, 40, 40)).save(out, fmt)
    return out.getvalue()


def size_of(data):
    import io
    from PIL import Image
    with Image.open(io.BytesIO(data)) as im:
        return im.format, im.size


class TestPagesOfAFile(CoversCase):
    def test_each_page_is_kept_apart(self):
        c = self.make(FakeCat())
        got = [c.file("k", "x.cbz", "small", n, lambda n=n: JPEG + bytes([n])) for n in (1, 2)]
        self.assertEqual([open(p, "rb").read() for p in got], [JPEG + b"\x01", JPEG + b"\x02"])
        self.assertEqual(c.file("k", "x.cbz", "large", 1, lambda: self.fail("read twice")), got[0])


class TestMakeThumb(unittest.TestCase):
    def test_big_cover_becomes_small_webp(self):
        fmt, size = size_of(covers.make_thumb(picture(830, 1280)))
        self.assertEqual((fmt, size), ("WEBP", (covers.THUMB_WIDTH, round(1280 * covers.THUMB_WIDTH / 830))))

    def test_small_cover_is_not_enlarged(self):
        self.assertEqual(size_of(covers.make_thumb(picture(300, 450, "PNG"))), ("WEBP", (300, 450)))

    def test_not_a_picture(self):
        self.assertIsNone(covers.make_thumb(JPEG))
        self.assertIsNone(covers.make_thumb(b""))

    def test_without_pillow(self):
        saved, covers._Image = covers._Image, None
        try:
            self.assertIsNone(covers.make_thumb(picture(830, 1280)))
        finally:
            covers._Image = saved


class TestThumbs(CoversCase):
    def write(self, data, name="c.jpg"):
        p = os.path.join(self.tmp.name, name)
        with open(p, "wb") as f:
            f.write(data)
        return p

    def test_thumb_made_once_and_kept(self):
        src = self.write(picture(830, 1280))
        c = self.make(FakeCat())
        got = c.thumb(src)
        self.assertTrue(got.startswith(os.path.join(self.dir, "thumb")) and got.endswith(".webp"))
        made = []
        saved, covers.make_thumb = covers.make_thumb, lambda d: made.append(1)
        try:
            self.assertEqual(self.make(FakeCat()).thumb(src), got)  # a new Covers finds it on disk
        finally:
            covers.make_thumb = saved
        self.assertEqual(made, [])

    def test_changed_cover_gets_a_new_thumb(self):
        src = self.write(picture(830, 1280))
        c = self.make(FakeCat())
        first = c.thumb(src)
        self.write(picture(830, 1300))
        os.utime(src, ns=(os.stat(src).st_atime_ns, os.stat(src).st_mtime_ns + 10 ** 9))
        self.assertNotEqual(c.thumb(src), first)

    def test_full_cover_when_no_thumb_can_be_made(self):
        src = self.write(JPEG)  # looks like a JPEG, isn't one
        self.assertEqual(self.make(FakeCat()).thumb(src), src)

    def test_missing_cover(self):
        c = self.make(FakeCat())
        self.assertIsNone(c.thumb(None))
        self.assertIsNone(c.thumb(os.path.join(self.tmp.name, "gone.jpg")))


class TestCvImages(CoversCase):
    URL = "https://comicvine.gamespot.com/a/uploads/scale_avatar/6/67663/123-abc.jpg"

    def test_fetched_once_as_a_thumb(self):
        self.reply = picture(416, 640)
        c = self.make(FakeCat())
        got = c.cv_image(self.URL)
        self.assertTrue(got.startswith(os.path.join(self.dir, "cv")) and got.endswith(".webp"))
        self.assertEqual(self.fetched, ["https://comicvine.gamespot.com/a/uploads/scale_small/6/67663/123-abc.jpg"])
        self.assertEqual(self.make(FakeCat()).cv_image(self.URL.replace("scale_avatar", "square_tiny")), got)
        self.assertEqual(len(self.fetched), 1)

    def test_kept_as_is_when_no_thumb_can_be_made(self):
        got = self.make(FakeCat()).cv_image(self.URL)  # JPEG bytes Pillow can't read
        with open(got, "rb") as f:
            self.assertEqual(f.read(), JPEG)

    def test_metrons_pictures_kept_whole_and_only_metrons(self):
        self.reply = picture(800, 1200)
        c, url = self.make(FakeCat()), "https://static.metron.cloud/media/variants/2018/12/06/a.jpg"
        got = c.metron(url)
        self.assertTrue(got.startswith(os.path.join(self.dir, "metron")))
        self.assertEqual((c.metron(url), self.fetched), (got, [url]))
        for bad in ("https://example.com/media/a.jpg", "https://static.metron.cloud.evil.example/media/a.jpg", None, ""):
            self.assertIsNone(c.metron(bad))
        self.reply = OSError("down")
        for n in range(5):
            self.assertIsNone(c.metron(url + "%d.jpg" % n))
        self.reply = picture(416, 640)
        self.assertIsNotNone(c.cv_image(self.URL))  # ComicVine's aren't paused by it

    def test_release_pictures_as_thumbnails_and_only_theirs(self):
        self.reply = picture(800, 1200)
        c, url = self.make(FakeCat()), "https://images.penguinrandomhouse.com/cover/75960621614700211"
        got = c.release(url)
        self.assertTrue(got.startswith(os.path.join(self.dir, "release")) and got.endswith(".webp"))
        self.assertEqual((c.release(url), self.fetched), (got, [url]))
        for bad in ("https://example.com/a.jpg", None, ""):
            self.assertIsNone(c.release(bad))

    def test_penguins_picture_for_no_cover_yet(self):
        import hashlib
        from unittest import mock
        self.reply = picture(297, 449)
        c = self.make(FakeCat())
        with mock.patch("earlycovers.NO_COVER", {hashlib.sha1(self.reply).hexdigest()}):
            self.assertIsNone(c.release("https://images.penguinrandomhouse.com/cover/12"))

    def test_only_comicvine_pictures(self):
        c = self.make(FakeCat())
        for url in ("https://example.com/uploads/scale_small/1/a.jpg", "file:///c:/x.jpg", "", None):
            self.assertIsNone(c.cv_image(url))
        self.assertEqual(self.fetched, [])

    def test_failure_remembered(self):
        self.reply = OSError("down")
        c = self.make(FakeCat())
        self.assertIsNone(c.cv_image(self.URL))
        self.assertIsNone(c.cv_image(self.URL))
        self.assertEqual(len(self.fetched), 1)
