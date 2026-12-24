import os
import tempfile
import unittest

from tools import set_sources


class TestSetSources(unittest.TestCase):
    def test_body(self):
        body = set_sources.build_body("frank", "pw", [{"name": "AltHub", "url": "https://a", "key": "k", "enabled": True}],
                                      "http://localhost:8085", "s", "comic-related")
        self.assertEqual(body["usenet"]["sab"]["category"], "comic-related")  # any category now: Mylar is gone
        self.assertEqual(set_sources.build_body("frank", "pw", [{"name": "A", "url": "https://a", "key": "k", "enabled": True}],
                                                "http://localhost:8085", "s", " ")["usenet"]["sab"]["category"],
                         set_sources.DEFAULT_CATEGORY)
        self.assertTrue(body["easynews"]["enabled"] and body["usenet"]["enabled"])
        self.assertEqual(set_sources.build_body("", "", [], "", "", ""), {})  # skipped sources keep what's saved

    def test_indexer_from_key_file(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "key.txt")
            with open(p, "w", encoding="utf-8") as f:
                f.write("\ufeff  KEY123abc \r\n")
            got = set_sources.indexer_from_file("nzb.life", "https://api.nzb.life", p)
            self.assertEqual(got, {"name": "nzb.life", "url": "https://api.nzb.life", "key": "KEY123abc", "enabled": True})
            open(p, "w").close()
            with self.assertRaises(SystemExit):
                set_sources.indexer_from_file("nzb.life", "https://api.nzb.life", p)


if __name__ == "__main__":
    unittest.main()
