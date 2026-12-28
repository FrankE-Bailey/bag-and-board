import io
import unittest
import urllib.error
import urllib.parse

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

        def fetch(url):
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
        stamps = sorted(cv._sent["search"])  # the send times the lock serializes; the fetch runs after release
        self.assertEqual(len(stamps), 20)
        gaps = [b - a for a, b in zip(stamps, stamps[1:])]
        tick = time.get_clock_info("monotonic").resolution  # ~15.6 ms on Windows: stamps are read from this clock
        self.assertGreaterEqual(min(gaps), 0.05 - tick - 1e-6)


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

    def test_a_refused_background_job_doesnt_stop_a_person(self):
        cv = self.make()
        self.limit = True
        with self.assertRaises(comicvine.ComicVineBusy):
            cv._get("volume/4050-1", {}, priority="bulk")
        self.now = 10.0
        for p in ("bulk", "filing", "explore"):  # the rest of the background waits
            with self.assertRaises(comicvine.ComicVineBusy):
                cv._get("search", {}, priority=p)
        self.assertEqual(len(self.urls), 1)
        self.limit = False
        self.assertEqual(cv._get("search", {}), OK)  # a person's own request is tried
        self.limit = True
        self.assertEqual(self.busy(cv, "volume/4050-1").resume_at, self.WALL + 600)  # refused too: now they wait as well
        sent = len(self.urls)
        self.assertEqual(self.busy(cv, "search").resume_at, self.WALL + 600)
        self.assertEqual((len(self.urls), cv.budgets()["backoff_step"]), (sent, 1))  # and the pause didn't grow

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


