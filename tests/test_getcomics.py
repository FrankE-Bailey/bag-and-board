import os
import tempfile
import threading
import time
import unittest

import getcomics
from activity import Activity
from getcomics import GetComicsSource, parse_post, parse_search, prefilter, query
from sources import Hit, SourceError

FIX = os.path.join(os.path.dirname(__file__), "fixtures", "getcomics")
MB = 1 << 20


def page(name):
    with open(os.path.join(FIX, name), "rb") as f:
        return f.read()


class TestParsing(unittest.TestCase):
    def test_search_page(self):
        posts, empty = parse_search(page("search_batman28.html"))
        self.assertFalse(empty)
        self.assertEqual(len(posts), 8)
        self.assertIn(("https://getcomics.org/dc/batman-28-2017/", "Batman #28 (2017)"),
                      [(p.url, p.title) for p in posts])
        self.assertTrue(all(p.id.isdigit() for p in posts))
        self.assertIn("Batman - Justice Buster #28 (2025)", [p.title for p in posts])  # entities and dashes

    def test_empty_search(self):
        self.assertEqual(parse_search(page("search_empty.html")), ([], True))

    def test_layout_changed(self):
        with self.assertRaises(SourceError) as e:
            parse_search(b'<html><body class="search search-results">nothing we know</body></html>')
        self.assertIn("layout", str(e.exception))

    def test_single_post(self):
        secs = parse_post(page("post_single.html"))
        self.assertEqual(len(secs), 1)
        s = secs[0]
        self.assertEqual((s.title, s.size), ("Batman #28 (2017)", 22 * MB))
        self.assertEqual([k for k, _ in s.links], ["main", "mirror"])  # Mega, Mediafire, Userscloud... ignored
        self.assertTrue(all(u.startswith("https://getcomics.org/dls/") for _, u in s.links))

    def test_pack_post(self):
        secs = parse_post(page("post_pack.html"))
        self.assertEqual([x.title for x in secs], ["Batman - Dark Detective #1 - 6 (Digital)",
                                                   "Batman - Dark Detective #1 - 6 (2005) (Scan)"])
        self.assertEqual(secs[0].size, 179 * MB)
        self.assertEqual([k for k, _ in secs[0].links], ["main", "pixeldrain"])

    def test_query_unpads_numbers(self):
        self.assertEqual(query("Batman 028"), "Batman 28")
        self.assertEqual(query("Batman #028"), "Batman #28")
        self.assertEqual(query("Batman 2014 digital empire"), "Batman 2014 digital empire")
        self.assertEqual(query("Batman 000"), "Batman 0")

    def test_prefilter(self):
        self.assertTrue(prefilter("Batman 028", "Batman #28 (2017)"))
        self.assertFalse(prefilter("Batman 028", "Batman and Robin #28 (2025)"))
        self.assertFalse(prefilter("Batman 028", "Batman #29 (2017)"))
        self.assertTrue(prefilter("Batman Dark Detective 003", "Batman - Dark Detective #1 - 6 (2005)"))
        self.assertFalse(prefilter("Batman Dark Detective 007", "Batman - Dark Detective #1 - 6 (2005)"))
        self.assertTrue(prefilter("Saga Vol 05", "Saga Vol. 5 (2015)"))
        self.assertTrue(prefilter("Batman 2014 digital empire", "Batman #28 (2014)"))
        self.assertFalse(prefilter("Batman 2014 digital empire", "Superman #28 (2014)"))


class FakeHTTP:
    """Answers by URL: {url or prefix: (status, headers, body)}; records (method, url, follow)."""

    def __init__(self, answers):
        self.answers, self.calls = answers, []

    def __call__(self, method, url, headers, follow=True):
        self.calls.append((method, url, follow))
        for key in sorted(self.answers, key=len, reverse=True):
            if url == key or url.startswith(key):
                a = self.answers[key]
                if isinstance(a, Exception):
                    raise a
                return a
        return 404, {}, b""


SEARCH28 = "https://getcomics.org/?s=Batman+28"
POST28 = "https://getcomics.org/dc/batman-28-2017/"
LOC28 = "https://six.comicfiles.ru/DC/A%20-%20E/Batman/Batman%20v3%20028%20%282017%29%20GetComics.INFO.cbr"


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


