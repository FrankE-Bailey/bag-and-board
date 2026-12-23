import base64
import json
import unittest
import urllib.parse

from activity import Activity
from sources import SourceError
from tests.test_search_job import Clock

import easynews
from easynews import EasynewsSource


def item(h, name, ext=".cbz", size=1000, **kw):
    d = {"0": h, "2": ext, "10": name, "rawSize": size, "passwd": False, "virus": False}
    d.update(kw)
    return d


def reply(items, farm="dl-farm", port="443"):
    return json.dumps({"dlFarm": farm, "dlPort": port, "data": items}).encode()


class FakeHttp:
    def __init__(self, answers):
        self.answers, self.calls = list(answers), []

    def __call__(self, url, headers):
        self.calls.append((url, dict(headers)))
        a = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(a, Exception):
            raise a
        return a


def make(answers, user="frank", password="s3cret-pw", **kw):
    clock = Clock()
    http = FakeHttp(answers)
    feed = Activity()
    src = EasynewsSource(user, password, http=http, sleep=clock.sleep, clock=clock.now, feed=feed, **kw)
    return src, http, clock, feed


class TestEasynewsSearch(unittest.TestCase):
    def test_query_parameters(self):
        src, http, _, _ = make([(200, {}, reply([]))])
        src.search("Batman 402", 200, lambda: False)
        url, headers = http.calls[0]
        self.assertTrue(url.startswith(easynews.SEARCH_URL + "?"))
        q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))
        self.assertEqual({k: q.get(k) for k in ("gps", "fex", "pby", "pno", "s1", "s1d", "spamf", "st", "sb")},
                         {"gps": "Batman 402", "fex": "cbr,cbz,cb7,pdf", "pby": "250", "pno": "1", "s1": "dsize",
                          "s1d": "-", "spamf": "1", "st": "adv", "sb": "1"})
        self.assertEqual(headers["Authorization"], "Basic " + base64.b64encode(b"frank:s3cret-pw").decode())
        self.assertNotIn("s3cret", url)

    def test_hits_from_reply(self):
        src, _, _, _ = make([(200, {}, reply([
            item("abc123", "Batman 402 (1986) (digital)", size=31000000),
            item("pw1", "Batman 402 (locked)", passwd=True),
            item("vir", "Batman 402 (bad)", virus=True),
            item("", "Batman 402 (no hash)"),
        ], farm="farm7", port="8080"))])
        b = src.search("Batman 402", 200, lambda: False)
        self.assertIsNone(b.handle)
        self.assertEqual(len(b.hits), 1)
        h = b.hits[0]
        self.assertEqual((h.source, h.id, h.name, h.size, h.key, h.rid),
                         ("easynews", "abc123", "Batman 402 (1986) (digital).cbz", 31000000, "abc123", "easynews:abc123"))
        self.assertEqual(h.link, "https://members.easynews.com/farm7/8080/abc123.cbz/"
                                 + urllib.parse.quote("Batman 402 (1986) (digital).cbz"))

    def test_hostile_names_are_made_safe(self):
        src, _, _, _ = make([(200, {}, reply([item("h1", "..\\..\\evil: a*b?\"<x>|/y")]))])
        h = src.search("x", 200, lambda: False).hits[0]
        self.assertEqual(h.name, "_.._evil_ a_b___x___y.cbz")
        for bad in '\\/:*?"<>|':
            self.assertNotIn(bad, h.name)
        self.assertFalse(h.name.startswith("."))

    def test_pages_stop_on_short_page(self):
        full = reply([item("h%d" % n, "A %d" % n) for n in range(easynews.PER_PAGE)])
        src, http, _, _ = make([(200, {}, full), (200, {}, reply([item("z", "Z")]))])
        b = src.search("A", 1000, lambda: False)
        self.assertEqual(len(http.calls), 2)
        self.assertEqual(len(b.hits), easynews.PER_PAGE + 1)
        self.assertIn("pno=2", http.calls[1][0])
        src, http, _, _ = make([(200, {}, full)])
        src.search("A", 1000, lambda: False)
        self.assertEqual(len(http.calls), easynews.PAGES)

    def test_paced(self):
        src, http, clock, _ = make([(200, {}, reply([]))])
        times = []
        src.http = lambda url, headers: times.append(clock.t) or (200, {}, reply([]))
        src.search("A", 200, lambda: False)
        src.search("B", 200, lambda: False)
        self.assertGreaterEqual(times[1] - times[0], easynews.GAP)

    def test_401_is_auth_failed(self):
        src, _, _, feed = make([(401, {}, b"Unauthorized s3cret-pw")])
        with self.assertRaises(SourceError) as e:
            src.search("A", 200, lambda: False)
        self.assertEqual(e.exception.kind, "auth")
        self.assertNotIn("s3cret", str(e.exception))
        self.assertEqual(src.status(), "auth failed")
        self.assertFalse(any("s3cret" in json.dumps(x) for x in feed.since(0)))

    def test_not_json_is_unreachable(self):
        src, _, _, _ = make([(200, {}, b"<html>maintenance</html>")])
        with self.assertRaises(SourceError) as e:
            src.search("A", 200, lambda: False)
        self.assertEqual(e.exception.kind, "unreachable")
        self.assertEqual(src.status(), "unreachable")
        src, _, _, _ = make([OSError("connection refused")])
        with self.assertRaises(SourceError) as e:
            src.search("A", 200, lambda: False)
        self.assertEqual(e.exception.kind, "unreachable")

    def test_not_configured(self):
        src, http, _, _ = make([(200, {}, reply([]))], password="")
        self.assertEqual(src.status(), "not configured")
        with self.assertRaises(SourceError) as e:
            src.search("A", 200, lambda: False)
        self.assertEqual(e.exception.kind, "auth")
        self.assertEqual(http.calls, [])

    def test_ok_after_a_good_answer(self):
        src, _, _, _ = make([(200, {}, reply([]))])
        src.search("A", 200, lambda: False)
        self.assertEqual(src.status(), "ok")


if __name__ == "__main__":
    unittest.main()