class TestEntities(unittest.TestCase):
    """Explore: people, characters, teams and arcs from ComicVine, and the issues they appear in."""
    def make(self, replies):
        self.urls, self.kws = [], []
        it = iter(replies)

        def fetch(url, **k):
            self.urls.append(url)
            self.kws.append(k)
            return next(it)
        return comicvine.ComicVine("KEY123", fetch=fetch, sleep=lambda s: None)

    def query(self, i=0):
        from urllib.parse import urlparse, parse_qs
        return urlparse(self.urls[i]).path, parse_qs(urlparse(self.urls[i]).query)

    def test_search_entities_request_and_shape(self):
        # the real reply (live check 2026-12-24): people and teams carry the misspelled count_of_isssue_appearances,
        # None or 0, so their count is unknown; characters carry the real count_of_issue_appearances
        cv = self.make([page([
            {"resource_type": "person", "id": 40382, "name": "Alan Moore", "count_of_isssue_appearances": None,
             "image": {"small_url": "https://cv/am.jpg"}, "deck": "Writer"},
            {"resource_type": "character", "id": 1699, "name": "Batman", "count_of_issue_appearances": 25456,
             "image": None, "deck": None},
            {"resource_type": "team", "id": 5701, "name": "Doom Patrol", "count_of_isssue_appearances": 0,
             "image": None, "deck": None},
            {"resource_type": "volume", "id": 17993, "name": "Invincible"}], 4)])
        got = cv.search_entities("kirkman")
        path, q = self.query()
        self.assertEqual(path, "/api/search/")
        self.assertEqual(q["resources"], ["person,character,team"])  # /search never answers with story arcs
        self.assertEqual(q["field_list"], ["id,name,count_of_issue_appearances,image,deck,resource_type"])
        self.assertIn("resource_type", q["field_list"][0].split(","))  # the field results are sorted by
        self.assertEqual(q["limit"], ["20"])
        self.assertEqual(q["query"], ["kirkman"])
        self.assertEqual(got, [
            {"kind": "person", "entity_id": "40382", "name": "Alan Moore", "issue_count": None,
             "image_url": "https://cv/am.jpg", "deck": "Writer"},
            {"kind": "character", "entity_id": "1699", "name": "Batman", "issue_count": 25456, "image_url": None,
             "deck": None},
            {"kind": "team", "entity_id": "5701", "name": "Doom Patrol", "issue_count": None, "image_url": None,
             "deck": None}])

    def test_search_arcs_request_and_shape(self):
        # /search never finds story arcs; story_arcs?filter=name: does (a contains-match)
        cv = self.make([page([
            {"id": 40761, "name": '"Batman" Knightfall', "deck": "Bane breaks the Bat.",
             "image": {"small_url": "https://cv/kf.jpg"}, "publisher": {"id": 10, "name": "DC Comics"},
             "count_of_isssue_appearances": 0}], 1)])
        got = cv.search_arcs("  Knight,fall: | x ")
        path, q = self.query()
        self.assertEqual(path, "/api/story_arcs/")
        self.assertEqual(q["filter"], ["name:Knightfall x"])
        self.assertEqual(q["field_list"], ["id,name,deck,image,publisher,count_of_isssue_appearances"])
        self.assertEqual(q["limit"], ["20"])
        self.assertEqual(cv.remaining("story_arc"), cv.per_hour - 1)
        self.assertEqual(cv.remaining("search"), cv.per_hour)
        self.assertEqual(got, [{"kind": "arc", "entity_id": "40761", "name": '"Batman" Knightfall',
                                "issue_count": None, "image_url": "https://cv/kf.jpg",
                                "deck": "Bane breaks the Bat."}])

    def test_search_arcs_nothing_left_asks_nothing(self):
        cv = self.make([])
        self.assertEqual(cv.search_arcs(" ,|: "), [])
        self.assertEqual(self.urls, [])

    def test_search_arcs_malformed(self):
        cv = self.make([page([{"name": "no id"}], 1)])
        with self.assertRaises(comicvine.ComicVineError) as e:
            cv.search_arcs("knightfall")
        self.assertEqual(str(e.exception), "ComicVine sent an unexpected reply (KeyError)")

    def test_search_entities_malformed(self):
        cv = self.make([page([{"resource_type": "person", "name": "no id"}], 1)])
        with self.assertRaises(comicvine.ComicVineError) as e:
            cv.search_entities("x")
        self.assertEqual(str(e.exception), "ComicVine sent an unexpected reply (KeyError)")

    def test_entity_paths(self):
        self.assertEqual(comicvine.ComicVine.ENTITY_PATHS,
                         {"person": "person/4040-", "character": "character/4005-", "team": "team/4060-"})

    def test_entity_person(self):
        # the real person reply: the list is `issues` and the count is the misspelled count_of_isssue_appearances,
        # None; the count is then the list's length (an id listed twice counted once)
        cv = self.make([{"status_code": 1, "error": "OK", "results": {
            "id": 40439, "name": "Robert Kirkman", "site_detail_url": "https://cv/person/40439",
            "image": {"small_url": "https://cv/rk.jpg"}, "count_of_isssue_appearances": None,
            "issues": [{"id": 1, "name": "a"}, {"id": 2}, {"id": 1}],
            "volume_credits": [{"id": 17993, "name": "Invincible"}],
            "story_arc_credits": [{"id": 55, "name": "Invincible War"}],
            "date_last_updated": "2024-01-02 03:04:05"}}])
        got = cv.entity("person", "40439")
        path, q = self.query()
        self.assertEqual(path, "/api/person/4040-40439/")
        self.assertEqual(q["field_list"], ["id,name,site_detail_url,image,issues,volume_credits,story_arc_credits,"
                                           "date_last_updated"])
        self.assertEqual(self.kws, [{"timeout": 120}])
        self.assertEqual(got, {"kind": "person", "entity_id": "40439", "name": "Robert Kirkman",
                               "site_url": "https://cv/person/40439", "image_url": "https://cv/rk.jpg",
                               "issue_count": 2, "issue_ids": ["1", "2", "1"],
                               "arcs": [{"entity_id": "55", "name": "Invincible War"}],
                               "first_issue_id": None, "date_last_updated": "2024-01-02 03:04:05"})
        self.assertNotIn("volume_credits", got)

    def test_entity_character_real_reply(self):
        cv = self.make([{"status_code": 1, "error": "OK", "results": {
            "id": 1699, "name": "Batman", "count_of_issue_appearances": 3,
            "issue_credits": [{"id": 7}, {"id": 8}], "first_appeared_in_issue": {"id": 105764, "name": None,
                                                                                "issue_number": "27"}}}])
        got = cv.entity("character", "1699")
        q = self.query()[1]
        self.assertEqual(q["field_list"], ["id,name,site_detail_url,image,count_of_issue_appearances,issue_credits,"
                                           "volume_credits,story_arc_credits,first_appeared_in_issue,"
                                           "date_last_updated"])
        self.assertEqual((got["issue_count"], got["issue_ids"], got["first_issue_id"]), (3, ["7", "8"], "105764"))

    def test_entity_team_real_reply(self):
        # a team lists issue_credits, but its count is the misspelled count_of_isssue_appearances, 0
        cv = self.make([{"status_code": 1, "error": "OK", "results": {
            "id": 5701, "name": "Doom Patrol", "count_of_isssue_appearances": 0,
            "issue_credits": [{"id": 7}, {"id": 8}, {"id": 9}], "first_appeared_in_issue": {"id": 4}}}])
        got = cv.entity("team", "5701")
        self.assertEqual(self.query()[1]["field_list"][0].split(",")[4:6],
                         ["count_of_issue_appearances", "issue_credits"])
        self.assertEqual((got["issue_count"], got["issue_ids"]), (3, ["7", "8", "9"]))

    def test_entity_list_falls_back_to_the_other_name(self):
        cv = self.make([{"status_code": 1, "results": {"id": 1, "issue_credits": [{"id": 5}]}},
                        {"status_code": 1, "results": {"id": 2, "issues": [{"id": 6}]}}])
        self.assertEqual(cv.entity("person", "1")["issue_ids"], ["5"])
        self.assertEqual(cv.entity("character", "2")["issue_ids"], ["6"])

    def test_entity_character_long_timeout(self):
        cv = self.make([{"status_code": 1, "results": {"id": 1699, "name": "Batman"}}])
        got = cv.entity("character", "1699")
        self.assertEqual(self.query()[0], "/api/character/4005-1699/")
        self.assertEqual(self.kws, [{"timeout": 120}])
        self.assertEqual((got["issue_ids"], got["arcs"], got["first_issue_id"], got["image_url"],
                          got["issue_count"]), ([], [], None, None, 0))

    def test_entity_team_default_timeout(self):
        cv = self.make([{"status_code": 1, "results": {"id": 21, "name": "Avengers"}}])
        got = cv.entity("team", "21")
        self.assertEqual(self.query()[0], "/api/team/4060-21/")
        self.assertEqual(self.kws, [{}])
        self.assertEqual((got["kind"], got["entity_id"], got["name"]), ("team", "21", "Avengers"))

    def test_entity_kind_checked(self):
        cv = self.make([])
        for kind in ("volume", "arc", "story_arc", ""):
            with self.assertRaises(ValueError):
                cv.entity(kind, "1")
        self.assertEqual(self.urls, [])

    def test_entity_id_checked(self):
        cv = self.make([])
        for bad in ("1/../volume/4050-2", "1?x=1", "", "12a", " 12", "\u00b2", None):
            with self.assertRaises(ValueError):
                cv.entity("person", bad)
        self.assertEqual(self.urls, [])

    def test_entity_malformed(self):
        cv = self.make([{"status_code": 1, "error": "OK", "results": []}])
        with self.assertRaises(comicvine.ComicVineError) as e:
            cv.entity("person", "1")
        self.assertRegex(str(e.exception), r"^ComicVine sent an unexpected reply \(\w+\)$")
        self.assertNotIn("KEY123", str(e.exception))

    def test_story_arc_request_keeps_api_order(self):
        cv = self.make([{"status_code": 1, "error": "OK", "results": {
            "id": 55, "name": "Invincible War", "deck": "A war.", "publisher": {"id": 31, "name": "Image"},
            "count_of_issue_appearances": 4, "issues": [{"id": 30}, {"id": 10}, {"id": 20}]}}])
        got = cv.story_arc("55")
        path, q = self.query()
        self.assertEqual(path, "/api/story_arc/4045-55/")
        self.assertEqual(q["field_list"], ["id,name,deck,publisher,count_of_issue_appearances,issues"])
        self.assertEqual(got, {"arc_id": "55", "name": "Invincible War", "deck": "A war.", "publisher": "Image",
                               "issue_count": 4, "issue_ids": ["30", "10", "20"]})

    def test_story_arc_real_reply_counts_its_list(self):
        # the real arc reply: the count is the misspelled count_of_isssue_appearances, 0
        cv = self.make([{"status_code": 1, "error": "OK", "results": {
            "id": 40761, "name": '"Batman" Knightfall', "publisher": {"name": "DC Comics"},
            "count_of_isssue_appearances": 0, "issues": [{"id": 491}, {"id": 492}, {"id": 659}]}}])
        got = cv.story_arc("40761")
        self.assertEqual((got["issue_count"], got["issue_ids"]), (3, ["491", "492", "659"]))

    def test_story_arc_sparse_reply(self):
        cv = self.make([{"status_code": 1, "error": "OK", "results": {"id": 55, "name": "X", "publisher": None,
                                                                       "issues": None}}])
        self.assertEqual(cv.story_arc("55"), {"arc_id": "55", "name": "X", "deck": None, "publisher": None,
                                              "issue_count": 0, "issue_ids": []})

    def test_story_arc_id_checked(self):
        cv = self.make([])
        for bad in ("5/../x", "", "5a", "5?api_key=1"):
            with self.assertRaises(ValueError):
                cv.story_arc(bad)
        self.assertEqual(self.urls, [])

    def test_story_arc_malformed(self):
        cv = self.make([{"status_code": 1, "error": "OK", "results": []}])
        with self.assertRaises(comicvine.ComicVineError) as e:
            cv.story_arc("1")
        self.assertRegex(str(e.exception), r"^ComicVine sent an unexpected reply \(\w+\)$")

    def test_issues_by_ids_batches(self):
        stub = {"id": 5, "volume": {"id": 796, "name": "Batman"}, "issue_number": "12.5",
                "cover_date": "1940-04-01", "name": "The Joker"}
        cv = self.make([page([stub], 1), page([], 0), page([{"id": 6, "volume": None, "issue_number": None}], 1)])
        got = cv.issues_by_ids([str(i) for i in range(250)])
        self.assertEqual(len(self.urls), 3)
        for i, ids in enumerate((range(100), range(100, 200), range(200, 250))):
            path, q = self.query(i)
            self.assertEqual(path, "/api/issues/")
            self.assertEqual(q["filter"], ["id:" + "|".join(map(str, ids))])
            self.assertEqual(q["field_list"], ["id,volume,issue_number,cover_date,name"])
            self.assertEqual(q["limit"], ["100"])
        self.assertEqual(got, [
            {"issue_id": "5", "volume_id": "796", "volume_name": "Batman", "number": "12.5",
             "int_number": comicvine.int_number("12.5"), "cover_date": "1940-04-01", "name": "The Joker"},
            {"issue_id": "6", "volume_id": None, "volume_name": None, "number": None,
             "int_number": comicvine.int_number(None), "cover_date": None, "name": None}])
        self.assertEqual(got[0]["int_number"], 12500)

    def test_issues_by_ids_dedupes_and_checks(self):
        cv = self.make([page([], 0), page([], 0)])
        ids = (str(i) for i in list(range(150)) + list(range(0, 150, 3)) + ["1|2", "7&x=1", "abc", ""])
        cv.issues_by_ids(ids)  # any iterable
        self.assertEqual(len(self.urls), 2)
        sent = []
        for i in range(2):
            sent += self.query(i)[1]["filter"][0][len("id:"):].split("|")
        self.assertEqual(sent, [str(i) for i in range(150)])  # each once, in order, nothing else
        for u in self.urls:
            self.assertNotIn("abc", u)
            self.assertNotIn("x%3D1", u)
            self.assertNotIn("7%26x", u)

    def test_volume_credits_real_field_names(self):
        # the real reply (live check 2026-12-25, volume 89627): a volume's lists are people, characters, concepts,
        # locations and objects (no *_credits, no teams), each entry with a count; objects repeats the characters
        gwen = {"id": 125054, "name": "Gwenpool", "count": 26}
        cv = self.make([{"status_code": 1, "results": {
            "id": 89627, "people": [{"id": 56587, "name": "Alan Fine", "count": 26}], "characters": [gwen],
            "objects": [gwen], "concepts": [{"id": 44795, "name": "Fourth Wall", "count": 3}],
            "locations": [{"id": 41183, "name": "New York City", "count": None}],
            "deck": "Gwen lands in the Marvel Universe.", "description": "<p>Gwen Poole...</p>"}}])
        got = cv.volume_credits("89627")
        path, q = self.query(0)
        self.assertEqual(path, "/api/volume/4050-89627/")
        self.assertEqual(q["field_list"], ["id,people,characters,concepts,locations,deck,description"])
        self.assertEqual(got, {"person": [{"entity_id": "56587", "name": "Alan Fine", "count": 26}],
                               "character": [{"entity_id": "125054", "name": "Gwenpool", "count": 26}],
                               "concept": [{"entity_id": "44795", "name": "Fourth Wall", "count": 3}],
                               "location": [{"entity_id": "41183", "name": "New York City", "count": 0}],
                               "about": {"deck": "Gwen lands in the Marvel Universe.",
                                         "description": "<p>Gwen Poole...</p>"}})

    def test_first_appearances_batches_by_kind(self):
        rows = [{"id": 1699, "name": "Batman", "first_appeared_in_issue": {"id": 120, "name": "x", "issue_number": "27"}},
                {"id": 1700, "name": "Nobody", "first_appeared_in_issue": None}]
        cv = self.make([page(rows, 2), page([], 0), page([], 0), page([], 0)])
        got = cv.first_appearances("character", [str(i) for i in range(150)] + ["1|2", "abc", "5"])
        self.assertEqual(got, [{"kind": "character", "entity_id": "1699", "name": "Batman", "first_issue_id": "120"},
                               {"kind": "character", "entity_id": "1700", "name": "Nobody", "first_issue_id": None}])
        self.assertEqual(len(self.urls), 2)
        path, q = self.query(0)
        self.assertEqual(path, "/api/characters/")
        self.assertEqual(q["filter"], ["id:" + "|".join(map(str, range(100)))])
        self.assertEqual(q["field_list"], ["id,name,first_appeared_in_issue"])
        self.assertEqual(q["limit"], ["100"])
        self.assertEqual(self.query(1)[1]["filter"], ["id:" + "|".join(map(str, range(100, 150)))])
        cv.first_appearances("team", ["7"])
        cv.first_appearances("arc", ["8"])
        self.assertEqual([self.query(i)[0] for i in (2, 3)], ["/api/teams/", "/api/story_arcs/"])
        with self.assertRaises(ValueError):
            cv.first_appearances("person", ["1"])
        self.assertEqual(cv.first_appearances("team", []), [])

    def test_first_appearances_malformed(self):
        cv = self.make([page([{"name": "no id"}], 1)])
        with self.assertRaises(comicvine.ComicVineError):
            cv.first_appearances("character", ["1"])

    def test_issues_by_ids_empty(self):
        cv = self.make([])
        self.assertEqual((cv.issues_by_ids([]), self.urls), ([], []))

    def test_issues_by_ids_malformed(self):
        cv = self.make([page([{"volume": {"id": 1}}], 1)])
        with self.assertRaises(comicvine.ComicVineError) as e:
            cv.issues_by_ids(["1"])
        self.assertEqual(str(e.exception), "ComicVine sent an unexpected reply (KeyError)")


