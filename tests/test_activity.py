import json
import unittest

from activity import Activity
from airdcpp import AirDC
from mylar_api import MylarApi
from search_job import JobRunner
from tests.fakes import FakeHttp
from tests.test_search_job import Clock, FakeAirDC, R, issue


class TestActivity(unittest.TestCase):
    def test_since_and_cap(self):
        a = Activity(maxlen=3)
        for n in range(5):
            a.add("airdc", "m%d" % n)
        got = a.since(0)
        self.assertEqual([e["msg"] for e in got], ["m2", "m3", "m4"])
        self.assertEqual([e["seq"] for e in got], [3, 4, 5])
        self.assertEqual([e["msg"] for e in a.since(4)], ["m4"])
        self.assertEqual(a.since(5), [])
        e = got[0]
        self.assertEqual(set(e), {"seq", "t", "src", "msg", "detail", "poll", "level"})


class TestAirDCLogged(unittest.TestCase):
    def setUp(self):
        def route(m, p, q, b):
            if p.endswith("/sessions/authorize"):
                return 200, {"auth_token": "TOKEN123", "refresh_token": "REFRESH456", "user": {"username": "u"}}
            if p.endswith("/hubs"):
                return 200, [{"connect_state": {"id": "connected"}}]
            if p.endswith("/search") and m == "POST":
                return 200, {"id": 7}
            return 404, {"message": "no"}
        self.fake = FakeHttp(route)
        self.feed = Activity()
        self.c = AirDC(self.fake.url, "u", "SECRETPASS", feed=self.feed)

    def tearDown(self):
        self.fake.close()

    def test_calls_logged_without_secrets(self):
        self.c.create_instance()
        self.c.status()
        got = self.feed.since(0)
        msgs = [e["msg"] for e in got]
        self.assertTrue(any("POST /search" in m and "200" in m for m in msgs), msgs)
        self.assertTrue(any("authorize" in m for m in msgs), msgs)
        hubs = [e for e in got if "GET /hubs" in e["msg"]]
        self.assertEqual([e["poll"] for e in hubs], [True])  # health polling is marked so the pane can hide it
        dump = json.dumps(got)
        for secret in ("SECRETPASS", "TOKEN123", "REFRESH456"):
            self.assertNotIn(secret, dump)

    def test_errors_logged(self):
        try:
            self.c.download(7, "R1", "x")
        except Exception:
            pass
        bad = [e for e in self.feed.since(0) if "404" in e["msg"]]
        self.assertEqual([e["level"] for e in bad], ["error"])


class TestMylarLogged(unittest.TestCase):
    def test_force_process_logged_without_key(self):
        fake = FakeHttp(lambda m, p, q, b: (200, "Successfully submitted request for post-processing"))
        try:
            feed = Activity()
            MylarApi(fake.url, "SECRETKEY", feed=feed).force_process("q:\\s\\1", "A 001.cbz", "1", "C")
            got = feed.since(0)
            self.assertIn("forceProcess", got[-1]["msg"])
            self.assertIn("Successfully submitted", json.dumps(got))
            self.assertNotIn("SECRETKEY", json.dumps(got))
        finally:
            fake.close()


class TestSearchLogged(unittest.TestCase):
    def test_pattern_and_matches_logged(self):
        clock, feed = Clock(), Activity()
        air = FakeAirDC(clock, answers={"Terra Obscura 003": [R("a", "Terra Obscura 003 (2003).cbr"),
                                                               R("b", "Top 10 003.cbr")]})
        r = JobRunner(air, gap=10, collect_wait=5, sleep=clock.sleep, clock=clock.now, feed=feed)
        r.submit("C1", "Terra Obscura", [issue(3)])
        r.run_pending()
        got = feed.since(0)
        hit = [e for e in got if "Terra Obscura 003" in e["msg"] and e["src"] == "search" and "→" in e["msg"]]
        self.assertTrue(hit, [e["msg"] for e in got])
        self.assertIn("2 results", hit[-1]["msg"])
        self.assertIn("1 match", hit[-1]["msg"])
        self.assertTrue(any("Terra Obscura 003 (2003).cbr" in line for line in hit[-1]["detail"]))
        self.assertTrue(any("Top 10 003.cbr" in line for line in hit[-1]["detail"]))


if __name__ == "__main__":
    unittest.main()
