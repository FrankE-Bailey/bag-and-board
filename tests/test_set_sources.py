import os
import tempfile
import unittest

from tools import set_sources


INI = ("[SABnzbd]\nsab_host = http://localhost:8085\nsab_apikey = SABKEY123\nsab_category = comic-related\n"
       "[Newznab]\nextra_newznabs = AltHub, https://api.althub.co.za, 0, ALTKEY456, someuser, 1, 5, "
       "NZBSU, https://api.nzb.su, 0, NZBKEY789, someuser, 0, 1\n")


class TestSetSources(unittest.TestCase):
    def test_mylar_secrets(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "config.ini")
            with open(p, "w", encoding="utf-8") as f:
                f.write(INI)
            got = set_sources.mylar_secrets(p)
        self.assertEqual(got["indexers"], [{"name": "AltHub", "url": "https://api.althub.co.za", "key": "ALTKEY456", "enabled": True},
                                           {"name": "NZBSU", "url": "https://api.nzb.su", "key": "NZBKEY789", "enabled": False}])
        self.assertEqual((got["sab_url"], got["sab_key"]), ("http://localhost:8085", "SABKEY123"))

    def test_missing_ini_gives_nothing(self):
        self.assertEqual(set_sources.mylar_secrets("Z:/nope/config.ini"), {"indexers": [], "sab_url": "", "sab_key": ""})

    def test_body_never_uses_mylars_category(self):
        body = set_sources.build_body("frank", "pw", [{"name": "AltHub", "url": "https://a", "key": "k", "enabled": True}],
                                      "http://localhost:8085", "s", "comic-related")
        self.assertEqual(body["usenet"]["sab"]["category"], set_sources.DEFAULT_CATEGORY)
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
