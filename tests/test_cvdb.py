import os
import tempfile
import unittest

import catalogue
import cvdb
import store


class CvdbCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "app.db")
        catalogue.Catalogue(self.path)  # creates and migrates the database
        self.db = cvdb.CvStore(self.path)

    def tearDown(self):
        self.tmp.cleanup()

    def series(self, *rows):
        c = store.open_db(self.path)
        with c:
            c.executemany("insert into series (comic_id, name, year) values (?, ?, ?)", rows)
        c.close()

    def sql(self, q, *args):
        c = store.open_db(self.path)
        try:
            return c.execute(q, args).fetchall()
        finally:
            c.close()

    def entity(self, kind, eid, name, fetched=None, count=0):
        c = store.open_db(self.path)
        with c:
            c.execute("insert into cv_entity (kind, entity_id, name, fetched_at, issue_count) values (?, ?, ?, ?, ?)",
                      (kind, eid, name, fetched, count))
        c.close()


class TestSaveVolumeCredits(CvdbCase):
    def test_save_replaces_volume_rows(self):
        self.db.save_volume_credits("796", {"person": [{"entity_id": "1", "name": "Batman", "count": 3}]}, 10.0)
        self.db.save_volume_credits("796", {"person": [{"entity_id": "2", "name": "Robin", "count": 1}]}, 20.0)
        rows = self.sql("select entity_id, count from cv_volume_credit where volume_id = '796'")
        self.assertEqual(rows, [("2", 1)])
        self.assertEqual(self.db.volume_fetches()["796"], (20.0, None))

    def test_other_volumes_untouched(self):
        self.db.save_volume_credits("1", {"person": [{"entity_id": "9", "name": "X", "count": 5}]}, 1.0)
        self.db.save_volume_credits("2", {"person": []}, 2.0)
        self.assertEqual(self.sql("select volume_id from cv_volume_credit"), [("1",)])

    def test_names_never_overwrite_fetched(self):
        self.entity("person", "7", "Stan Lee", fetched=5.0)
        self.entity("person", "8", "Old Name", fetched=None)
        self.db.save_volume_credits("1", {"person": [{"entity_id": "7", "name": "Stanley", "count": 1},
                                                     {"entity_id": "8", "name": "New Name", "count": 1},
                                                     {"entity_id": "9", "name": "Fresh", "count": 1}]}, 1.0)
        got = dict(self.sql("select entity_id, name from cv_entity"))
        self.assertEqual(got, {"7": "Stan Lee", "8": "New Name", "9": "Fresh"})
        self.assertEqual(self.sql("select fetched_at from cv_entity where entity_id = '9'"), [(None,)])

    def test_duplicate_entity_in_one_reply_stored_once(self):
        credits = {"person": [{"entity_id": "5", "name": "Dup", "count": 2},
                              {"entity_id": "5", "name": "Dup", "count": 2}]}
        self.db.save_volume_credits("1", credits, 1.0)
        self.assertEqual(self.sql("select entity_id, count from cv_volume_credit"), [("5", 2)])
        self.assertEqual(self.sql("select kind, entity_id, name from cv_entity"), [("person", "5", "Dup")])

    def test_failure_clears_nothing_and_records_message(self):
        self.db.save_volume_credits("1", {"person": [{"entity_id": "5", "name": "A", "count": 2}]}, 1.0)
        self.db.volume_failed("1", 50.0, "boom")
        self.assertEqual(self.db.volume_fetches()["1"], (50.0, "boom"))
        self.assertEqual(len(self.sql("select * from cv_volume_credit")), 1)
        self.db.save_volume_credits("1", {}, 60.0)
        self.assertEqual(self.db.volume_fetches()["1"], (60.0, None))


