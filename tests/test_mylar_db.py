import os
import tempfile
import unittest

import config
import mylar_db
from tests.fakes import make_fixture_db

TODAY = "2026-11-30"


class TestMylarDb(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self.tmp.name, "mylar.db")
        make_fixture_db(self.db)

    def tearDown(self):
        self.tmp.cleanup()

    def test_list_series_wanted(self):
        rows = mylar_db.list_series(self.db, "wanted", True, TODAY)
        self.assertEqual([r["comic_id"] for r in rows], ["A"])
        self.assertEqual(rows[0]["wanted"], 2)
        self.assertEqual(set(rows[0]), {"comic_id", "name", "year", "publisher", "have", "total", "missing", "wanted"})

    def test_list_series_all(self):
        rows = mylar_db.list_series(self.db, "all", True, TODAY)
        self.assertEqual([r["comic_id"] for r in rows], ["A"])
        self.assertEqual(rows[0]["missing"], 4)

    def test_annuals_off(self):
        rows = mylar_db.list_series(self.db, "all", False, TODAY)
        self.assertEqual(rows[0]["missing"], 3)
        self.assertEqual(rows[0]["wanted"], 1)

    def test_missing_issues_order_and_fields(self):
        iss = mylar_db.missing_issues(self.db, "A", "all", True, TODAY)
        self.assertEqual([i["number"] for i in iss], ["2", "3", "6", "1"])
        self.assertTrue(iss[-1]["annual"])
        self.assertEqual(iss[-1]["series"], "Series A Annual")
        self.assertEqual(iss[0]["year"], 2020)
        self.assertEqual(iss[0]["series"], "Series A")
        self.assertEqual(iss[0]["issue_id"], "a2")
        self.assertEqual(iss[0]["comic_id"], "A")
        wanted = mylar_db.missing_issues(self.db, "A", "wanted", True, TODAY)
        self.assertEqual([i["issue_id"] for i in wanted], ["a2", "aa1"])

    def test_series_volume(self):
        # Mylar records "v2", "v3"... for later runs and nothing for a first run
        c = __import__("sqlite3").connect(self.db)
        c.executescript("""
        alter table comics add column ComicVersion text;
        insert into comics (ComicID, ComicName, ComicYear, ComicVersion) values
          ('S39','Superman','1939',null), ('B40','Batman','1940',null), ('B16','Batman','2016','v3'),
          ('B25','Batman','2025',null), ('W','Wolf','2020','None');
        insert into issues values ('s1','S39','Superman','206',206000,'Wanted',null,'1968-06-01','1968-06-01');
        """)
        c.commit()
        c.close()
        vol = lambda cid: mylar_db.series_volume(self.db, cid)
        self.assertEqual(vol("S39"), 1)  # no older Superman: the first run
        self.assertEqual(vol("B40"), 1)
        self.assertEqual(vol("B16"), 3)
        self.assertIsNone(vol("B25"))  # newer than another Batman and no volume recorded: unknown
        self.assertEqual(vol("W"), 1)
        iss = mylar_db.missing_issues(self.db, "S39", "all", True, TODAY)
        self.assertEqual([i["volume"] for i in iss], [1])

    def test_wanted_issue_with_stale_location_is_missing(self):
        # setting a wrongly filed issue back to Wanted leaves Mylar's old file name on it
        c = __import__("sqlite3").connect(self.db)
        c.execute("update issues set Status='Wanted', Location='Series A 001 (2025).cbz' where IssueID='a1'")
        c.commit()
        c.close()
        wanted = mylar_db.missing_issues(self.db, "A", "wanted", True, TODAY)
        self.assertIn("a1", [i["issue_id"] for i in wanted])

    def test_series_volume_without_version_column(self):
        self.assertEqual(mylar_db.series_volume(self.db, "A"), 1)
        self.assertEqual(mylar_db.missing_issues(self.db, "A", "all", True, TODAY)[0]["volume"], 1)

    def test_locked_db_raises(self):
        with self.assertRaises(mylar_db.MylarDbError):
            mylar_db.list_series(os.path.join(self.tmp.name, "nope.db"), "all", True, TODAY)

    def test_downloaded_issues(self):
        by = {i["issue_id"]: i for i in mylar_db.downloaded_issues(self.db, None, True)}
        self.assertEqual(set(by), {"a1", "b1", "b2"})
        self.assertEqual(by["b1"]["path"], os.path.join("q:\\B", "b1.cbz"))
        self.assertIsNone(by["a1"]["path"])  # Mylar has no folder for series A
        self.assertEqual((by["b2"]["series"], by["b2"]["number"], by["b2"]["year"], by["b2"]["annual"]),
                         ("Series B", "2", 2019, False))
        one = mylar_db.downloaded_issues(self.db, "B", True)
        self.assertEqual([i["issue_id"] for i in one], ["b1", "b2"])
        self.assertEqual(one[0]["volume"], 1)

    def test_comics_info(self):
        info = mylar_db.comics_info(self.db)
        self.assertEqual(info["B"], dict(comic_id="B", name="Series B", year="2019", publisher="Pub B", have=2, total=2))

    def test_comic_for_issue(self):
        self.assertEqual(mylar_db.comic_for_issue(self.db, "a3"), "A")
        self.assertEqual(mylar_db.comic_for_issue(self.db, "aa1"), "A")
        self.assertIsNone(mylar_db.comic_for_issue(self.db, "zzz"))

    def test_comic_location(self):
        self.assertIsNone(mylar_db.comic_location(self.db, "A"))
        self.assertEqual(mylar_db.comic_location(self.db, "B"), "q:\B")
        self.assertIsNone(mylar_db.comic_location(self.db, "zzz"))

    def test_issue_status(self):
        self.assertEqual(mylar_db.issue_status(self.db, "a2"), "Wanted")
        self.assertEqual(mylar_db.issue_status(self.db, "b1"), "Downloaded")
        self.assertEqual(mylar_db.issue_status(self.db, "aa1"), "Wanted")  # annuals too
        self.assertIsNone(mylar_db.issue_status(self.db, "zzz"))

    def test_config_load(self):
        mi = os.path.join(self.tmp.name, "mylar.ini")
        ti = os.path.join(self.tmp.name, "tool.ini")
        with open(mi, "w") as f:
            f.write("[General]\nhttp_host = 192.168.1.9\nhttp_port = 8090\n[API]\napi_key = KEY\n[Annuals]\nannuals_on = True\n")
        with open(ti, "w") as f:
            f.write("[app]\nport = 8095\n[airdcpp]\nurl = http://127.0.0.1:5600\nuser = u\npassword = p\n"
                    "[mylar]\nconfig_ini = %s\ndb = %s\n" % (mi, self.db))
        c = config.load(ti, None)
        self.assertEqual(c.mylar_base, "http://192.168.1.9:8090")
        self.assertEqual(c.mylar_api_key, "KEY")
        self.assertTrue(c.annuals_on)
        self.assertEqual((c.port, c.airdc_user, c.airdc_pass, c.mylar_db), (8095, "u", "p", self.db))
        self.assertEqual(c.staging_dir, r"q:\Media\mylar_airdc")
        self.assertEqual((c.search_gap, c.collect_wait), (10.0, 5.0))
        self.assertEqual(c.scoring, {"digital": 10, "empire": 10, "largest": 10})  # defaults without [scoring]
        with open(ti, "a") as f:
            f.write("[scoring]\ndigital = 3\nlargest = 0\n")
        self.assertEqual(config.load(ti, None).scoring, {"digital": 3, "empire": 10, "largest": 0})


if __name__ == "__main__":
    unittest.main()