def source(http, clock=None, **kw):
    clock = clock or Clock()
    return GetComicsSource(http=http, sleep=clock.sleep, clock=clock, feed=Activity(), **kw), clock


class TestSearch(unittest.TestCase):
    def answers(self):
        return {SEARCH28: (200, {}, page("search_batman28.html")),
                POST28: (200, {}, page("post_single.html")),
                "https://getcomics.org/dls/": (302, {"Location": LOC28}, b"")}

    def test_search_resolves_real_file_names(self):
        http = FakeHTTP(self.answers())
        src, _ = source(http)
        b = src.search("Batman 028", 200, lambda: False)
        self.assertEqual(len(b.hits), 1)
        h = b.hits[0]
        self.assertEqual((h.source, h.name, h.size), ("getcomics", "Batman v3 028 (2017) GetComics.INFO.cbr", 22 * MB))
        self.assertIsNone(h.pack)
        self.assertEqual([k for k, _ in h.mirrors], ["main", "mirror"])
        self.assertEqual(h.link, h.mirrors[0][1])
        # only the one post that passed the title check was read; the name came from one HEAD, never followed
        self.assertEqual([c[1] for c in http.calls if c[1].startswith("https://getcomics.org/dc/")], [POST28])
        heads = [c for c in http.calls if c[0] == "HEAD"]
        self.assertEqual(len(heads), 1)
        self.assertFalse(heads[0][2])

    def test_post_pages_are_cached(self):
        http = FakeHTTP(self.answers())
        src, _ = source(http)
        src.search("Batman 028", 200, lambda: False)
        src.search("Batman 028", 200, lambda: False)
        self.assertEqual(sum(1 for c in http.calls if c[1] == POST28), 1)

    def test_pack_hit(self):
        http = FakeHTTP({"https://getcomics.org/?s=Batman+Dark+Detective+3": (200, {}, page("search_batman.html")),
                         "https://getcomics.org/dc/batman-dark-detective-1-6-2005/": (200, {}, page("post_pack.html")),
                         "https://getcomics.org/dls/": (302, {"Location": "https://fs3.comicfiles.ru/x/Batman%20-%20Dark"
                                                         "%20Detective%20001-006%20%282005%29%20%28digital%29.zip"}, b"")})
        src, _ = source(http)
        b = src.search("Batman Dark Detective 003", 200, lambda: False)
        names = [h.name for h in b.hits]
        self.assertIn("Batman - Dark Detective 001-006 (2005) (digital).zip", names)
        self.assertTrue(all(h.pack == (1, 6) for h in b.hits))

    def test_packs_found_by_a_series_search_once(self):
        # GetComics needs every word: "Batman Dark Detective 3" never finds the "#1 - 6" post, the bare name does
        http = FakeHTTP({"https://getcomics.org/?s=Batman+Dark+Detective+": (200, {}, page("search_empty.html")),
                         "https://getcomics.org/?s=Batman+Dark+Detective": (200, {}, page("search_batman.html")),
                         "https://getcomics.org/dc/batman-dark-detective-1-6-2005/": (200, {}, page("post_pack.html")),
                         "https://getcomics.org/dls/": (302, {"Location": "https://fs3.comicfiles.ru/x/Batman%20-%20Dark"
                                                         "%20Detective%20001-006%20%282005%29%20%28digital%29.zip"}, b"")})
        src, _ = source(http)
        self.assertTrue(src.search("Batman Dark Detective 003", 200, lambda: False).hits)
        self.assertTrue(src.search("Batman Dark Detective 004", 200, lambda: False).hits)
        bare = [c for c in http.calls if c[1] == "https://getcomics.org/?s=Batman+Dark+Detective"]
        self.assertEqual(len(bare), 1)  # the series search is reused for the next issue

    def test_pixeldrain_names_a_section_without_a_main_link(self):
        html = (b'<html><body><p style="text-align: center;"><strong>Foo #1 (2020)</strong><br /><strong>Language :'
                b'</strong> English | <strong>Size :</strong> 30 MB</p><p style="text-align: center;"><a href="'
                b'https://getcomics.org/dls/pd" class="aio-orange" title="PIXELDRAIN" rel="nofollow">PIXELDRAIN</a>'
                b'</p></body></html>')
        http = FakeHTTP({"https://getcomics.org/?s=Foo+1": (200, {}, b'<body class="search search-results">'
                         b'<article id="post-5" class="post"><h1 class="post-title"><a href="https://getcomics.org/o/'
                         b'foo-1/">Foo #1 (2020)</a></h1></article></body>'),
                         "https://getcomics.org/o/foo-1/": (200, {}, html),
                         "https://getcomics.org/dls/pd": (302, {"Location": "https://pixeldrain.com/u/AbC123"}, b""),
                         "https://pixeldrain.com/api/file/AbC123/info": (200, {}, b'{"success":true,"name":'
                                                                       b'"Foo 001 (2020) (digital).cbz","size":31457281}')})
        src, _ = source(http)
        h = src.search("Foo 001", 200, lambda: False).hits[0]
        self.assertEqual((h.name, h.size, [k for k, _ in h.mirrors]), ("Foo 001 (2020) (digital).cbz", 31457281,
                                                                       ["pixeldrain"]))

    def test_empty_answer(self):
        src, _ = source(FakeHTTP({"https://getcomics.org/?s=": (200, {}, page("search_empty.html"))}))
        self.assertEqual(src.search("Nothing 001", 200, lambda: False).hits, [])
        self.assertEqual(src.status(), "ok")

    def test_layout_changed_status(self):
        src, _ = source(FakeHTTP({"https://getcomics.org/?s=": (200, {}, b'<body class="search-results">?</body>')}))
        with self.assertRaises(SourceError):
            src.search("Batman 028", 200, lambda: False)
        self.assertEqual(src.status(), "layout changed")

    def test_cloudflare_is_blocked(self):
        src, _ = source(FakeHTTP({"https://getcomics.org/?s=": (403, {"Server": "cloudflare"}, b"Just a moment...")}))
        with self.assertRaises(SourceError) as e:
            src.search("Batman 028", 200, lambda: False)
        self.assertEqual(e.exception.kind, "limited")
        self.assertIn("Cloudflare", str(e.exception))
        self.assertEqual(src.status(), "blocked")

    def test_unreachable_pauses_searches(self):
        http = FakeHTTP({"https://getcomics.org/?s=": OSError("down")})
        src, clock = source(http)
        with self.assertRaises(SourceError):
            src.search("Batman 028", 200, lambda: False)
        n = len(http.calls)
        with self.assertRaises(SourceError) as e:
            src.search("Batman 028", 200, lambda: False)
        self.assertEqual((e.exception.kind, len(http.calls)), ("unreachable", n))  # skipped, not asked again
        self.assertEqual(src.status(), "unreachable")

    def test_search_pages_are_paced(self):
        http = FakeHTTP({"https://getcomics.org/?s=": (200, {}, page("search_empty.html"))})
        src, clock = source(http)
        src.search("A 001", 200, lambda: False)
        t = clock.t
        src.search("B 001", 200, lambda: False)
        self.assertGreaterEqual(clock.t - t, getcomics.SEARCH_GAP)

    def test_cancelled_returns_none(self):
        src, _ = source(FakeHTTP({}))
        self.assertIsNone(src.search("A 001", 200, lambda: True))


