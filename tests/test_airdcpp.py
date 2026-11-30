import json
import os
import re
import unittest

from airdcpp import AirDC, AirDCError
from tests.fakes import FakeHttp, unused_port_url

FIX = os.path.join(os.path.dirname(__file__), "fixtures", "airdcpp")


def fx(name):
    with open(os.path.join(FIX, name + ".json"), encoding="utf-8") as f:
        return json.load(f)


class Router:
    """Default AirDC++ behaviour; tests override entries."""

    def __init__(self):
        self.unauth_once = False
        self.authorize_status = 200
        self.hubs = fx("hubs")

    def __call__(self, m, p, q, b):
        if p == "/api/v1/sessions/authorize":
            return (self.authorize_status, fx("authorize") if self.authorize_status == 200 else {"message": "bad"})
        if self.unauth_once:
            self.unauth_once = False
            return 401, {"message": "Invalid session token"}
        if p == "/api/v1/hubs":
            return 200, self.hubs
        if p == "/api/v1/search" and m == "POST":
            return 200, fx("create_instance")
        if re.fullmatch(r"/api/v1/search/7/hub_search", p):
            return 200, dict(fx("hub_search"), queue_time=15000)
        if re.fullmatch(r"/api/v1/search/7/results/0/\d+", p):
            return 200, fx("results")
        if re.fullmatch(r"/api/v1/search/9(/.*)?", p):
            return 404, {"message": "Entity not found"}
        if re.fullmatch(r"/api/v1/search/7/results/R1/download", p):
            return 200, {"bundle_info": {"id": 1}}
        if p == "/api/v1/search/7" and m == "DELETE":
            return 204, ""
        if p.startswith("/api/v1/queue/bundles/0/"):
            return 200, fx("bundles")
        return 404, {"message": "no route " + p}


class TestAirDC(unittest.TestCase):
    def setUp(self):
        self.r = Router()
        self.fake = FakeHttp(self.r)
        self.c = AirDC(self.fake.url, "u", "p")

    def tearDown(self):
        self.fake.close()

    def test_login_header(self):
        self.c.create_instance()
        auth = self.fake.requests[0]
        self.assertEqual(auth["path"], "/api/v1/sessions/authorize")
        self.assertEqual(auth["body"], {"username": "u", "password": "p"})
        self.assertEqual(self.fake.requests[1]["headers"].get("Authorization"), "X")
        self.assertEqual(self.fake.requests[1]["body"], {"expiration_minutes": 120})

    def test_reauth_on_401(self):
        self.c.create_instance()
        self.r.unauth_once = True
        self.assertEqual(self.c.create_instance(), 7)
        paths = [x["path"] for x in self.fake.requests]
        self.assertEqual(paths.count("/api/v1/sessions/authorize"), 2)

    def test_hub_search_body(self):
        qt = self.c.hub_search(7, "Hellblazer 001", ["cbr", "cbz"])
        self.assertEqual(qt, 15.0)
        self.assertEqual(self.fake.requests[-1]["body"],
                         {"query": {"pattern": "Hellblazer 001", "extensions": ["cbr", "cbz"], "file_type": "any"}})

    def test_results_parsing(self):
        res = self.c.results(7)
        self.assertEqual([r.id for r in res], ["R1", "R3"])
        r = res[0]
        self.assertEqual((r.name, r.size, r.tth, r.sources, r.free_slots),
                         ("Hellblazer 001 (1988) (c2c).cbr", 20000000, "TTH1", 3, 2))

    def test_download_body(self):
        self.c.download(7, "R1", "q:\\Media\\mylar_airdc\\111\\")
        self.assertEqual(self.fake.requests[-1]["body"],
                         {"target_directory": "q:\\Media\\mylar_airdc\\111\\", "priority": 3})

    def test_bundle_state_mapping(self):
        b = {x.id: x for x in self.c.bundles()}
        self.assertEqual([b[i].state for i in range(1, 7)],
                         ["queued", "downloading", "finished", "finished", "failed", "failed"])
        self.assertEqual(b[5].error, "Disk full")
        self.assertAlmostEqual(b[2].progress, 0.4)
        self.assertEqual(b[3].target, "q:\\Media\\mylar_airdc\\333\\c.cbr")

    def test_status_values(self):
        self.assertEqual(self.c.status(), "ok")
        self.r.hubs = [h for h in self.r.hubs if h["connect_state"]["id"] != "connected"]
        self.assertEqual(self.c.status(), "no_hubs")
        self.r.authorize_status = 401
        self.assertEqual(AirDC(self.fake.url, "u", "bad").status(), "login_failed")
        self.assertEqual(AirDC(unused_port_url(), "u", "p", timeout=2).status(), "unreachable")

    def test_expired_instance(self):
        with self.assertRaises(AirDCError) as cm:
            self.c.results(9)
        self.assertEqual(cm.exception.kind, "expired")

    def test_delete_instance_ignores_404(self):
        self.c.delete_instance(9)
        self.c.delete_instance(7)


if __name__ == "__main__":
    unittest.main()