class TestTouchEntities(CvdbCase):
    def test_inserts_name_only_and_keeps_fetched_detail(self):
        c = store.open_db(self.path)
        with c:
            c.execute("insert into cv_entity (kind, entity_id, name, site_url, issue_count, fetched_at) "
                      "values ('team', '1', 'Avengers', 'http://x', 99, 5.0)")
            cvdb.CvStore.touch_entities(c, [("team", "1", "Renamed"), ("team", "2", "X-Men"), ("team", "2", "X-Men")])
        c.close()
        rows = self.sql("select entity_id, name, site_url, issue_count, fetched_at from cv_entity order by entity_id")
        self.assertEqual(rows, [("1", "Avengers", "http://x", 99, 5.0), ("2", "X-Men", None, None, None)])


class TestQueries(CvdbCase):
    def test_entity_series_join(self):
        self.series(("796", "Batman", "1940"), ("5", "Detective", "1937"))
        self.db.save_volume_credits("796", {"person": [{"entity_id": "40439", "name": "Bob Kane", "count": 12}]}, 1.0)
        self.db.save_volume_credits("5", {"person": [{"entity_id": "40439", "name": "Bob Kane", "count": 3}]}, 1.0)
        self.db.save_volume_credits("999", {"person": [{"entity_id": "40439", "name": "Bob Kane", "count": 50}]}, 1.0)
        self.assertEqual(self.db.entity_series("person", "40439"),
                         [{"comic_id": "796", "name": "Batman", "year": "1940", "count": 12},
                          {"comic_id": "5", "name": "Detective", "year": "1937", "count": 3}])
        self.assertEqual(self.db.entity_series("character", "40439"), [])

    def test_series_credits_top(self):
        self.series(("1", "S", "2000"))
        people = [{"entity_id": str(i), "name": "P%d" % i, "count": i} for i in range(1, 9)]
        chars = [{"entity_id": "c1", "name": "Zed", "count": 4}, {"entity_id": "c2", "name": "Abe", "count": 4}]
        self.db.save_volume_credits("1", {"person": people, "character": chars, "team": [
            {"entity_id": "t", "name": "Team", "count": 99}]}, 1.0)
        got = self.db.series_credits("1")
        self.assertEqual(len(got["people"]), 6)
        self.assertEqual([p["entity_id"] for p in got["people"]], ["8", "7", "6", "5", "4", "3"])
        self.assertEqual(got["people"][0], {"entity_id": "8", "name": "P8", "count": 8})
        self.assertEqual([c["name"] for c in got["characters"]], ["Abe", "Zed"])
        self.assertEqual(self.db.series_credits("none"), {"people": [], "characters": []})

    def test_search_names_literal(self):
        for i, n in enumerate(["100% Marvel", "1000 Marvel", "O'Neil", "A_B", "AxB"]):
            self.entity("person", str(i), n)
        names = lambda q: [r["name"] for r in self.db.search_names(q, "person")]
        self.assertEqual(names("100%"), ["100% Marvel"])
        self.assertEqual(names("o'neil"), ["O'Neil"])
        self.assertEqual(names("a_b"), ["A_B"])
        self.assertEqual(self.db.search_names("100%", "character"), [])

    def test_search_names_order_and_fields(self):
        self.entity("person", "1", "Ann Bat", fetched=3.0, count=40)
        self.entity("person", "2", "Bat Man", count=7)
        self.entity("person", "3", "Zed Bat")
        self.entity("person", "4", "Bat Lady")
        self.db.save_volume_credits("v", {"person": [{"entity_id": "4", "name": "Bat Lady", "count": 2},
                                                     {"entity_id": "2", "name": "Bat Man", "count": 9}]}, 1.0)
        got = self.db.search_names("bat", "person")
        self.assertEqual([r["name"] for r in got], ["Bat Man", "Bat Lady", "Ann Bat", "Zed Bat"])
        self.assertEqual(got[0], {"kind": "person", "entity_id": "2", "name": "Bat Man", "issue_count": 7,
                                  "library_count": 9, "fetched": False})
        self.assertTrue(got[2]["fetched"])
        self.assertEqual(got[2]["library_count"], 0)
        self.assertEqual(len(self.db.search_names("bat", "person", limit=2)), 2)
