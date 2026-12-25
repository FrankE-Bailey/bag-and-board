import os
import tempfile
import unittest

import store


class TestStore(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def test_creates_schema_and_folder(self):
        p = os.path.join(self.tmp.name, "sub", "app.db")
        c = store.open_db(p)
        try:
            self.assertEqual(c.execute("pragma user_version").fetchone()[0], len(store.MIGRATIONS))
            self.assertEqual(c.execute("pragma journal_mode").fetchone()[0], "wal")
            names = {r[0] for r in c.execute("select name from sqlite_master where type='table'")}
            self.assertTrue({"series", "issues", "meta"} <= names)
        finally:
            c.close()

    def test_v3_tables(self):
        c = store.open_db(os.path.join(self.tmp.name, "app.db"))
        try:
            names = {r[0] for r in c.execute("select name from sqlite_master where type='table'")}
            self.assertTrue({"files", "assignments", "searches"} <= names)
        finally:
            c.close()

    def test_v4_series_cover_url(self):
        c = store.open_db(os.path.join(self.tmp.name, "app.db"))
        try:
            self.assertIn("cover_url", [r[1] for r in c.execute("pragma table_info(series)")])
        finally:
            c.close()

    def test_migration_5(self):
        import sqlite3
        p = os.path.join(self.tmp.name, "v4.db")
        c = sqlite3.connect(p)
        for i, m in enumerate(store.MIGRATIONS[:4]):
            c.executescript("begin;" + m + "pragma user_version = %d; commit;" % (i + 1))
        c.close()
        c = store.open_db(p)
        try:
            self.assertIn("source", [r[1] for r in c.execute("pragma table_info(series)")])
            names = {r[0] for r in c.execute("select name from sqlite_master where type='table'")}
            self.assertTrue({"journal", "journal_batches"} <= names)
        finally:
            c.close()

    def test_migration_11(self):
        import sqlite3
        p = os.path.join(self.tmp.name, "v10.db")
        c = sqlite3.connect(p)
        for i, m in enumerate(store.MIGRATIONS[:10]):
            c.executescript("begin;" + m + "pragma user_version = %d; commit;" % (i + 1))
        c.execute("insert into cv_issue_details (issue_id, json, fetched_at) values ('1', '{}', 5.0)")
        c.commit()
        c.close()
        c = store.open_db(p)
        try:
            self.assertEqual(c.execute("pragma user_version").fetchone()[0], len(store.MIGRATIONS))
            self.assertEqual(c.execute("select fields_version from cv_issue_details").fetchone()[0], 1)
            names = {r[0] for r in c.execute("select name from sqlite_master where type='table'")}
            self.assertTrue({"cv_entity", "cv_entity_issue", "cv_issue_credit", "cv_volume_credit", "cv_volume_fetch",
                             "cv_issue_stub", "cv_arc_issue", "cv_first_appearance", "cv_first_checked"} <= names)
        finally:
            c.close()

    def test_migration_13_forgets_empty_volume_fetches(self):
        import sqlite3
        p = os.path.join(self.tmp.name, "v12.db")
        c = sqlite3.connect(p)
        for i, m in enumerate(store.MIGRATIONS[:12]):
            c.executescript("begin;" + m + "pragma user_version = %d; commit;" % (i + 1))
        c.executemany("insert into cv_volume_fetch (volume_id, fetched_at, cv_error) values (?, ?, ?)",
                      [("1", 5.0, None), ("2", 5.0, None), ("3", 5.0, "Object Not Found")])
        c.execute("insert into cv_volume_credit (volume_id, kind, entity_id, count) values ('2', 'person', '9', 1)")
        c.commit()
        c.close()
        c = store.open_db(p)
        try:
            # 1 came back empty under the old field names: fetched again; 2 has credits; 3's failure is kept
            self.assertEqual(c.execute("select volume_id from cv_volume_fetch order by volume_id").fetchall(),
                             [("2",), ("3",)])
        finally:
            c.close()

    def test_reopen_is_idempotent(self):
        p = os.path.join(self.tmp.name, "app.db")
        store.open_db(p).close()
        c = store.open_db(p)
        try:
            self.assertEqual(c.execute("pragma user_version").fetchone()[0], len(store.MIGRATIONS))
        finally:
            c.close()

    def test_deleting_series_deletes_its_issues(self):
        c = store.open_db(os.path.join(self.tmp.name, "app.db"))
        try:
            c.execute("insert into series (comic_id, name) values ('A', 'Series A')")
            c.execute("insert into issues (issue_id, comic_id, source) values ('a1', 'A', 'mylar')")
            c.execute("delete from series where comic_id = 'A'")
            self.assertEqual(c.execute("select count(*) from issues").fetchone()[0], 0)
        finally:
            c.close()


if __name__ == "__main__":
    unittest.main()
