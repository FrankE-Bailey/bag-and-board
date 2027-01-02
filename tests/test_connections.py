"""How answers travel: one connection for many requests, files the page already has, and packed answers."""
import gzip
import http.client
import unittest

from tests import test_server


class TestConnections(unittest.TestCase):
    start, call, tearDown = test_server.TestServer.start, test_server.TestServer.call, test_server.TestServer.tearDown

    def open(self):
        c = http.client.HTTPConnection("127.0.0.1", self.srv.server_address[1], timeout=10)
        self.addCleanup(c.close)
        return c

    def ask(self, c, method, path, body=None, **headers):
        c.request(method, path, body=body, headers={k.replace("_", "-"): v for k, v in headers.items()})
        r = c.getresponse()
        return r, r.read()

    def test_one_connection_carries_many_requests(self):
        self.start()
        c = self.open()
        self.ask(c, "GET", "/api/shelf")
        sock = c.sock
        self.assertIsNotNone(sock)
        for path in ("/api/series/A/gallery", "/static/app.css", "/api/nope", "/"):
            self.ask(c, "GET", path)
            self.assertIs(c.sock, sock, path)
        r, _ = self.ask(c, "POST", "/api/queue/sweep", b"{}", Content_Type="application/json")
        self.assertEqual(r.status, 200)
        self.assertIs(c.sock, sock)

    def test_a_refused_post_ends_the_connection(self):
        """Its body was never read: left there, it would be taken for the next request."""
        self.start()
        r, _ = self.ask(self.open(), "POST", "/api/settings", b'{"a": 1}', Content_Type="text/plain")
        self.assertEqual((r.status, r.getheader("Connection")), (403, "close"))

    def test_a_get_with_a_body_ends_the_connection(self):
        self.start()
        for h in ({"Content_Length": "3"}, {"Transfer_Encoding": "chunked"}):
            r, _ = self.ask(self.open(), "GET", "/api/shelf", **h)
            self.assertEqual((r.status, r.getheader("Connection")), (200, "close"), h)

    def test_a_page_file_isnt_sent_twice(self):
        self.start()
        c = self.open()
        r, data = self.ask(c, "GET", "/static/app.css")
        self.assertEqual(r.getheader("Cache-Control"), "no-cache")  # kept, but asked about every time
        again, none = self.ask(c, "GET", "/static/app.css", If_None_Match=r.getheader("ETag"))
        self.assertEqual((again.status, none), (304, b""))
        other, full = self.ask(c, "GET", "/static/app.css", If_None_Match='W/"old"')
        self.assertEqual((other.status, full), (200, data))

    def test_the_page_itself_is_never_kept(self):
        self.start()
        r, _ = self.ask(self.open(), "GET", "/", If_None_Match="*")
        self.assertEqual((r.status, r.getheader("Cache-Control"), r.getheader("ETag")), (200, "no-store", None))

    def test_answers_to_other_devices_are_packed(self):
        import server
        self.start()
        plain = self.ask(self.open(), "GET", "/static/app.css", Accept_Encoding="gzip")[0]
        self.assertIsNone(plain.getheader("Content-Encoding"))  # this computer: packing is only work
        was, server.same_computer = server.same_computer, lambda peer: False
        self.addCleanup(setattr, server, "same_computer", was)
        r, data = self.ask(self.open(), "GET", "/static/app.css", Accept_Encoding="gzip, br")
        self.assertEqual((r.getheader("Content-Encoding"), r.getheader("Vary")), ("gzip", "Accept-Encoding"))
        self.assertEqual(gzip.decompress(data), self.ask(self.open(), "GET", "/static/app.css")[1])


if __name__ == "__main__":
    unittest.main()
