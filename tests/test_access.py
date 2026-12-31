"""The login: what another device can and can't do, the key cookie, and the passwords for reader apps."""
import base64
import http.client
import json
import os
import sqlite3
import tempfile
import threading
import unittest
from unittest import mock

import access
import catalogue
import config
import server
from activity import Activity
from tests.test_server import FakeAir, FakeDownloads, FakeRunner

PW = "made-up test words"


class Clock:
    def __init__(self):
        self.t = 1_800_000_000.0

    def __call__(self):
        return self.t


class Base(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(access, "ROUNDS", 1000)  # the real number is slow on purpose
        p.start()
        self.addCleanup(p.stop)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = os.path.join(tmp.name, "app.db")
        self.cat = catalogue.Catalogue(self.path)
        self.clock = Clock()
        self.acc = access.Access(self.cat, clock=self.clock)

    def dump(self):
        """Everything the database holds, as text."""
        c = sqlite3.connect(self.path)
        try:
            return "\n".join(c.iterdump())
        finally:
            c.close()


class TestRounds(unittest.TestCase):
    def test_the_real_number_of_rounds(self):
        self.assertGreaterEqual(access.ROUNDS, 600_000)


class TestAccess(Base):
    def test_password(self):
        self.assertFalse(self.acc.ready())
        with self.assertRaises(access.AccessError):
            self.acc.login("1.2.3.4", "")  # nothing set: nothing matches, not even nothing
        with self.assertRaises(access.AccessError):
            self.acc.set_password("short")
        self.acc.set_password(PW)
        self.assertTrue(self.acc.ready())
        self.assertTrue(self.acc.login("1.2.3.4", PW))
        for bad in ("", PW + " ", PW.upper(), None, 5, ["x"]):
            with self.assertRaises(access.AccessError):
                self.acc.login("9.9.9.%s" % id(bad), bad)

    def test_only_fingerprints_are_kept(self):
        self.acc.set_password(PW)
        token = self.acc.login("1.2.3.4", PW)
        _, app = self.acc.add_app("Panels")
        text = self.dump()
        for secret in (PW, token, app, app.replace("-", "")):
            self.assertNotIn(secret, text)

    def test_a_key_lasts_until_unused_for_90_days(self):
        self.acc.set_password(PW)
        token = self.acc.login("1.2.3.4", PW)
        for _ in range(4):
            self.clock.t += 80 * 86400
            self.assertTrue(self.acc.device(token))
        self.clock.t += 91 * 86400
        self.assertIsNone(self.acc.device(token))

    def test_a_key_not_kept_ends_after_12_hours(self):
        self.acc.set_password(PW)
        token = self.acc.login("1.2.3.4", PW, keep=False)
        self.clock.t += 11 * 3600
        self.assertTrue(self.acc.device(token))
        self.clock.t += 2 * 3600  # used or not
        self.assertIsNone(self.acc.device(token))

    def test_a_made_up_key_is_nobody(self):
        self.acc.set_password(PW)
        self.acc.login("1.2.3.4", PW)
        for bad in (None, "", "x", "é", "a" * 5000):
            self.assertIsNone(self.acc.device(bad))
            self.assertFalse(self.acc.app(bad))

    def test_five_wrong_make_that_device_wait(self):
        self.acc.set_password(PW)
        for _ in range(5):
            with self.assertRaises(access.AccessError) as e:
                self.acc.login("1.2.3.4", "wrong words")
            self.assertEqual(e.exception.status, 401)
        with self.assertRaises(access.AccessError) as e:
            self.acc.login("1.2.3.4", PW)  # even the right one
        self.assertEqual(e.exception.status, 429)
        self.assertTrue(self.acc.login("1.2.3.5", PW))  # another device doesn't
        self.clock.t += 301
        self.assertTrue(self.acc.login("1.2.3.4", PW))

    def test_guesses_sent_at_once_count_too(self):
        self.acc.set_password(PW)
        got = []

        def guess():
            try:
                self.acc.login("1.2.3.4", "wrong words")
            except access.AccessError as e:
                got.append(e.status)
        ts = [threading.Thread(target=guess) for _ in range(20)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertEqual((got.count(401), got.count(429)), (5, 15))

    def test_log_out_one_and_all(self):
        self.acc.set_password(PW)
        a, b = self.acc.login("1.2.3.4", PW, name="Tablet"), self.acc.login("1.2.3.5", PW, name="Phone")
        self.assertEqual({k["name"] for k in self.acc.keys()}, {"Tablet", "Phone"})
        self.acc.forget(next(k["id"] for k in self.acc.keys() if k["name"] == "Tablet"))
        self.assertIsNone(self.acc.device(a))
        self.assertTrue(self.acc.device(b))
        self.acc.forget_devices()
        self.assertIsNone(self.acc.device(b))

    def test_a_new_password_ends_every_key(self):
        self.acc.set_password(PW)
        a = self.acc.login("1.2.3.4", PW)
        _, app = self.acc.add_app("Panels")
        self.assertTrue(self.acc.app(app))
        self.acc.set_password("other made-up words")
        self.assertIsNone(self.acc.device(a))
        self.assertFalse(self.acc.app(app))
        with self.assertRaises(access.AccessError):
            self.acc.login("1.2.3.4", PW)

    def test_an_app_password_is_no_device_key_and_the_other_way_round(self):
        self.acc.set_password(PW)
        token = self.acc.login("1.2.3.4", PW)
        _, app = self.acc.add_app("Panels")
        self.assertIsNone(self.acc.device(app))
        self.assertFalse(self.acc.app(token))
        self.assertTrue(self.acc.app(app.upper().replace("-", " ")))  # typed by hand on a tablet

    def test_a_qr_code_works_once_and_for_five_minutes(self):
        with self.assertRaises(access.AccessError):
            self.acc.pair_code()  # not before there's a password
        self.acc.set_password(PW)
        code = self.acc.pair_code()
        self.assertTrue(self.acc.device(self.acc.pair(code, "Phone")))
        for bad in (code, "", None, "x", 5, "a" * 5000):
            with self.assertRaises(access.AccessError):
                self.acc.pair(bad, "Phone")
        code = self.acc.pair_code()
        self.clock.t += 301
        with self.assertRaises(access.AccessError):
            self.acc.pair(code, "Phone")

    def test_a_new_qr_code_a_new_password_or_logging_all_out_ends_the_last_one(self):
        self.acc.set_password(PW)
        for ends in (self.acc.pair_code, lambda: self.acc.set_password(PW), self.acc.forget_devices):
            code = self.acc.pair_code()
            ends()
            with self.assertRaises(access.AccessError):
                self.acc.pair(code, "Phone")

    def test_a_qr_code_scanned_twice_at_once_lets_one_in(self):
        self.acc.set_password(PW)
        code, got = self.acc.pair_code(), []

        def scan():
            try:
                got.append(self.acc.pair(code, "Phone"))
            except access.AccessError:
                pass
        ts = [threading.Thread(target=scan) for _ in range(10)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertEqual(len(got), 1)

    def test_device_names(self):
        ua = "Mozilla/5.0 (Linux; Android 14; SM-X910) AppleWebKit/537.36 Chrome/126.0 Safari/537.36"
        self.assertEqual(access.device_name(ua), "Chrome on Android")
        self.assertEqual(access.device_name("Mozilla/5.0 (iPad; CPU OS 17) Version/17 Safari/604"), "Safari on iPad")
        self.assertEqual(access.device_name("Mozilla/5.0 (Windows NT 10.0) Chrome/1 Edg/1"), "Edge on Windows")
        self.assertEqual(access.device_name(None), "Unknown device")


class TestGate(Base):
    """Host "box" is what another device asks for; "localhost" is this computer."""

    def setUp(self):
        super().setUp()
        cfg = self.cfg = config.Config(port=0, annuals_on=True, airdc_url="http://127.0.0.1:5600", airdc_user="u", airdc_pass="p",
                            staging_dir=os.path.dirname(self.path), search_gap=10, collect_wait=5)
        self.srv = server.make_server(cfg, FakeAir("ok"), FakeRunner(), FakeDownloads(), port=0, feed=Activity(),
                                      catalogue=self.cat, allowed_hosts=["box", "169.254.7.7"], access=self.acc)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)

    def ask(self, path, body=None, host="box", cookie=None, headers=None, method=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        h = {"Host": "%s:%d" % (host, self.port), **(headers or {})}
        if cookie:
            h["Cookie"] = "other=1; %s=%s" % (access.COOKIE, cookie)
        data = None
        if body is not None:
            data = body if isinstance(body, bytes) else json.dumps(body).encode()
            h.setdefault("Content-Type", "application/json")
        try:
            c.request(method or ("GET" if body is None else "POST"), path, data, h)
            r = c.getresponse()
            self.headers, raw = r.headers, r.read()
            try:
                return r.status, json.loads(raw)
            except ValueError:
                return r.status, raw.decode("utf-8", "replace")
        finally:
            c.close()

    def log_in(self, **kw):
        self.acc.set_password(PW)
        st, b = self.ask("/api/login", dict(password=PW, **kw))
        self.assertEqual(st, 200, b)
        return self.headers["Set-Cookie"].split(";")[0].split("=", 1)[1]

    CLOSED = ("/api/health", "/api/settings", "/api/shelf", "/api/queue", "/api/activity", "/api/access", "/api/nonsense",
              "/api/cover/A/a1/0", "/api/read/page?key=k&n=0", "/static/js/main.js", "/static/js/../js/main.js",
              "/static/index.html", "//api/settings", "/api/login/../settings", "/API/settings", "/%61pi/settings")

    def test_everything_is_shut_to_another_device(self):
        for ready in (False, True):
            if ready:
                self.acc.set_password(PW)
            for p in self.CLOSED:
                self.assertEqual(self.ask(p)[0], 401, (ready, p))
            for p in ("/api/settings", "/api/download", "/api/access/password", "/api/access/apps", "/api/access/pair", "/api/logout"):
                self.assertEqual(self.ask(p, {})[0], 401, (ready, p))
            for p in ("/opds", "/opds/recent", "/opds/page?key=k&n=0", "/opds/file/k"):
                self.assertEqual(self.ask(p)[0], 401, (ready, p))
                self.assertIn("Basic", self.headers["WWW-Authenticate"])

    def test_the_login_page_and_what_it_needs_are_open(self):
        st, b = self.ask("/")
        self.assertEqual(st, 200)
        self.assertIn("login.js", b)
        self.assertNotIn("main.js", b)
        for p in server.LOGIN_FILES:
            self.assertEqual(self.ask("/static/" + p)[0], 200, p)
        self.assertEqual(self.ask("/api/login"), (200, {"ready": False}))
        self.acc.set_password(PW)
        self.assertEqual(self.ask("/api/login"), (200, {"ready": True}))

    def test_this_computer_needs_none(self):
        self.assertEqual(self.ask("/api/health", host="localhost")[0], 200)
        self.assertIn("main.js", self.ask("/", host="127.0.0.1")[1])

    def test_a_forwarded_request_isnt_this_computer(self):
        for h in ("X-Forwarded-For", "Forwarded", "X-Real-IP", "Via", "CF-Connecting-IP"):
            self.assertEqual(self.ask("/api/health", host="localhost", headers={h: "1.2.3.4"})[0], 401, h)

    def test_another_device_claiming_to_be_this_one(self):
        self.assertFalse(server.from_here("192.168.1.20", "localhost:8095", {}))
        self.assertFalse(server.from_here("192.168.1.20", "127.0.0.1", {}))
        self.assertFalse(server.from_here("", "localhost", {}))
        self.assertTrue(server.from_here("127.0.0.1", "localhost:8095", {}))
        self.assertTrue(server.from_here("::1", "[::1]:8095", {}))

    def test_login_gives_a_key_that_skips_the_login(self):
        token = self.log_in()
        cookie = self.headers["Set-Cookie"]
        for part in ("HttpOnly", "SameSite=Lax", "Path=/", "Max-Age=7776000"):
            self.assertIn(part, cookie)
        self.assertEqual(self.ask("/api/health", cookie=token)[0], 200)
        self.assertIn("main.js", self.ask("/", cookie=token)[1])
        self.assertEqual(self.ask("/opds", cookie=token)[0], 503)  # let in; this server has no reader
        self.assertEqual(self.ask("/api/health", cookie=token[:-1] + "!")[0], 401)

    def test_not_kept_goes_with_the_browser(self):
        self.log_in(keep=False)
        self.assertNotIn("Max-Age", self.headers["Set-Cookie"])

    def test_a_used_key_is_renewed_in_the_browser_too(self):
        token = self.log_in()
        self.clock.t += 2 * 86400
        self.ask("/", cookie=token)
        self.assertIn("Max-Age=7776000", self.headers["Set-Cookie"])

    def test_wrong_password(self):
        self.acc.set_password(PW)
        for body in ({"password": "wrong words"}, {}, [], None, "x", {"password": {"a": 1}}):
            self.assertIn(self.ask("/api/login", body if body is not None else b"null")[0], (400, 401), body)
            self.assertIsNone(self.headers["Set-Cookie"])
        for _ in range(4):
            self.ask("/api/login", {"password": "wrong words"})
        self.assertEqual(self.ask("/api/login", {"password": PW}, headers={"X-Forwarded-For": "8.8.8.8"})[0], 429)

    def test_login_from_another_site_is_refused(self):
        self.acc.set_password(PW)
        self.assertEqual(self.ask("/api/login", {"password": PW}, headers={"Origin": "http://evil.example"})[0], 403)
        self.assertEqual(self.ask("/api/login", b"password=x", headers={"Content-Type": "text/plain"})[0], 403)

    def test_a_huge_or_odd_body_isnt_read(self):
        self.acc.set_password(PW)
        for p in ("/api/login", "/api/settings"):
            for n in ("999999999999", "-1", "x"):
                self.assertIn(self.ask(p, b"{}", headers={"Content-Length": n})[0], (400, 401, 413), (p, n))

    def test_a_half_sent_login_is_dropped(self):
        import socket
        with mock.patch.object(server, "LOGIN_WAIT", 0.2), socket.create_connection(("127.0.0.1", self.port), 5) as s:
            s.sendall(b"POST /api/login HTTP/1.0\r\nHost: box\r\nContent-Type: application/json\r\nContent-Length: 50\r\n\r\n{")
            try:
                self.assertEqual(s.recv(100), b"")  # hung up on, inside the 5 seconds
            except ConnectionResetError:
                pass

    def test_log_out(self):
        token = self.log_in()
        self.assertEqual(self.ask("/api/logout", {}, cookie=token)[0], 200)
        self.assertIn("Max-Age=0", self.headers["Set-Cookie"])
        self.assertEqual(self.ask("/api/health", cookie=token)[0], 401)

    def test_the_password_is_set_on_this_computer_only(self):
        token = self.log_in()
        self.assertEqual(self.ask("/api/access/password", {"password": "other made-up words"}, cookie=token)[0], 403)
        self.assertEqual(self.ask("/api/access/password", {"password": "short"}, host="localhost")[0], 400)
        self.assertEqual(self.ask("/api/access/password", {"password": "other made-up words"}, host="localhost")[0], 200)
        self.assertEqual(self.ask("/api/health", cookie=token)[0], 401)

    def test_the_list_of_devices(self):
        token = self.log_in()
        st, b = self.ask("/api/access", cookie=token)
        self.assertEqual((st, b["ready"], b["here"], len(b["keys"])), (200, True, False, 1))
        self.assertTrue(b["keys"][0]["this"])
        self.assertEqual(b["network"], ["box"])  # an address Windows made up for an unplugged card is no use to anybody
        self.assertNotIn(token, json.dumps(b))
        self.assertNotIn("hash", json.dumps(b))
        self.assertEqual(self.ask("/api/access/forget", {"id": "all"}, host="localhost")[0], 200)
        self.assertEqual(self.ask("/api/health", cookie=token)[0], 401)
        self.assertEqual(self.ask("/api/access/forget", {"id": "x"}, host="localhost")[0], 400)

    def test_log_in_by_qr_code(self):
        self.acc.set_password(PW)
        self.assertEqual(self.ask("/api/access/pair", {})[0], 401)  # only this computer or a logged-in device makes one
        st, b = self.ask("/api/access/pair", {}, host="localhost")
        self.assertEqual((st, b["minutes"]), (200, 5))
        self.assertEqual(self.ask("/api/login", {"code": "made up"})[0], 401)
        self.assertEqual(self.ask("/api/login", {"code": b["code"]})[0], 200)
        token = self.headers["Set-Cookie"].split(";")[0].split("=", 1)[1]
        self.assertEqual(self.ask("/api/health", cookie=token)[0], 200)
        self.assertEqual(self.ask("/api/login", {"code": b["code"]})[0], 401)

    def test_a_reader_apps_password_only_reads(self):
        token = self.log_in()
        st, b = self.ask("/api/access/apps", {"name": "Panels"}, cookie=token)
        self.assertEqual(st, 200)
        auth = {"Authorization": "Basic " + base64.b64encode(("anyone:" + b["password"]).encode()).decode()}
        self.assertEqual(self.ask("/opds", headers=auth)[0], 503)  # let in; this server has no reader
        for p in ("/api/health", "/api/settings", "/api/access", "/static/js/main.js"):
            self.assertEqual(self.ask(p, headers=auth)[0], 401, p)
        self.assertEqual(self.ask("/opds", {}, headers=auth)[0], 401)  # reading is GET
        self.assertNotIn("main.js", self.ask("/", headers=auth)[1])
        self.assertNotIn(b["password"], json.dumps(self.ask("/api/access", cookie=token)[1]))  # shown once
        app = next(k for k in b["keys"] if k["kind"] == "app")
        self.ask("/api/access/forget", {"id": app["id"]}, cookie=token)
        self.assertEqual(self.ask("/opds", headers=auth)[0], 401)
        for junk in ("Basic", "Basic !!!", "Basic " + base64.b64encode(b"\xff\xfe").decode(), "Bearer x"):
            self.assertEqual(self.ask("/opds", headers={"Authorization": junk})[0], 401, junk)

    def test_a_broken_database_lets_nobody_in(self):
        token = self.log_in()
        with mock.patch.object(self.acc, "device", side_effect=catalogue.CatalogueError("gone")):
            self.assertEqual(self.ask("/api/health", cookie=token)[0], 503)

    def test_no_secret_in_the_log(self):
        with self.assertLogs("mylar-airdcpp", "INFO") as lines:
            token = self.log_in()
            self.ask("/api/login", {"password": "wrong words"})
            self.ask("/api/access/apps", {"name": "Panels"}, cookie=token)
        text = "\n".join(lines.output)
        for s in (PW, "wrong words", token):
            self.assertNotIn(s, text)

    def test_open_to_the_network_without_a_login_is_refused(self):
        with self.assertRaises(ValueError):
            server.make_server(self.cfg, FakeAir("ok"), FakeRunner(), FakeDownloads(), host="0.0.0.0", port=0,
                               catalogue=self.cat, allowed_hosts=["box"])


if __name__ == "__main__":
    unittest.main()
