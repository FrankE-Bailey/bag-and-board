import io
import unittest
import urllib.error

import comicvine


def page(results, total, offset=0):
    return {"status_code": 1, "error": "OK", "number_of_total_results": total, "offset": offset, "results": results}


def cv_issue(i, num, date="2020-01-01", img=True):
    return {"id": i, "issue_number": num, "cover_date": date, "store_date": None, "name": None,
            "image": {"original_url": "https://cv/%d.jpg" % i} if img else None}


class TestComicVine(unittest.TestCase):
    def make(self, pages, **kw):
        self.urls, self.now, self.slept = [], 0.0, []
        it = iter(pages)

        def fetch(url):
            self.urls.append(url)
            return next(it)

        def sleep(s):
            self.slept.append(s)
            self.now += s

        return comicvine.ComicVine("KEY123", fetch=fetch, clock=lambda: self.now, sleep=sleep, **kw)

    def test_pages_through_results(self):
        cv = self.make([page([cv_issue(1, "1"), cv_issue(2, "2")], 3), page([cv_issue(3, "3", img=False)], 3, 2)])
        got = cv.volume_issues("796")
        self.assertEqual([g["issue_id"] for g in got], ["1", "2", "3"])
        self.assertEqual(got[0], {"issue_id": "1", "number": "1", "cover_date": "2020-01-01", "store_date": None,
                                  "cover_url": "https://cv/1.jpg", "name": None})
        self.assertIsNone(got[2]["cover_url"])
        self.assertIn("filter=volume:796", self.urls[0])
        self.assertIn("offset=2", self.urls[1])

    def test_requests_are_spaced(self):
        cv = self.make([page([cv_issue(1, "1")], 2), page([cv_issue(2, "2")], 2, 1)])
        cv.volume_issues("796")
        self.assertAlmostEqual(sum(self.slept), 1.1)

    def test_hourly_budget(self):
        cv = self.make([page([], 0)] * 3, per_hour=2, gap=0)
        cv.volume_issues("1")
        cv.volume_issues("2")
        with self.assertRaises(comicvine.ComicVineBusy):
            cv.volume_issues("3")
        self.now += 3601
        cv.volume_issues("3")

    def test_api_error(self):
        cv = self.make([{"status_code": 100, "error": "Invalid API Key"}])
        with self.assertRaisesRegex(comicvine.ComicVineError, "Invalid API Key"):
            cv.volume_issues("796")

    def test_volume(self):
        cv = self.make([{"status_code": 1, "error": "OK", "results": {
            "id": 796, "name": "Batman", "start_year": "1940", "publisher": {"name": "DC Comics"},
            "count_of_issues": 713, "image": {"small_url": "https://cv/b.jpg"}}}])
        self.assertEqual(cv.volume("796"), {"volume_id": "796", "name": "Batman", "start_year": "1940",
                                            "publisher": "DC Comics", "issues": 713, "cover_url": "https://cv/b.jpg", "deck": None})
        self.assertIn("/volume/4050-796/", self.urls[0])
        bad = self.make([{"status_code": 1, "results": []}])
        with self.assertRaises(comicvine.ComicVineError) as e:
            bad.volume("796")
        self.assertNotIn("KEY123", str(e.exception))

    def test_errors_never_contain_key(self):
        def fetch(url):
            raise OSError("HTTP 500 for %s" % url)
        cv = comicvine.ComicVine("KEY123", fetch=fetch, sleep=lambda s: None)
        with self.assertRaises(comicvine.ComicVineError) as e:
            cv.volume_issues("796")
        self.assertNotIn("KEY123", str(e.exception))

    def test_rate_limits_are_busy(self):
        def fetch(url):
            raise urllib.error.HTTPError(url, 420, "Enhance Your Calm", {}, io.BytesIO(b""))
        cv = comicvine.ComicVine("KEY123", fetch=fetch, sleep=lambda s: None)
        with self.assertRaises(comicvine.ComicVineBusy):
            cv.volume_issues("796")
        cv = self.make([{"status_code": 107, "error": "Rate limit exceeded"}])
        with self.assertRaises(comicvine.ComicVineBusy):
            cv.volume_issues("796")

    def test_malformed_reply_is_an_error(self):
        cv = self.make([page([{"issue_number": "1", "image": "not a dict"}], 1)])
        with self.assertRaises(comicvine.ComicVineError):
            cv.volume_issues("796")

    def test_int_number_huge_values(self):
        self.assertEqual([comicvine.int_number(x) for x in ("9" * 20, "9" * 400)], [10**9, 10**9])

    def test_int_number_odd_values(self):
        self.assertEqual([comicvine.int_number(x) for x in ("1", "12.5", "-1", "0", "1/2", "AU", None, "5AU")],
                         [1000, 12500, -1000, 0, 500, 10**9, 10**9, 5000])



