import base64
import json
import unittest
import urllib.parse

from activity import Activity
import filetypes
from sources import SourceError
from tests.test_search_job import Clock

import easynews
from easynews import EasynewsSource


def item(h, name, ext=".cbz", size=1000, **kw):
    d = {"0": h, "2": ext, "10": name, "rawSize": size, "passwd": False, "virus": False}
    d.update(kw)
    return d


def reply(items, farm="dl-farm", port="443", sid=None):
    d = {"dlFarm": farm, "dlPort": port, "data": items}
    if sid is not None:
        d["sid"] = sid
    return json.dumps(d).encode()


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
        filetypes.use(lambda: {"pdf": False})
        self.addCleanup(filetypes.use, None)
        src.search("Batman 402", 200, lambda: False)
        url, headers = http.calls[0]
        self.assertTrue(url.startswith(easynews.SEARCH_URL + "?"))
        q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))
        self.assertEqual({k: q.get(k) for k in ("gps", "fex", "pby", "pno", "s1", "s1d", "spamf", "st", "sb")},
                         {"gps": "Batman 402", "fex": "cbr,cbz", "pby": "250", "pno": "1", "s1": "dsize",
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
        self.assertEqual(h.link, "https://members.easynews.com/dl/farm7/8080/abc123.cbz/"
                                 + urllib.parse.quote("Batman 402 (1986) (digital).cbz"))

    def test_what_cant_be_opened_is_left_out(self):
        filetypes.use(lambda: {"pdf": False})
        self.addCleanup(filetypes.use, None)
        rows = [dict(item("h%d" % n, "Batman 402"), **{"2": ext}) for n, ext in enumerate((".cbz", ".pdf", ".CB7", ".cbr"))]
        src, _, _, _ = make([(200, {}, reply(rows))])
        self.assertEqual([h.name for h in src.search("Batman 402", 200, lambda: False).hits], ["Batman 402.cbz", "Batman 402.cbr"])

    def test_links_are_signed_like_the_site(self):
        # the site's own links (checked 2026-12-25): /dl/farm/port/hash.ext/name?sid=<reply sid>:<n>&sig=<item sig>
        src, _, _, _ = make([(200, {}, reply([item("aa1", "One", sig="s|1"), item("bb2", "Two", sig="s+2")],
                                             farm="fra", port="448", sid="f00d"))])
        one, two = src.search("x", 200, lambda: False).hits
        self.assertEqual(one.link, "https://members.easynews.com/dl/fra/448/aa1.cbz/One.cbz?sid=f00d%3A0&sig=s%7C1")
        self.assertEqual(two.link, "https://members.easynews.com/dl/fra/448/bb2.cbz/Two.cbz?sid=f00d%3A1&sig=s%2B2")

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

    def test_unreachable_pauses_easynews(self):
        src, http, clock, _ = make([OSError("timed out"), (200, {}, reply([]))])
        with self.assertRaises(SourceError):
            src.search("A", 200, lambda: False)
        with self.assertRaises(SourceError) as e:
            src.search("B", 200, lambda: False)
        self.assertEqual(e.exception.kind, "unreachable")
        self.assertEqual(len(http.calls), 1)  # not asked again while paused
        clock.t += easynews.UNREACHABLE_PAUSE + 1
        src.search("C", 200, lambda: False)
        self.assertEqual(len(http.calls), 2)

    def test_ok_after_a_good_answer(self):
        src, _, _, _ = make([(200, {}, reply([]))])
        src.search("A", 200, lambda: False)
        self.assertEqual(src.status(), "ok")


if __name__ == "__main__":
    unittest.main()


import http.server  # noqa: E402
import os  # noqa: E402
import tempfile  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402

from sources import Hit, folder_key  # noqa: E402

BODY = bytes(range(256)) * (3 * 4096)  # 3 MB
AUTH = "Basic " + base64.b64encode(b"frank:s3cret-pw").decode()


class Server:
    def __init__(self):
        self.mode, self.requests, self.active, self.most = "ok", [], 0, 0
        self.gate = threading.Event()
        self.gate.set()
        self.lock = threading.Lock()
        owner = self

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                with owner.lock:
                    owner.requests.append(dict(path=self.path, range=self.headers.get("Range")))
                    n = len(owner.requests)
                    owner.active += 1
                    owner.most = max(owner.most, owner.active)
                try:
                    owner.gate.wait(10)
                    if self.headers.get("Authorization") != AUTH or owner.mode == "401":
                        self.send_response(401)
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                        return
                    if owner.mode == "500":
                        self.send_response(500)
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                        return
                    start = 0
                    rng = self.headers.get("Range")
                    if rng:
                        start = int(rng.split("=")[1].split("-")[0])
                    part = BODY[start:]
                    self.send_response(206 if rng else 200)
                    if rng:
                        self.send_header("Content-Range", "bytes %d-%d/%d" % (start, len(BODY) - 1, len(BODY)))
                    self.send_header("Content-Length", str(len(part)))
                    self.end_headers()
                    if owner.mode == "drop" and n == 1:
                        self.wfile.write(part[:1 << 20])
                        self.wfile.flush()
                        self.close_connection = True
                        return
                    self.wfile.write(part)
                finally:
                    with owner.lock:
                        owner.active -= 1

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = "http://127.0.0.1:%d" % self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.gate.set()
        self.httpd.shutdown()
        self.httpd.server_close()


class TestEasynewsDownloads(unittest.TestCase):
    def setUp(self):
        self.server = Server()
        self.tmp = tempfile.TemporaryDirectory()
        self.src, _, _, _ = make([(200, {}, reply([]))])

    def tearDown(self):
        self.server.close()
        self.tmp.cleanup()

    def folder(self, name="i1"):
        d = os.path.join(self.tmp.name, name)
        os.makedirs(d, exist_ok=True)
        return d

    def hit(self, name="A 001 (2001).cbz", h="h1"):
        return Hit("easynews", h, name, len(BODY), key=h, link="%s/farm/443/%s.cbz/%s" % (self.server.url, h, urllib.parse.quote(name)))

    def wait(self, folder, timeout=15):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            p = self.src.progress().get(folder_key(folder))
            if p and p.state in ("finished", "failed"):
                return p
            time.sleep(0.02)
        self.fail("download never finished: %s" % self.src.progress())

    def test_download_writes_part_then_renames(self):
        d = self.folder()
        self.src.download(self.hit(), d + os.sep)
        p = self.wait(d)
        self.assertEqual((p.state, p.progress), ("finished", 1.0))
        self.assertEqual(os.listdir(d), ["A 001 (2001).cbz"])
        with open(os.path.join(d, "A 001 (2001).cbz"), "rb") as f:
            self.assertEqual(f.read(), BODY)

    def test_resume_after_drop(self):
        self.server.mode = "drop"
        d = self.folder()
        self.src.download(self.hit(), d)
        self.assertEqual(self.wait(d).state, "finished")
        self.assertEqual([r["range"] for r in self.server.requests], [None, "bytes=1048576-"])
        with open(os.path.join(d, "A 001 (2001).cbz"), "rb") as f:
            self.assertEqual(f.read(), BODY)

    def test_part_from_earlier_run_resumes(self):
        d = self.folder()
        with open(os.path.join(d, "A 001 (2001).cbz.part"), "wb") as f:
            f.write(BODY[:2 << 20])
        self.src.download(self.hit(), d)
        self.assertEqual(self.wait(d).state, "finished")
        self.assertEqual([r["range"] for r in self.server.requests], ["bytes=2097152-"])
        with open(os.path.join(d, "A 001 (2001).cbz"), "rb") as f:
            self.assertEqual(f.read(), BODY)

    def test_existing_file_is_not_overwritten(self):
        d = self.folder()
        with open(os.path.join(d, "A 001 (2001).cbz"), "wb") as f:
            f.write(b"mine")
        self.src.download(self.hit(), d)
        p = self.wait(d)
        self.assertEqual(p.state, "failed")
        self.assertIn("already in the staging folder", p.error)
        with open(os.path.join(d, "A 001 (2001).cbz"), "rb") as f:
            self.assertEqual(f.read(), b"mine")
        self.assertEqual(self.server.requests, [])

    def test_filename_cannot_escape_folder(self):
        d = self.folder("deep")
        self.src.download(self.hit(name="..\\..\\evil.cbz"), d)
        self.assertEqual(self.wait(d).state, "finished")
        self.assertEqual(os.listdir(d), ["_.._evil.cbz"])
        self.assertEqual(sorted(os.listdir(self.tmp.name)), ["deep"])

    def test_gives_up_after_retries(self):
        self.server.mode = "500"
        d = self.folder()
        self.src.download(self.hit(), d)
        p = self.wait(d)
        self.assertEqual(p.state, "failed")
        self.assertIn("HTTP 500", p.error)
        self.assertEqual(len(self.server.requests), easynews.RETRIES)

    def test_401_fails_without_retrying(self):
        self.server.mode = "401"
        d = self.folder()
        self.src.download(self.hit(), d)
        p = self.wait(d)
        self.assertEqual(p.state, "failed")
        self.assertNotIn("s3cret", p.error)
        self.assertEqual(len(self.server.requests), 1)

    def test_forget_stops_one_under_way_and_one_waiting(self):
        self.server.gate.clear()
        folders = [self.folder("i%d" % n) for n in range(4)]
        for n, d in enumerate(folders):
            self.src.download(self.hit(h="h%d" % n), d)
        end = time.monotonic() + 5
        while self.server.active < 2 and time.monotonic() < end:
            time.sleep(0.02)
        self.src.forget(folders[2] + os.sep)  # waiting: its turn never comes
        stop = threading.Thread(target=self.src.forget, args=(folders[0],))  # under way: waits for it to let go
        stop.start()
        time.sleep(0.1)
        self.server.gate.set()
        stop.join(5)
        self.assertFalse(stop.is_alive())
        for d in (folders[1], folders[3]):
            self.assertEqual(self.wait(d).state, "finished")
        self.assertEqual(sorted(self.src.progress()), sorted(folder_key(f) for f in (folders[1], folders[3])))
        for d in (folders[0], folders[2]):
            self.assertEqual(os.listdir(d) if os.path.isdir(d) else [], [])
        self.assertFalse([r for r in self.server.requests if "/h2.cbz" in r["path"]])
        self.assertFalse(self.src.busy())
        self.src.download(self.hit(), self.folder("i0"))  # and the same folder can be used again
        self.assertEqual(self.wait(folders[0]).state, "finished")

    def test_two_at_a_time(self):
        self.server.gate.clear()
        folders = [self.folder("i%d" % n) for n in range(3)]
        for n, d in enumerate(folders):
            self.src.download(self.hit(h="h%d" % n), d)
        end = time.monotonic() + 5
        while self.server.active < 2 and time.monotonic() < end:
            time.sleep(0.02)
        time.sleep(0.3)
        self.assertEqual(self.server.active, 2)
        self.assertEqual(self.src.progress()[folder_key(folders[2])].state, "queued")
        self.assertTrue(self.src.busy())
        self.server.gate.set()
        for d in folders:
            self.assertEqual(self.wait(d).state, "finished")
        self.assertFalse(self.src.busy())
        self.assertEqual(self.server.most, 2)
