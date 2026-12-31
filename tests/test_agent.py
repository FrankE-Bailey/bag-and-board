import glob
import http.server
import os
import threading
import unittest

import agent
import airdcpp
import comicvine
import covers
import easynews
import getcomics
import newznab
import notify
import sabnzbd
import torrents

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class Echo(http.server.BaseHTTPRequestHandler):
    names = []

    def do_GET(self):
        Echo.names.append(self.headers.get("User-Agent"))
        if self.command == "POST":
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self.send_response(200)
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"{}")

    do_POST = do_GET

    def log_message(self, *a):
        pass


class TestOneName(unittest.TestCase):
    """Every service is told plainly which program is asking."""

    def test_the_name(self):
        self.assertEqual(agent.NAME, "BagAndBoard/1.0")
        self.assertEqual(agent.request("http://x/", headers={"User-Agent": "Mozilla/5.0"}).get_header("User-agent"),
                         agent.NAME)

    def test_every_part_of_the_app_gives_it(self):
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Echo)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        u = "http://127.0.0.1:%d/" % srv.server_port
        for ask in (lambda: easynews._urllib_http(u, {}), lambda: sabnzbd._urllib_http(u, {}),
                    lambda: torrents._urllib_http("GET", u, {}, None), lambda: notify._post(u, b"x", {}),
                    lambda: getcomics._urllib_http("GET", u, {}), lambda: getcomics._urllib_open(u, {}).close(),
                    lambda: airdcpp.AirDC(u.rstrip("/"), "", "")._send("GET", "/", None, False)):
            Echo.names.clear()
            ask()
            self.assertEqual(Echo.names, [agent.NAME])

    def test_no_request_is_made_without_it(self):
        for path in glob.glob(os.path.join(HERE, "*.py")):
            with open(path, encoding="utf-8") as f:
                text = f.read().replace('self.headers.get("User-Agent")', "")  # the server reading what a visiting device calls itself
            if os.path.basename(path) != "agent.py":
                for bad in ("urllib.request.Request(", "Mozilla/", "User-Agent"):
                    self.assertNotIn(bad, text, os.path.basename(path))


if __name__ == "__main__":
    unittest.main()