class FakeResponse:
    def __init__(self, status, body, headers=None, url=""):
        self.status, self.body, self.headers, self.url = status, body, headers or {}, url
        self.pos = 0

    def read(self, n=-1):
        if self.pos >= len(self.body):
            return b""
        n = len(self.body) - self.pos if n < 0 else n
        out = self.body[self.pos:self.pos + n]
        self.pos += len(out)
        return out

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class FakeOpen:
    """Stands in for urlopen on downloads: {url: [answer per call]}, an answer an exception or (status, body)."""

    def __init__(self, answers):
        self.answers, self.calls = answers, []

    def __call__(self, url, headers):
        self.calls.append((url, dict(headers)))
        seq = self.answers.get(url)
        if not seq:
            raise OSError("no answer for test")
        a = seq.pop(0) if len(seq) > 1 else seq[0]
        if isinstance(a, Exception):
            raise a
        status, body = a
        return FakeResponse(status, body, {"Content-Length": str(len(body))})


class TestDownload(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = os.path.join(self.tmp.name, "i1")
        os.makedirs(self.folder)

    def tearDown(self):
        self.tmp.cleanup()

    def run_one(self, src, hit):
        src.download(hit, self.folder + os.sep)
        for _ in range(200):
            p = src.progress().get(os.path.normcase(os.path.normpath(self.folder)))
            if p and p.state in ("finished", "failed"):
                return p
            time.sleep(0.02)
        self.fail("download never ended")

    def hit(self, links):
        return Hit("getcomics", "1-0", "Foo 001 (2020).cbz", 5, link=links[0][1], mirrors=tuple(links))

    def test_main_link(self):
        op = FakeOpen({"https://getcomics.org/dls/a": [(200, b"PK\x03\x04data")]})
        src, _ = source(FakeHTTP({}), opener=op)
        p = self.run_one(src, self.hit([("main", "https://getcomics.org/dls/a")]))
        self.assertEqual(p.state, "finished")
        with open(os.path.join(self.folder, "Foo 001 (2020).cbz"), "rb") as f:
            self.assertEqual(f.read(), b"PK\x03\x04data")
        self.assertFalse(src.busy())

    def test_forget_stops_one_under_way(self):
        reading, go = threading.Event(), threading.Event()

        class Slow(FakeResponse):
            def read(self, n=-1):
                reading.set()
                go.wait(5)
                return b"x" * 10  # it would never end by itself
        src, _ = source(FakeHTTP({}), opener=lambda url, headers: Slow(200, b"", {}))
        src.download(self.hit([("main", "https://getcomics.org/dls/a")]), self.folder)
        self.assertTrue(reading.wait(5))
        stop = threading.Thread(target=src.forget, args=(self.folder,))
        stop.start()
        time.sleep(0.1)
        go.set()
        stop.join(5)
        self.assertFalse(stop.is_alive())
        self.assertEqual((src.progress(), src.busy()), ({}, False))
        self.assertEqual(os.listdir(self.folder) if os.path.isdir(self.folder) else [], [])

    def test_falls_back_to_mirror_then_pixeldrain(self):
        op = FakeOpen({"https://getcomics.org/dls/a": [OSError("reset")],
                       "https://getcomics.org/dls/b": [(503, b"")],
                       "https://pixeldrain.com/api/file/Xy9?download": [(200, b"PK\x03\x04pd")]})
        http = FakeHTTP({"https://getcomics.org/dls/c": (302, {"Location": "https://pixeldrain.com/u/Xy9"}, b"")})
        src, _ = source(http, opener=op)
        p = self.run_one(src, self.hit([("main", "https://getcomics.org/dls/a"), ("mirror", "https://getcomics.org/dls/b"),
                                        ("pixeldrain", "https://getcomics.org/dls/c")]))
        self.assertEqual(p.state, "finished")
        self.assertEqual(os.listdir(self.folder), ["Foo 001 (2020).cbz"])

    def test_resumes_with_range(self):
        url = "https://getcomics.org/dls/a"
        calls = []

        def op(u, headers):
            calls.append(dict(headers))
            if len(calls) == 1:
                return FakeResponse(200, b"PK\x03", {"Content-Length": "8"})  # ends short
            return FakeResponse(206, b"\x04rest", {"Content-Length": "5"})
        src, _ = source(FakeHTTP({}), opener=op)
        p = self.run_one(src, self.hit([("main", url)]))
        self.assertEqual(p.state, "finished")
        self.assertEqual(calls[1].get("Range"), "bytes=3-")
        with open(os.path.join(self.folder, "Foo 001 (2020).cbz"), "rb") as f:
            self.assertEqual(f.read(), b"PK\x03\x04rest")

    def test_fails_after_every_link(self):
        op = FakeOpen({"https://getcomics.org/dls/a": [OSError("reset")]})
        src, _ = source(FakeHTTP({}), opener=op)
        p = self.run_one(src, self.hit([("main", "https://getcomics.org/dls/a")]))
        self.assertEqual(p.state, "failed")
        self.assertIn("Gave up", p.error)
        self.assertNotIn("dls/a", p.error)  # links are never shown
        self.assertEqual(os.listdir(self.folder), [])

    def test_existing_file_fails(self):
        open(os.path.join(self.folder, "Foo 001 (2020).cbz"), "wb").close()
        src, _ = source(FakeHTTP({}), opener=FakeOpen({}))
        p = self.run_one(src, self.hit([("main", "https://getcomics.org/dls/a")]))
        self.assertIn("already in the staging folder", p.error)


if __name__ == "__main__":
    unittest.main()
