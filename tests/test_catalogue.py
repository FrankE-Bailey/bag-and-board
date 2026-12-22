import os
import sqlite3
import tempfile
import threading
import unittest

import catalogue
import mylar_db
import store
from tests.fakes import make_fixture_db

TODAY = "2026-11-30"


class CatalogueCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.mylar = os.path.join(self.tmp.name, "mylar.db")
        make_fixture_db(self.mylar)
        self.cat = catalogue.Catalogue(os.path.join(self.tmp.name, "app.db"))
        self.assertEqual(self.cat.sync_from_mylar(self.mylar), {"series": 2, "issues": 10})

    def tearDown(self):
        self.tmp.cleanup()


class TestCatalogueParity(CatalogueCase):
    """Same fixture, same answers: the catalogue is a drop-in for mylar_db."""

    def test_list_series(self):
        for mode in ("wanted", "all"):
            for ann in (True, False):
                self.assertEqual(self.cat.list_series(mode, ann, TODAY),
                                 mylar_db.list_series(self.mylar, mode, ann, TODAY))

    def test_missing_issues(self):
        for mode in ("wanted", "all"):
            for ann in (True, False):
                self.assertEqual(self.cat.missing_issues("A", mode, ann, TODAY),
                                 mylar_db.missing_issues(self.mylar, "A", mode, ann, TODAY))

    def test_downloaded_issues(self):
        for cid in (None, "A", "B"):
            for ann in (True, False):
                self.assertEqual(self.cat.downloaded_issues(cid, ann), mylar_db.downloaded_issues(self.mylar, cid, ann))

    def test_lookups(self):
        self.assertEqual(self.cat.comics_info(), mylar_db.comics_info(self.mylar))
        for cid in ("A", "B", "nope"):
            self.assertEqual(self.cat.series_volume(cid), mylar_db.series_volume(self.mylar, cid))
            self.assertEqual(self.cat.comic_location(cid), mylar_db.comic_location(self.mylar, cid))
        for iid in ("a1", "aa1", "nope"):
            self.assertEqual(self.cat.comic_for_issue(iid), mylar_db.comic_for_issue(self.mylar, iid))


class TestCatalogueResync(CatalogueCase):
    def test_resync_follows_mylar(self):
        c = sqlite3.connect(self.mylar)
        c.execute("update issues set Status='Downloaded', Location='Series A 002.cbz' where IssueID='a2'")
        c.execute("delete from issues where IssueID='a3'")
        c.execute("delete from comics where ComicID='B'")
        c.commit()
        c.close()
        self.cat.sync_from_mylar(self.mylar)
        self.assertEqual(self.cat.list_series("all", True, TODAY), mylar_db.list_series(self.mylar, "all", True, TODAY))
        self.assertIsNone(self.cat.comic_for_issue("a3"))
        self.assertIsNone(self.cat.comic_for_issue("b1"))

    def test_resync_keeps_cover_urls(self):
        conn = store.open_db(self.cat.path)
        try:
            conn.execute("update issues set cover_url='https://cv/x.jpg' where issue_id='a1'")
            conn.commit()
            self.cat.sync_from_mylar(self.mylar)
            self.assertEqual(conn.execute("select cover_url from issues where issue_id='a1'").fetchone()[0],
                             "https://cv/x.jpg")
        finally:
            conn.close()

    def test_failed_sync_keeps_old_catalogue(self):
        before = self.cat.list_series("all", True, TODAY)
        with self.assertRaises(catalogue.CatalogueError):
            self.cat.sync_from_mylar(os.path.join(self.tmp.name, "missing.db"))
        self.assertEqual(self.cat.list_series("all", True, TODAY), before)

    def test_read_during_sync(self):
        # a reader on another thread while a sync runs sees whole data and no "database is locked"
        errors, stop = [], threading.Event()

        def read():
            while not stop.is_set():
                try:
                    n = len(self.cat.missing_issues("A", "all", True, TODAY))
                    if n != 4:
                        errors.append(n)
                except Exception as e:
                    errors.append(e)

        t = threading.Thread(target=read)
        t.start()
        try:
            for _ in range(20):
                self.cat.sync_from_mylar(self.mylar)
        finally:
            stop.set()
            t.join()
        self.assertEqual(errors, [])

    def test_synced_at(self):
        self.assertIsNotNone(self.cat.synced_at())


if __name__ == "__main__":
    unittest.main()