class TestFetchOutsideLock(unittest.TestCase):
    """A slow fetch (LONG_TIMEOUT person details) must not hold the client's lock: budgets() and other requests
    go on, still 1.1 s apart."""
    def setUp(self):
        import threading
        self.threading = threading
        self.now, self.clock_lock = 0.0, threading.Lock()

    def clock(self):
        with self.clock_lock:
            return self.now

    def sleep(self, s):
        with self.clock_lock:
            self.now += s

    def test_slow_fetch_does_not_block_others(self):
        threading = self.threading
        release, first_in = threading.Event(), threading.Event()
        sent = []

        def fetch(url, **k):
            sent.append((url, self.clock()))
            if "person" in url:
                first_in.set()
                release.wait(10)
            return OK
        cv = comicvine.ComicVine("KEY123", fetch=fetch, clock=self.clock, sleep=self.sleep)
        slow = threading.Thread(target=cv._get, args=("person/4040-1", {}),
                                kwargs={"timeout": comicvine.LONG_TIMEOUT}, daemon=True)
        slow.start()
        try:
            self.assertTrue(first_in.wait(5))
            done = []
            t = threading.Thread(target=lambda: done.append(cv.budgets()), daemon=True)
            t.start()
            t.join(2)
            self.assertEqual(len(done), 1, "budgets() waited for the slow fetch")
            self.assertEqual(done[0]["buckets"]["person"]["used"], 1)
            got = []
            t = threading.Thread(target=lambda: got.append(cv._get("issue/4000-1", {})), daemon=True)
            t.start()
            t.join(2)
            self.assertEqual(got, [OK], "a second request waited for the slow fetch")
            self.assertTrue(slow.is_alive())  # the first is still in flight
            self.assertEqual(len(sent), 2)
            self.assertGreaterEqual(sent[1][1] - sent[0][1], 1.1 - 1e-9)
        finally:
            release.set()
            slow.join(5)

    def test_spacing_holds_across_threads(self):
        import time as real_time
        threading = self.threading

        def fetch(url, **k):
            real_time.sleep(0.005)  # let the other thread in while this one is fetching
            return OK
        cv = comicvine.ComicVine("KEY123", fetch=fetch, clock=self.clock, sleep=self.sleep)

        def work(path):
            for _ in range(10):
                cv._get(path, {})
        threads = [threading.Thread(target=work, args=(p,)) for p in ("issue/4000-1", "volume/4050-1")]
        for t in threads:
            t.start()
        for t in threads:
            t.join(30)
        stamps = sorted(cv._sent["issue"] + cv._sent["volume"])
        self.assertEqual(len(stamps), 20)
        gaps = [b - a for a, b in zip(stamps, stamps[1:])]
        self.assertGreaterEqual(min(gaps), 1.1 - 1e-9)

    def test_rate_limit_from_two_in_flight_steps_once(self):
        threading = self.threading
        go = threading.Event()
        WALL = 1_700_000_000.0

        def fetch(url, **k):
            go.wait(5)
            raise urllib.error.HTTPError(url, 420, "Enhance Your Calm", {}, io.BytesIO(b""))
        cv = comicvine.ComicVine("KEY123", fetch=fetch, clock=self.clock, sleep=self.sleep,
                                 wall=lambda: WALL + self.clock())
        errors = []

        def work(path):
            try:
                cv._get(path, {})
            except comicvine.ComicVineBusy as e:
                errors.append(e)
        threads = [threading.Thread(target=work, args=(p,)) for p in ("issue/4000-1", "volume/4050-1")]
        for t in threads:
            t.start()
        import time as real_time
        deadline = real_time.monotonic() + 3
        while len(cv._sent["issue"]) + len(cv._sent["volume"]) < 2 and real_time.monotonic() < deadline:
            real_time.sleep(0.001)
        both_in_flight = len(cv._sent["issue"]) + len(cv._sent["volume"]) == 2
        go.set()
        for t in threads:
            t.join(5)
        self.assertTrue(both_in_flight, "the second request waited for the first fetch")
        self.assertEqual(len(errors), 2)
        self.assertEqual(cv.budgets()["backoff_step"], 1)  # one pause, not 10 then 30 minutes


