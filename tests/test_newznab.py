import json
import unittest
import urllib.parse

from activity import Activity
from sources import SourceError
from tests.test_search_job import Clock

import newznab
from newznab import Indexer, NewznabSearch, redact

KEY_A, KEY_B = "akey1234567890abcdef", "bkey0987654321fedcba"
NS = 'xmlns:newznab="http://www.newznab.com/DTD/2010/feeds/attributes/"'


def rss(*items):
    body = "".join(items)
    return ('<?xml version="1.0"?><rss version="2.0" %s><channel>%s</channel></rss>' % (NS, body)).encode()


def it(title, guid, url, length=None, attr_size=None):
    enc = '<enclosure url="%s" %s type="application/x-nzb"/>' % (url.replace("&", "&amp;"),
                                                                  'length="%d"' % length if length is not None else "")
    attr = '<newznab:attr name="size" value="%d"/>' % attr_size if attr_size is not None else ""
    return "<item><title>%s</title><guid>%s</guid>%s%s</item>" % (title, guid, enc, attr)


class FakeHttp:
    def __init__(self, by_host):
        self.by_host, self.calls = by_host, []

    def __call__(self, url, headers):
        self.calls.append(url)
        a = self.by_host[urllib.parse.urlsplit(url).hostname]
        if callable(a):
            a = a(url)
        if isinstance(a, Exception):
            raise a
        return a


def make(by_host, indexers=None):
    clock, feed = Clock(), Activity()
    http = FakeHttp(by_host)
    idx = indexers or [Indexer("AltHub", "https://api.althub.example", KEY_A),
                       Indexer("NZBsu", "https://api.nzbsu.example/", KEY_B)]
    return NewznabSearch(idx, http=http, sleep=clock.sleep, clock=clock.now, feed=feed), http, clock, feed


GOOD = rss(it("Batman 402 (1986) (digital)", "g1", "https://api.althub.example/getnzb/g1.nzb&i=1&r=" + KEY_A,
              length=31000000),
           it("Batman 402 (1986) (c2c)", "g2", "https://api.althub.example/getnzb/g2.nzb&r=" + KEY_A, attr_size=22000000),
           it("Batman 402 (1986).pdf", "g3", "https://api.althub.example/getnzb/g3.nzb&r=" + KEY_A, attr_size=22000000))


