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
        self.assertEqual(len(cv._sent["search"]), 20)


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
        self.assertEqual(comicvine.FLOORS, {"user": 0, "filing": 10, "explore": 20, "releases": 30, "refresh": 40,
                                            "import": 60, "bulk": 80})


OK = {"status_code": 1, "error": "OK", "results": {"id": 1, "name": "X", "publisher": None, "count_of_issues": 1,
                                                   "image": None}}


class TestBuckets(unittest.TestCase):
    """Spec step 2: a budget per ComicVine resource, one global gap, a shared 10/30/60 minute backoff."""
    WALL = 1_700_000_000.0

    def make(self, **kw):
        self.now, self.slept, self.urls, self.kws, self.limit = 0.0, [], [], [], False

        def fetch(url, **k):
            self.urls.append(url)
            self.kws.append(k)
            if self.limit is True:
                raise urllib.error.HTTPError(url, 420, "Enhance Your Calm", {}, io.BytesIO(b""))
            if self.limit == 107:
                return {"status_code": 107, "error": "Rate limit exceeded"}
            return OK

        def sleep(s):
            self.slept.append(s)
            self.now += s
        return comicvine.ComicVine("KEY123", fetch=fetch, clock=lambda: self.now, sleep=sleep,
                                   wall=lambda: self.WALL + self.now, **kw)

    def test_bucket_names(self):
        for path, b in [("issue/4000-1", "issue"), ("issues", "issue"), ("volume/4050-1", "volume"),
                        ("volumes", "volume"), ("person/4040-1", "person"), ("people", "person"),
                        ("character/4005-1", "character"), ("characters", "character"), ("team/4060-1", "team"),
                        ("teams", "team"), ("story_arc/4045-1", "story_arc"), ("story_arcs", "story_arc"),
                        ("search", "search"), ("publisher/4010-1", "other")]:
            self.assertEqual(comicvine.bucket(path), b, path)
        self.assertEqual(set(comicvine.BUCKETS), {"issue", "volume", "person", "character", "team", "story_arc",
                                                  "search", "other"})
        self.assertEqual(len(comicvine.BUCKETS), 8)

    def test_constants(self):
        self.assertEqual(comicvine.BACKOFF, (600, 1800, 3600))
        self.assertEqual(comicvine.BACKOFF_RESET, 3600)
        self.assertEqual(comicvine.LONG_TIMEOUT, 120)

    def test_buckets_independent(self):
        cv = self.make(per_hour=2, gap=0)
        for path in ("volume/4050-1", "volume/4050-2", "issue/4000-1", "issues"):
            cv._get(path, {})
        for path in ("volume/4050-3", "issue/4000-2", "issues"):
            with self.assertRaises(comicvine.ComicVineBusy) as e:
                cv._get(path, {})
            self.assertEqual(e.exception.resume_at, self.WALL + 3600)  # the bucket's oldest request leaves the hour
        self.assertEqual(len(self.urls), 4)  # a refused request is never sent
        cv._get("search", {"query": "x"})
        self.assertEqual(len(self.urls), 5)
        self.assertEqual(cv.remaining("volume"), 0)
        self.assertEqual(cv.remaining("search"), 1)
        self.assertEqual(cv.remaining("person"), 2)
        self.assertEqual(cv.remaining(), 0)

    def test_gap_is_global(self):
        cv = self.make()
        cv._get("volume/4050-1", {})
        cv._get("issue/4000-1", {})
        self.assertEqual(len(self.slept), 1)
        self.assertAlmostEqual(self.slept[0], 1.1)

    def test_floors_per_bucket(self):
        cv = self.make(per_hour=100, gap=0)
        for _ in range(21):
            cv._get("volume/4050-1", {})
        self.now = 50.0
        with self.assertRaises(comicvine.ComicVineBusy) as e:
            cv._get("volume/4050-1", {}, priority="bulk")
        self.assertEqual(e.exception.resume_at, self.WALL + 3600)
        self.assertEqual(len(self.urls), 21)
        cv._get("issue/4000-1", {}, priority="bulk")
        cv._get("volume/4050-1", {}, priority="refresh")
        self.assertEqual(len(self.urls), 23)

    def test_explore_floor(self):
        cv = self.make(per_hour=100, gap=0)
        for _ in range(79):
            cv._get("person/4040-1", {})
        cv._get("person/4040-1", {}, priority="explore")  # 21 left: allowed; 20 left: refused
        with self.assertRaises(comicvine.ComicVineBusy):
            cv._get("person/4040-1", {}, priority="explore")
        cv._get("person/4040-1", {}, priority="user")

    def busy(self, cv, path="issue/4000-1"):
        with self.assertRaises(comicvine.ComicVineBusy) as e:
            cv._get(path, {})
        return e.exception

    def test_backoff_steps_and_reset(self):
        cv = self.make()
        self.limit = True
        for t, pause in [(0, 600), (600, 1800), (2400, 3600), (6000, 3600), (9600 + 3600, 600)]:
            self.now = float(t)
            sent = len(self.urls)
            e = self.busy(cv, "volume/4050-1")
            self.assertEqual(len(self.urls), sent + 1, t)
            self.assertEqual(e.resume_at, self.WALL + t + pause, t)
            # while paused, any bucket is refused without sending
            self.now = t + 10.0
            e2 = self.busy(cv, "search")
            self.assertEqual(len(self.urls), sent + 1, t)
            self.assertEqual(e2.resume_at, self.WALL + t + pause, t)
            self.assertRegex(str(e2), r"^ComicVine asked us to slow down; resuming at \d\d:\d\d$")
        self.limit = False
        self.now = 9600 + 3600 + 600.0
        self.assertEqual(cv._get("issue/4000-1", {}), OK)

    def test_backoff_no_reset_within_hour(self):
        cv = self.make()
        self.limit = True
        self.busy(cv)
        self.now = 600 + 3599.0  # pause ended at 600; not yet an hour of quiet
        e = self.busy(cv)
        self.assertEqual(e.resume_at, self.WALL + self.now + 1800)

    def test_429_backs_off(self):
        cv = self.make()

        def fetch(url, **k):
            raise urllib.error.HTTPError(url, 429, "Too Many Requests", {}, io.BytesIO(b""))
        cv.fetch = fetch
        self.assertEqual(self.busy(cv).resume_at, self.WALL + 600)

    def test_status_107_backs_off(self):
        cv = self.make()
        self.limit = 107
        e = self.busy(cv)
        self.assertEqual(e.resume_at, self.WALL + 600)
        self.limit = False
        self.now = 599.0
        for b in comicvine.BUCKETS:
            path = {"other": "publisher/4010-1"}.get(b, b)
            self.assertEqual(self.busy(cv, path).resume_at, self.WALL + 600, b)
        self.assertEqual(len(self.urls), 1)
        self.now = 600.0
        self.assertEqual(cv._get("issue/4000-1", {}), OK)

    def test_busy_message(self):
        cv = self.make()
        self.limit = True
        e = self.busy(cv)
        self.assertRegex(str(e), r"^ComicVine asked us to slow down; resuming at \d\d:\d\d$")
        import time
        self.assertTrue(str(e).endswith(time.strftime("%H:%M", time.localtime(self.WALL + 600))))

    def test_busy_resume_default(self):
        self.assertIsNone(comicvine.ComicVineBusy("x").resume_at)
        self.assertEqual(comicvine.ComicVineBusy("x", resume_at=5.0).resume_at, 5.0)

    def test_budgets_summary(self):
        cv = self.make()
        for _ in range(3):
            cv._get("volume/4050-1", {})
        b = cv.budgets()
        self.assertEqual(set(b["buckets"]), set(comicvine.BUCKETS))
        self.assertEqual(b["buckets"]["volume"], {"used": 3, "left": 177, "per_hour": 180})
        self.assertEqual(b["buckets"]["issue"], {"used": 0, "left": 180, "per_hour": 180})
        self.assertIsNone(b["resume"])
        self.assertIsNone(b["paused_until"])
        self.assertEqual(b["backoff_step"], 0)
        self.limit = True
        self.busy(cv)
        b = cv.budgets()
        self.assertRegex(b["resume"], r"^\d\d:\d\d$")
        self.assertEqual(b["paused_until"], self.WALL + self.now + 600)
        self.assertEqual(b["backoff_step"], 1)
        self.assertEqual(b["buckets"]["issue"]["used"], 1)  # the refused-by-ComicVine request still counts

    def test_timeout_passed_through(self):
        cv = self.make()
        cv._get("person/4040-1", {}, timeout=comicvine.LONG_TIMEOUT)
        cv._get("issues", {})
        self.assertEqual(self.kws, [{"timeout": 120}, {}])

    def test_key_never_in_error_or_log(self):
        import logging

        def fetch(url, **k):
            raise urllib.error.HTTPError(url, 500, "Server Error for " + url, {}, io.BytesIO(b""))
        cv = comicvine.ComicVine("KEY123", fetch=fetch, sleep=lambda s: None)
        records = []

        class H(logging.Handler):
            def emit(self, record):
                records.append(record)
        root, h = logging.getLogger(), H(level=logging.DEBUG)
        old = root.level
        root.addHandler(h)
        root.setLevel(logging.DEBUG)
        try:
            with self.assertRaises(comicvine.ComicVineError) as e:
                cv._get("person/4040-1", {})
        finally:
            root.removeHandler(h)
            root.setLevel(old)
        self.assertNotIn("KEY123", str(e.exception))
        self.assertIn("***", str(e.exception))
        self.assertFalse(any("KEY123" in r.getMessage() for r in records))
