import unittest

from mylar_api import MylarApi, MylarApiError
from tests.fakes import FakeHttp, unused_port_url


class TestMylarApi(unittest.TestCase):
    def tearDown(self):
        if getattr(self, "fake", None):
            self.fake.close()

    def test_force_process_params(self):
        self.fake = FakeHttp(lambda m, p, q, b: (200, "Successfully submitted request for post-processing"))
        api = MylarApi(self.fake.url, "KEY")
        folder = r"q:\Media\mylar_airdc\12345" + "\\"
        out = api.force_process(folder, "Terra Obscura 003 (2003).cbr", "12345", "999")
        self.assertIn("Successfully", out)
        r = self.fake.requests[-1]
        self.assertEqual(r["path"], "/api")
        self.assertEqual(r["query"], {"apikey": "KEY", "cmd": "forceProcess", "nzb_name": "Terra Obscura 003 (2003).cbr",
                                      "nzb_folder": folder, "issueid": "12345", "comicid": "999"})

    def test_ping_down(self):
        self.assertFalse(MylarApi(unused_port_url(), "KEY", timeout=2).ping())

    def test_ping_up(self):
        self.fake = FakeHttp(lambda m, p, q, b: (200, {"success": True, "data": {"current_version": "x"}}))
        self.assertTrue(MylarApi(self.fake.url, "KEY").ping())
        self.assertEqual(self.fake.requests[-1]["query"]["cmd"], "getVersion")

    def test_failure_body_raises(self):
        self.fake = FakeHttp(lambda m, p, q, b: (200, {"success": False, "error": {"message": "x"}}))
        with self.assertRaises(MylarApiError) as cm:
            MylarApi(self.fake.url, "KEY").force_process("f", "n", "1", "2")
        self.assertFalse(cm.exception.unreachable)

    def test_connection_failure_raises(self):
        with self.assertRaises(MylarApiError) as cm:
            MylarApi(unused_port_url(), "KEY", timeout=2).force_process("f", "n", "1", "2")
        self.assertTrue(cm.exception.unreachable)

    def test_add_comic_ok_and_refused(self):
        self.fake = FakeHttp(lambda m, p, q, b: (200, {"success": True, "data": "Successfully queued up adding id: 17993"}))
        self.assertIn("17993", MylarApi(self.fake.url, "KEY").add_comic("17993"))
        self.assertEqual(self.fake.requests[-1]["query"], {"apikey": "KEY", "cmd": "addComic", "id": "17993"})
        self.fake.close()
        for reply in ({"success": False, "error": {"message": "no such id"}}, "<html>Mylar</html>", {"data": "x"}):
            self.fake = FakeHttp(lambda m, p, q, b, r=reply: (200, r))
            with self.assertRaises(MylarApiError):
                MylarApi(self.fake.url, "KEY").add_comic("1")
            self.fake.close()
        self.fake = None


if __name__ == "__main__":
    unittest.main()
