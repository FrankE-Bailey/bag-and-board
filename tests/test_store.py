import os
import sqlite3
import tempfile
import unittest
from unittest import mock

import store


class TestUnreadable(unittest.TestCase):
    def test_a_database_that_cant_be_read_is_closed_again(self):
        c = mock.Mock()
        c.execute.side_effect = sqlite3.DatabaseError("file is not a database")
        with mock.patch.object(store.sqlite3, "connect", return_value=c), self.assertRaises(store.StoreError):
            store.open_db("x.db")
        c.close.assert_called_once_with()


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
            self.assertTrue({"auto_downloads", "bad_releases", "rss_seen"} <= names)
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

    def test_migration_24(self):
        import sqlite3
        p = os.path.join(self.tmp.name, "v23.db")
        c = sqlite3.connect(p)
        for i, m in enumerate(store.MIGRATIONS[:23]):
            c.executescript("begin;" + m + "pragma user_version = %d; commit;" % (i + 1))
        c.execute("insert into series (comic_id, name) values ('1', 'Star Trek')")
        c.commit()
        c.close()
        c = store.open_db(p)
        try:
            self.assertEqual(c.execute("select name from series").fetchall(), [("Star Trek",)])
            names = {r[0] for r in c.execute("select name from sqlite_master where type='table'")}
            self.assertTrue({"franchises", "franchise_series"} <= names)
        finally:
            c.close()

    def test_migration_25(self):
        import sqlite3
        p = os.path.join(self.tmp.name, "v24.db")
        c = sqlite3.connect(p)
        for i, m in enumerate(store.MIGRATIONS[:24]):
            c.executescript("begin;" + m + "pragma user_version = %d; commit;" % (i + 1))
        c.execute("insert into franchises (id, name, kind, source) values ('own-1', 'Moomin', 'franchise', 'own')")
        c.commit()
        c.close()
        c = store.open_db(p)
        try:
            self.assertEqual(c.execute("select name, given_name, switched, words, edits from franchises").fetchall(),
                             [("Moomin", None, None, "[]", "{}")])
        finally:
            c.close()

    def test_migration_27(self):
        import sqlite3
        p = os.path.join(self.tmp.name, "v26.db")
        c = sqlite3.connect(p)
        for i, m in enumerate(store.MIGRATIONS[:26]):
            c.executescript("begin;" + m + "pragma user_version = %d; commit;" % (i + 1))
        c.execute("insert into extra_covers (key, at) values ('k', 1)")
        c.commit()
        c.close()
        c = store.open_db(p)
        try:
            self.assertEqual(c.execute("select count(*) from connecting_pictures").fetchone()[0], 0)
            self.assertEqual(c.execute("select key from extra_covers").fetchall(), [("k",)])
        finally:
            c.close()

    def test_migration_37(self):
        """Comics called cut short are tested again: some only had their repair data clipped."""
        path = os.path.join(self.tmp.name, "old.db")
        c = sqlite3.connect(path, isolation_level=None)
        for i, m in enumerate(store.MIGRATIONS[:36]):
            c.executescript("begin;" + m + "pragma user_version = %d; commit;" % (i + 1))
        for k, w in (("a", "it's cut short: 34 pages can still be read"), ("b", "page 2 of 4 is bad"), ("c", None),
                     ("d", "it's cut short, or not a whole archive")):
            c.execute("insert into file_checks (key, size, mtime, wrong, at) values (?, 1, 1, ?, 1)", (k, w))
        c.close()
        c = store.open_db(path)
        try:
            self.assertEqual([r[0] for r in c.execute("select key from file_checks order by key")], ["b", "c", "d"])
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

    def test_migration_14_renames_stale_issue_files(self):
        import sqlite3
        p = os.path.join(self.tmp.name, "v13.db")
        c = sqlite3.connect(p)
        for i, m in enumerate(store.MIGRATIONS[:13]):
            c.executescript("begin;" + m + "pragma user_version = %d; commit;" % (i + 1))
        c.execute("insert into series (comic_id, name) values ('A', 'A')")
        c.executemany("insert into issues (issue_id, comic_id, number, status, location, source) "
                      "values (?, 'A', ?, 'Downloaded', ?, 'mylar')",
                      [("1", "1", "A 001 (1997).cbz"), ("2", "2", "A 002.cbz"), ("3", "3", "A 003.cbz"),
                       ("4", "4", "")])
        f = "insert into files (key, path, size, mtime, comic_id, issue_id, annual, how, kind, variant) " \
            "values (?, ?, 1, ?, 'A', ?, 0, 'assigned', 'digital', ?)"
        c.executemany(f, [
            # 1 was upgraded: its recorded name is gone, the newer file wins
            ("k1", "q:\\Comics\\A\\A 001 (1997) (Digital) (X-Empire).cbz", 9, "1", None),
            ("k1o", "q:\\Comics\\A\\A 001 (1997) (c2c).cbz", 5, "1", None),
            # 2's recorded name is still one of its files (any case): left alone
            ("k2", "q:\\Comics\\A\\a 002.CBZ", 5, "2", None),
            ("k2b", "q:\\Comics\\A\\A 002 (Digital).cbz", 9, "2", None),
            # 3 has only a variant cover: left alone
            ("k3", "q:\\Comics\\A\\Variants\\A 003 variant.jpg", 5, "3", "v"),
            # 4 never had a recorded name: left alone
            ("k4", "q:\\Comics\\A\\A 004.cbz", 5, "4", None)])
        c.commit()
        c.close()
        c = store.open_db(p)
        try:
            self.assertEqual(c.execute("select issue_id, location from issues order by issue_id").fetchall(),
                             [("1", "A 001 (1997) (Digital) (X-Empire).cbz"), ("2", "A 002.cbz"),
                              ("3", "A 003.cbz"), ("4", "")])
        finally:
            c.close()

    def test_migration_15_release_tables(self):
        c = store.open_db(os.path.join(self.tmp.name, "app.db"))
        try:
            cols = {t: [r[1] for r in c.execute("pragma table_info(%s)" % t)] for t in ("cv_week", "cv_volume_publisher")}
            self.assertEqual(cols["cv_week"], ["week", "json", "truncated", "fetched_at"])
            self.assertEqual(cols["cv_volume_publisher"], ["volume_id", "publisher", "name", "start_year", "issues",
                                                           "deck", "cover_url", "fetched_at"])
        finally:
            c.close()

    def test_migration_16_import_guesses(self):
        c = store.open_db(os.path.join(self.tmp.name, "app.db"))
        try:
            self.assertEqual([r[1] for r in c.execute("pragma table_info(import_guesses)")],
                             ["key", "folder", "fingerprint", "state", "json", "checked_at", "error"])
        finally:
            c.close()

    def test_migration_34_second_release_list(self):
        c = store.open_db(os.path.join(self.tmp.name, "app.db"))
        try:
            self.assertEqual([r[1] for r in c.execute("pragma table_info(early_week)")], ["week", "json", "fetched_at"])
        finally:
            c.close()

    def test_migration_35_metrons_pictures(self):
        c = store.open_db(os.path.join(self.tmp.name, "app.db"))
        try:
            self.assertEqual([r[1] for r in c.execute("pragma table_info(metron_covers)")], ["issue_id", "comic_id", "json", "at", "facts"])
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