class TestSearchVolumes(unittest.TestCase):
    def test_search_volumes_shape(self):
        urls = []

        def fetch(url):
            urls.append(url)
            return page([{"id": 17993, "name": "Invincible", "start_year": "2003", "count_of_issues": 145,
                          "publisher": {"name": "Image"}, "image": {"small_url": "https://cv/s.jpg"}},
                         {"id": 5, "name": "Odd", "start_year": None, "count_of_issues": None,
                          "publisher": None, "image": None}], 2)
        cv = comicvine.ComicVine("KEY123", fetch=fetch, sleep=lambda s: None)
        got = cv.search_volumes("Invincible & co")
        self.assertEqual(got[0], {"volume_id": "17993", "name": "Invincible", "start_year": "2003",
                                  "publisher": "Image", "issues": 145, "cover_url": "https://cv/s.jpg", "deck": None})
        self.assertEqual(got[1], {"volume_id": "5", "name": "Odd", "start_year": None, "publisher": None,
                                  "issues": 0, "cover_url": None, "deck": None})
        self.assertIn("/search/?", urls[0])
        self.assertIn("resources=volume", urls[0])
        self.assertIn("query=Invincible+%26+co", urls[0])
        self.assertIn("limit=20", urls[0])

    def test_search_volumes_redacts_key_in_errors(self):
        def fetch(url):
            raise OSError("failed for %s" % url)
        cv = comicvine.ComicVine("KEY123", fetch=fetch, sleep=lambda s: None)
        with self.assertRaises(comicvine.ComicVineError) as e:
            cv.search_volumes("x")
        self.assertNotIn("KEY123", str(e.exception))

    def test_get_is_thread_safe(self):
        import threading
        import time
        sent, lock = [], threading.Lock()

        def fetch(url):
            with lock:
                sent.append(time.monotonic())
            return page([], 0)
        cv = comicvine.ComicVine("KEY123", fetch=fetch, gap=0.05)

        def work():
            for _ in range(5):
                cv.search_volumes("x")
        threads = [threading.Thread(target=work) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(30)
        self.assertEqual(len(sent), 20)
        sent.sort()
        gaps = [b - a for a, b in zip(sent, sent[1:])]
        self.assertGreaterEqual(min(gaps), 0.045)
        self.assertEqual(len(cv._sent), 20)


if __name__ == "__main__":
    unittest.main()


class TestBudget(unittest.TestCase):
    """Spec 0a: background work leaves ComicVine calls for what a person is doing."""
    def make(self):
        self.now = 0.0

        def fetch(url):
            self.now += 2
            return {"status_code": 1, "error": "OK", "results": {"id": 1, "name": "X", "publisher": None,
                                                                 "count_of_issues": 1, "image": None}}
        return comicvine.ComicVine("KEY", fetch=fetch, clock=lambda: self.now, sleep=lambda s: None, per_hour=100)

    def spend(self, cv, n):
        for _ in range(n):
            cv.volume("1")

    def test_remaining(self):
        cv = self.make()
        self.spend(cv, 15)
        self.assertEqual(cv.remaining(), 85)

    def test_floors(self):
        cv = self.make()
        self.spend(cv, 21)
        self.assertEqual(cv.remaining(), 79)
        with self.assertRaises(comicvine.ComicVineBusy):
            cv.volume("1", priority="bulk")
        cv.volume("1", priority="refresh")
        self.spend(cv, 77)
        cv.volume("1", priority="user")  # a person's own action only stops at 0
        with self.assertRaises(ValueError):
            cv.volume("1", priority="whenever")

    def test_floor_values(self):
        self.assertEqual(comicvine.FLOORS, {"user": 0, "filing": 10, "releases": 30, "refresh": 40, "import": 60,
                                            "bulk": 80})