def week_issue(i, vol=4050, store="2026-12-23"):
    return {"id": i, "issue_number": str(i), "name": None, "cover_date": "2027-02-01", "store_date": store,
            "image": {"original_url": "https://cv/%d.jpg" % i}, "volume": {"id": vol, "name": "Vol %d" % vol}}


class TestReleases(unittest.TestCase):
    def make(self, pages, **kw):
        self.urls = []
        it = iter(pages)

        def fetch(url):
            self.urls.append(urllib.parse.unquote(url))
            return next(it)

        return comicvine.ComicVine("KEY123", fetch=fetch, sleep=lambda s: None, **kw)

    def test_week_issues_pages_and_params(self):
        cv = self.make([page([week_issue(i) for i in range(100)], 250),
                        page([week_issue(i) for i in range(100, 200)], 250, 100),
                        page([week_issue(i) for i in range(200, 250)], 250, 200)])
        issues, truncated = cv.week_issues("2026-12-21", "2026-12-27")
        self.assertEqual(len(issues), 250)
        self.assertFalse(truncated)
        self.assertIn("/issues/", self.urls[0])
        self.assertIn("filter=store_date:2026-12-21|2026-12-27", self.urls[0])
        self.assertIn("field_list=id,issue_number,name,cover_date,store_date,image,volume", self.urls[0])
        self.assertEqual(issues[0], {"issue_id": "0", "number": "0", "name": None, "cover_date": "2027-02-01",
                                     "store_date": "2026-12-23", "cover_url": "https://cv/0.jpg",
                                     "volume_id": "4050", "volume_name": "Vol 4050"})

    def test_week_issues_cap(self):
        cv = self.make([page([week_issue(i) for i in range(n * 100, n * 100 + 100)], 900, n * 100) for n in range(9)])
        issues, truncated = cv.week_issues("2026-12-21", "2026-12-27")
        self.assertEqual((len(issues), truncated, len(self.urls)), (500, True, 5))

    def test_week_issues_tolerates_missing_dates(self):
        no_vol = dict(week_issue(2), volume=None)
        cv = self.make([page([week_issue(1, store=None), no_vol], 2)])
        issues, _ = cv.week_issues("2026-12-21", "2026-12-27")
        self.assertEqual([(i["issue_id"], i["store_date"]) for i in issues], [("1", None)])

    def test_volumes_by_ids_batches(self):
        vol = {"id": 1, "name": "A", "start_year": "2020", "publisher": {"name": "Image"}, "count_of_issues": 3,
               "image": {}, "deck": None}
        cv = self.make([page([vol], 1), page([], 0)])
        got = cv.volumes_by_ids([str(i) for i in range(150)])
        self.assertEqual(len(self.urls), 2)
        self.assertIn("/volumes/", self.urls[0])
        self.assertIn("filter=id:0|1|2|", self.urls[0])
        self.assertIn("filter=id:100|", self.urls[1])
        self.assertEqual(got[0]["publisher"], "Image")

    def test_releases_priority_floor(self):
        cv = self.make([], per_hour=30)
        with self.assertRaises(comicvine.ComicVineBusy):
            cv.week_issues("2026-12-21", "2026-12-27")
        with self.assertRaises(comicvine.ComicVineBusy):
            cv.volumes_by_ids(["1"])
