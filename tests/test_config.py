import os
import tempfile
import unittest

import config

BASE = "[mylar]\ndb = X:\\mylar.db\n[airdcpp]\nurl = http://127.0.0.1:5600\n"


class TestConfigCatalogue(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def load(self, tool, mylar):
        ti, mi = os.path.join(self.tmp.name, "config.ini"), os.path.join(self.tmp.name, "mylar.ini")
        with open(ti, "w", encoding="utf-8") as f:
            f.write(BASE + tool)
        with open(mi, "w", encoding="utf-8") as f:
            f.write(mylar)
        return config.load(ti, mi)

    def test_comicvine_key_from_tool_ini(self):
        cfg = self.load("[comicvine]\napi_key = TOOLKEY\n", "comicvine_api = MYLARKEY\n")
        self.assertEqual(cfg.comicvine_key, "TOOLKEY")

    def test_comicvine_key_falls_back_to_mylar(self):
        self.assertEqual(self.load("", "comicvine_api = MYLARKEY\n").comicvine_key, "MYLARKEY")
        self.assertEqual(self.load("[comicvine]\napi_key =\n", "comicvine_api = MYLARKEY\n").comicvine_key, "MYLARKEY")

    def test_library_roots(self):
        self.assertEqual(self.load("[library]\nroots = Q:\\A ; R:\\B ;\n", "").library_roots, ("Q:\\A", "R:\\B"))

    def test_library_roots_default(self):
        self.assertEqual(self.load("", "").library_roots, ())

    def test_mylar_indexers_without_keys(self):
        mi = os.path.join(self.tmp.name, "mylar.ini")
        with open(mi, "w", encoding="utf-8") as f:
            f.write("[Newznab]\nnewznab = True\nextra_newznabs = AltHub, https://api.althub.co.za, 0, "
                    "KEYAAAAAAAAAAAAAAAAAAAAAAAAAAAAA, someuser, 1, 5, NZBSU, https://api.nzb.su, 0, "
                    "KEYBBBBBBBBBBBBBBBBBBBBBBBBBBBBB, someuser, 0, 1\n")
        got = config.mylar_indexers(mi)
        self.assertEqual(got, [{"name": "AltHub", "url": "https://api.althub.co.za", "enabled": True},
                               {"name": "NZBSU", "url": "https://api.nzb.su", "enabled": False}])
        self.assertNotIn("KEY", repr(got))
        self.assertNotIn("someuser", repr(got))
        self.assertEqual(config.mylar_indexers(os.path.join(self.tmp.name, "missing.ini")), [])

    def test_no_comicvine_key(self):
        self.assertEqual(self.load("", "").comicvine_key, "")

    def test_app_db_default_and_override(self):
        self.assertTrue(self.load("", "").app_db.endswith(os.path.join("data", "app.db")))
        self.assertEqual(self.load("[app]\napp_db = X:\\a.db\n", "").app_db, "X:\\a.db")

    def test_old_style_construction_still_works(self):
        c = config.Config(port=0, mylar_db="x", mylar_base="http://x", mylar_api_key="k", annuals_on=True,
                          airdc_url="u", airdc_user="", airdc_pass="", staging_dir="s", search_gap=1, collect_wait=1)
        self.assertEqual(c.comicvine_key, "")


if __name__ == "__main__":
    unittest.main()
