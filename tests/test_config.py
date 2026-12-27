import os
import tempfile
import unittest

import config

BASE = "[airdcpp]\nurl = http://127.0.0.1:5600\n"


class TestConfig(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def load(self, tool):
        ti = os.path.join(self.tmp.name, "config.ini")
        with open(ti, "w", encoding="utf-8") as f:
            f.write(BASE + tool)
        return config.load(ti)

    def test_comicvine_key_from_config_ini(self):
        cfg = self.load("[comicvine]\napi_key = TOOLKEY\n")
        self.assertEqual((cfg.comicvine_key, cfg.comicvine_from), ("TOOLKEY", "app"))

    def test_staging(self):
        self.assertEqual(self.load("").staging_dir, os.path.join(config.HERE, "data", "staging"))
        self.assertEqual(self.load("[app]\nstaging_dir = ~/s\n").staging_dir, os.path.expanduser("~/s"))
        self.assertEqual(self.load("").airdc_staging, "")
        self.assertEqual(self.load("staging_dir = D:\\s\n").airdc_staging, "D:\\s")

    def test_no_comicvine_key(self):
        cfg = self.load("[comicvine]\napi_key =\n")
        self.assertEqual((cfg.comicvine_key, cfg.comicvine_from), ("", ""))

    def test_mylar_config_is_never_read(self):
        # an old [mylar] section pointing at a Mylar config.ini with a key in it borrows nothing
        mi = os.path.join(self.tmp.name, "mylar.ini")
        with open(mi, "w", encoding="utf-8") as f:
            f.write("comicvine_api = MYLARKEY\nannuals_on = True\n")
        cfg = self.load("[mylar]\nconfig_ini = %s\ndb = X:\\mylar.db\n" % mi)
        self.assertEqual((cfg.comicvine_key, cfg.comicvine_from, cfg.annuals_on), ("", "", False))
        self.assertFalse(any("mylar" in f for f in config.Config.__dataclass_fields__))

    def test_listen_setting(self):
        self.assertFalse(self.load("").listen_network)
        self.assertTrue(self.load("[app]\nlisten = network\n").listen_network)
        self.assertFalse(self.load("[app]\nlisten = local\n").listen_network)

    def test_annuals_setting(self):
        self.assertTrue(self.load("[app]\nannuals_on = true\n").annuals_on)
        self.assertFalse(self.load("[app]\nannuals_on = false\n").annuals_on)
        self.assertFalse(self.load("").annuals_on)

    def test_library_roots(self):
        self.assertEqual(self.load("[library]\nroots = Q:\\A ; R:\\B ;\n").library_roots, ("Q:\\A", "R:\\B"))
        self.assertEqual(self.load("").library_roots, ())

    def test_app_db_default_and_override(self):
        self.assertTrue(self.load("").app_db.endswith(os.path.join("data", "app.db")))
        self.assertEqual(self.load("[app]\napp_db = X:\\a.db\n").app_db, "X:\\a.db")


if __name__ == "__main__":
    unittest.main()