class TestNewznab(unittest.TestCase):
    def test_query(self):
        s, http, _, _ = make({"api.althub.example": (200, {}, rss()), "api.nzbsu.example": (200, {}, rss())})
        s.search("Batman 402", 200, lambda: False)
        self.assertEqual(len(http.calls), 2)
        u = urllib.parse.urlsplit(http.calls[1])
        self.assertEqual((u.scheme, u.hostname, u.path), ("https", "api.nzbsu.example", "/api"))
        q = dict(urllib.parse.parse_qsl(u.query))
        self.assertEqual(q, {"t": "search", "q": "Batman 402", "cat": "7030", "limit": "100", "extended": "1",
                             "apikey": KEY_B})

    def test_hits_from_rss(self):
        s, _, _, _ = make({"api.althub.example": (200, {}, GOOD), "api.nzbsu.example": (200, {}, rss())})
        hits = s.search("Batman 402", 200, lambda: False)
        self.assertEqual([(h.source, h.id, h.name, h.size, h.key) for h in hits],
                         [("usenet", "AltHub|g1", "Batman 402 (1986) (digital)", 31000000, "g1"),
                          ("usenet", "AltHub|g2", "Batman 402 (1986) (c2c)", 22000000, "g2")])
        self.assertEqual(hits[0].link, "https://api.althub.example/getnzb/g1.nzb&i=1&r=" + KEY_A)
        self.assertEqual(hits[0].rid, "usenet:AltHub|g1")

    def test_indexer_returns_html(self):
        s, _, _, feed = make({"api.althub.example": (200, {}, b"<html><body>Cloudflare</body></html>"),
                              "api.nzbsu.example": (200, {}, GOOD.replace(b"althub", b"nzbsu"))})
        hits = s.search("Batman 402", 200, lambda: False)
        self.assertEqual([h.id for h in hits], ["NZBsu|g1", "NZBsu|g2"])
        self.assertEqual(s.statuses()["AltHub"], "unreachable")
        self.assertEqual(s.statuses()["NZBsu"], "ok")
        self.assertTrue(any("AltHub" in e["msg"] for e in feed.since(0)))

    def test_limit_pauses_indexer_for_an_hour(self):
        lim = (200, {}, b'<?xml version="1.0"?><error code="500" description="Request limit reached"/>')
        s, http, clock, _ = make({"api.althub.example": lim, "api.nzbsu.example": (200, {}, rss())})
        s.search("A", 200, lambda: False)
        self.assertEqual(s.statuses()["AltHub"], "limited")
        clock.t += newznab.LIMIT_PAUSE - 10
        before = len(http.calls)
        s.search("B", 200, lambda: False)
        self.assertEqual([c for c in http.calls[before:] if "althub" in c], [])
        clock.t += 20
        s.search("C", 200, lambda: False)
        self.assertTrue(any("althub" in c for c in http.calls[-2:]))
        s2, _, _, _ = make({"api.althub.example": (429, {}, b""), "api.nzbsu.example": (200, {}, rss())})
        s2.search("A", 200, lambda: False)
        self.assertEqual(s2.statuses()["AltHub"], "limited")

    def test_bad_key_is_auth_failed(self):
        bad = (200, {}, b'<?xml version="1.0"?><error code="100" description="Incorrect user credentials"/>')
        s, http, clock, _ = make({"api.althub.example": bad, "api.nzbsu.example": (401, {}, b"")})
        with self.assertRaises(SourceError) as e:
            s.search("A", 200, lambda: False)
        self.assertEqual(e.exception.kind, "auth")
        self.assertEqual(s.statuses(), {"AltHub": "auth failed", "NZBsu": "auth failed"})
        self.assertEqual(s.status(), "auth failed")
        n = len(http.calls)
        clock.t += 10 * newznab.LIMIT_PAUSE
        with self.assertRaises(SourceError):
            s.search("B", 200, lambda: False)
        self.assertEqual(len(http.calls), n)  # paused until its settings change

    def test_key_never_in_hits_or_errors(self):
        leaky = rss(it("Batman " + KEY_A, "guid-" + KEY_A, "https://api.althub.example/getnzb?r=" + KEY_A, length=5))
        s, _, _, feed = make({"api.althub.example": (200, {}, leaky),
                              "api.nzbsu.example": OSError("refused https://api.nzbsu.example/api?apikey=" + KEY_B)})
        hits = s.search("A", 200, lambda: False)
        for h in hits:
            for field in ("id", "name", "key", "source"):
                self.assertNotIn(KEY_A, getattr(h, field))
        lines = json.dumps(feed.since(0))
        self.assertNotIn(KEY_A, lines)
        self.assertNotIn(KEY_B, lines)
        s, _, _, _ = make({"api.althub.example": OSError("x?apikey=" + KEY_A),
                           "api.nzbsu.example": (500, {}, ("oops " + KEY_B).encode())})
        with self.assertRaises(SourceError) as e:
            s.search("A", 200, lambda: False)
        self.assertNotIn(KEY_A, str(e.exception))
        self.assertNotIn(KEY_B, str(e.exception))
        self.assertEqual(redact("k=%s&q=%s" % (KEY_A, urllib.parse.quote(KEY_B + "/")), [KEY_A, KEY_B + "/"]), "k=•••&q=•••")

    def test_unreachable_indexer_paused(self):
        s, http, clock, _ = make({"api.althub.example": OSError("timed out"), "api.nzbsu.example": (200, {}, rss())})
        s.search("A", 200, lambda: False)
        n = len([c for c in http.calls if "althub" in c])
        s.search("B", 200, lambda: False)
        self.assertEqual(len([c for c in http.calls if "althub" in c]), n)
        clock.t += newznab.UNREACHABLE_PAUSE + 1
        s.search("C", 200, lambda: False)
        self.assertEqual(len([c for c in http.calls if "althub" in c]), n + 1)

    def test_disabled_indexer_not_asked(self):
        s, http, _, _ = make({"api.althub.example": (200, {}, rss()), "api.nzbsu.example": (200, {}, rss())},
                             [Indexer("AltHub", "https://api.althub.example", KEY_A),
                              Indexer("NZBsu", "https://api.nzbsu.example", KEY_B, enabled=False)])
        s.search("A", 200, lambda: False)
        self.assertEqual([urllib.parse.urlsplit(c).hostname for c in http.calls], ["api.althub.example"])
        self.assertNotIn("NZBsu", s.statuses())

    def test_each_indexer_paced(self):
        s, http, clock, _ = make({"api.althub.example": (200, {}, rss()), "api.nzbsu.example": (200, {}, rss())})
        times = []
        inner = s.http
        s.http = lambda url, headers: times.append((urllib.parse.urlsplit(url).hostname, clock.t)) or inner(url, headers)
        s.search("A", 200, lambda: False)
        s.search("B", 200, lambda: False)
        alt = [t for h, t in times if h == "api.althub.example"]
        self.assertGreaterEqual(alt[1] - alt[0], newznab.GAP)


