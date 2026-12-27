import json
import os
import re
import unittest

from airdcpp import AirDC, AirDCError
from tests.fakes import FakeHttp, unused_port_url
from tests.paths import P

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

    extra = {}

    def __call__(self, m, p, q, b):
        if (m, p) in self.extra:
            return self.extra[(m, p)]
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
        self.assertEqual(self.fake.requests[1]["body"], {"expiration": 120})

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

    def test_results_carry_the_sharing_user_and_path(self):
        self.assertIsNone(self.c.results(7)[0].user)  # the fixture's user has no cid: nothing to open
        row = dict(fx("results")[0], path="/Comics/Hellblazer/Hellblazer 001.cbr",
                   users={"count": 3, "user": {"cid": "C1", "hub_url": "h:411", "nicks": "a"}})
        Router.extra = {("GET", "/api/v1/search/7/results/0/200"): (200, [row])}
        try:
            r = self.c.results(7)[0]
        finally:
            Router.extra = {}
        self.assertEqual((r.path, r.user), ("/Comics/Hellblazer/Hellblazer 001.cbr",
                                            {"cid": "C1", "hub_url": "h:411", "nicks": "a"}))

    def test_folder_list_calls(self):
        Router.extra = {
            ("POST", "/api/v1/filelists"): (200, {"id": "C1", "state": {"id": "download_pending"}}),
            ("GET", "/api/v1/filelists/C1"): (200, {"id": "C1", "state": {"id": "loaded"},
                                                    "location": {"path": "/x/", "complete": True}}),
            ("GET", "/api/v1/filelists/C1/items/0/1000"): (200, {"items": [
                {"name": "a 001.cbr", "size": 5, "tth": "T1", "path": "/x/a 001.cbr", "type": {"id": "file"}},
                {"name": "sub", "path": "/x/sub/", "type": {"id": "directory"}}]}),
            ("DELETE", "/api/v1/filelists/C1"): (204, ""),
            ("POST", "/api/v1/queue/bundles/file"): (200, {"id": 1}),
        }
        try:
            sid, was = self.c.open_list({"cid": "C1", "hub_url": "h:411", "nicks": "a"}, "/x/")
            self.assertEqual((sid, was), ("C1", None))
            self.assertEqual(self.fake.requests[-1]["body"], {"user": {"cid": "C1", "hub_url": "h:411"}, "directory": "/x/"})
            self.assertTrue(self.c.list_ready(sid, "/x/"))
            self.assertFalse(self.c.list_ready(sid, "/y/"))
            items = self.c.list_items(sid)
            self.assertEqual([(i.name, i.size, i.tth) for i in items], [("a 001.cbr", 5, "T1")])
            self.c.close_list(sid)
            self.c.download_from({"cid": "C1", "hub_url": "h:411"}, "T1", 5, "a 001.cbr", P("q:\\s\\"))
            self.assertEqual(self.fake.requests[-1]["body"], {
                "target_name": "a 001.cbr", "target_directory": P("q:\\s\\"), "size": 5, "tth": "T1", "priority": 3,
                "user": {"cid": "C1", "hub_url": "h:411"}})
        finally:
            Router.extra = {}

    def test_forget_removes_the_folders_bundles(self):
        Router.extra = {
            ("GET", "/api/v1/queue/bundles/0/500"): (200, [
                {"id": 11, "name": "a.cbz", "target": P("Q:\\staging\\a2\\a.cbz"), "size": 5, "status": {"id": "failed"}},
                {"id": 12, "name": "b.cbz", "target": P("Q:\\staging\\a3\\b.cbz"), "size": 5, "status": {"id": "queued"}}]),
            ("POST", "/api/v1/queue/bundles/11/remove"): (200, None),
        }
        try:
            self.c.forget(P("Q:\\staging\\a2"))
            self.assertEqual(self.fake.requests[-1]["path"], "/api/v1/queue/bundles/11/remove")
            self.assertFalse(any(r["path"].endswith("/12/remove") for r in self.fake.requests))
        finally:
            Router.extra = {}

    def test_airdc_on_another_computer(self):
        here = os.path.join(os.sep + "srv", "staging")
        for there, sent in ((P("D:\\Shared\\staging\\"), P("D:\\Shared\\staging\\i1\\")), ("/downloads", "/downloads/i1/")):
            c = AirDC(self.fake.url, "u", "p", folders=(here, there))
            self.assertEqual(c._to_airdc(os.path.join(here, "i1", "")), sent)
            self.assertEqual(c._from_airdc(sent + "X 1.cbz"), os.path.join(here, "i1", "X 1.cbz"))
            self.assertEqual(c._from_airdc("/elsewhere/x.cbz"), "/elsewhere/x.cbz")
            self.assertEqual(c._to_airdc(here + "-other"), here + "-other")
        self.assertEqual(self.c._to_airdc(P("Q:\\s\\i1\\")), P("Q:\\s\\i1\\"))  # nothing set: as it is

    def test_a_list_open_already_moves_to_the_folder(self):
        Router.extra = {
            ("POST", "/api/v1/filelists"): (409, {"message": "Filelist from this user is open already"}),
            ("GET", "/api/v1/filelists/C1"): (200, {"id": "C1", "location": {"path": "/old/"}}),
            ("POST", "/api/v1/filelists/C1/directory"): (200, None),
        }
        try:
            self.assertEqual(self.c.open_list({"cid": "C1", "hub_url": "h:411"}, "/x/"), ("C1", "/old/"))
            self.assertEqual(self.fake.requests[-1]["body"], {"list_path": "/x/"})
        finally:
            Router.extra = {}

    def test_download_body(self):
        self.c.download(7, "R1", P("q:\\Media\\mylar_airdc\\111\\"))
        self.assertEqual(self.fake.requests[-1]["body"],
                         {"target_directory": P("q:\\Media\\mylar_airdc\\111\\"), "priority": 3})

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