if __name__ == "__main__":
    unittest.main()


class TestRealHttp(unittest.TestCase):
    def test_sends_its_own_user_agent(self):
        # Cloudflare, in front of most indexers, answers 403 to Python's default "Python-urllib/3.x"
        from unittest import mock
        seen = []

        class Reply:
            status, headers = 200, {}

            def read(self):
                return b"<rss/>"

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        def urlopen(req, timeout=None):
            seen.append(req.get_header("User-agent"))
            return Reply()
        with mock.patch("urllib.request.urlopen", urlopen):
            newznab._urllib_http("https://api.example/api?t=caps", {})
        self.assertTrue(seen[0] and not seen[0].startswith("Python-urllib"), seen)


class TestNewest(unittest.TestCase):
    ONE = [Indexer("AltHub", "https://api.althub.example", KEY_A)]
    MISSING = (200, {}, b'<?xml version="1.0"?><error code="200" description="Missing parameter (q)"/>')

    def test_asks_the_comics_category_with_no_query(self):
        s, http, _, _ = make({"api.althub.example": (200, {}, GOOD)}, self.ONE)
        hits = s.newest(100)
        self.assertEqual([h.id for h in hits], ["AltHub|g1", "AltHub|g2"])
        q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(http.calls[0]).query))
        self.assertEqual(q, {"t": "search", "cat": "7030", "limit": "100", "extended": "1", "apikey": KEY_A})

    def test_falls_back_to_an_empty_query_then_the_rss_feed_and_remembers(self):
        def answer(url):
            u = urllib.parse.urlsplit(url)
            return (200, {}, GOOD) if u.path == "/rss" else self.MISSING
        s, http, _, _ = make({"api.althub.example": answer}, self.ONE)
        self.assertEqual(len(s.newest(100)), 2)
        self.assertEqual([urllib.parse.urlsplit(c).path for c in http.calls], ["/api", "/api", "/rss"])
        self.assertIn("q=&", http.calls[1] + "&")
        rq = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(http.calls[2]).query))
        self.assertEqual(rq, {"t": "7030", "dl": "1", "num": "100", "r": KEY_A})
        s.newest(100)
        self.assertEqual(urllib.parse.urlsplit(http.calls[3]).path, "/rss")  # straight to what worked

    def test_a_refused_key_is_not_retried_another_way(self):
        bad = (200, {}, b'<?xml version="1.0"?><error code="100" description="Incorrect user credentials"/>')
        s, http, _, _ = make({"api.althub.example": bad}, self.ONE)
        with self.assertRaises(SourceError):
            s.newest(100)
        self.assertEqual(len(http.calls), 1)
