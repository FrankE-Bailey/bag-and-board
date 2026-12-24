import os
import sqlite3
import tempfile
import threading
import unittest

import catalogue
import comicvine
from activity import Activity
import mylar_db
import store
from tests.fakes import make_fixture_db

TODAY = "2026-11-30"


def plain(issues):
    """Issue dicts without the series format and count, which Mylar's own reader doesn't give: for parity tests."""
    return [{k: v for k, v in i.items() if k not in ("format", "count")} for i in issues]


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
                self.assertEqual(plain(self.cat.missing_issues("A", mode, ann, TODAY)),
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


class TestHaveFromDisk(CatalogueCase):
    """Once the library index has run, an issue is had when a matched file that isn't a variant is on disk."""

    def index(self, *have, variant=()):
        rows = [dict(key=iid, path="q:\\x\\%s.cbz" % iid, comic_id=cid, issue_id=iid, annual=a, how="number",
                     kind="digital") for cid, iid, a in have]
        rows += [dict(key="v" + iid, path="q:\\x\\v%s.cbz" % iid, comic_id=cid, issue_id=iid, annual=a,
                      how="number", kind="digital", variant="Artgerm Variant") for cid, iid, a in variant]
        self.cat.replace_files(rows, 1000.0)

    def missing(self, cid, mode="all"):
        return {i["issue_id"]: i["status"] for i in self.cat.missing_issues(cid, mode, True, TODAY)}

    def test_before_the_first_pass_mylar_decides(self):
        self.assertIsNone(self.cat.indexed_at())
        self.assertEqual(self.missing("A"), {"a2": "Wanted", "a3": "Skipped", "a6": "Skipped", "aa1": "Wanted"})

    def test_downloaded_without_location_keeps_mylar_status_before_indexing(self):
        c = sqlite3.connect(self.mylar)
        c.execute("update issues set Location = '' where IssueID = 'b1'")
        c.commit()
        c.close()
        self.cat.sync_from_mylar(self.mylar)
        self.assertEqual(self.missing("B"), {"b1": "Downloaded"})

    def test_file_on_disk_means_have(self):
        self.index(("A", "a1", 0), ("A", "a2", 0), ("B", "b1", 0), ("B", "b2", 0))
        self.assertNotIn("a2", self.missing("A"))

    def test_downloaded_without_file_is_missing_file(self):
        self.index(("A", "a2", 0), ("B", "b2", 0))
        self.assertEqual(self.missing("A")["a1"], "Missing file")
        self.assertEqual(self.missing("A", "wanted"), {"a1": "Missing file", "aa1": "Wanted"})
        self.assertEqual(self.missing("B"), {"b1": "Missing file"})

    def test_variant_file_doesnt_count(self):
        self.index(("A", "a1", 0), variant=[("A", "a2", 0)])
        self.assertEqual(self.missing("A")["a2"], "Wanted")

    def test_archived_still_excluded(self):
        self.index()
        self.assertNotIn("a5", self.missing("A"))
        self.assertNotIn("a4", self.missing("A"))  # not out yet

    def test_list_series_counts_from_disk(self):
        self.index(("A", "a1", 0), ("A", "a2", 0), ("B", "b1", 0))
        got = {s["comic_id"]: (s["missing"], s["wanted"]) for s in self.cat.list_series("all", True, TODAY)}
        self.assertEqual(got, {"A": (3, 1), "B": (1, 1)})
        self.assertEqual([s["comic_id"] for s in self.cat.list_series("wanted", True, TODAY)], ["A", "B"])


class TestDeadEnds(CatalogueCase):
    DAY = 86400.0

    def status(self, iid, now, mode="all"):
        return {i["issue_id"]: i for i in self.cat.missing_issues("A", mode, True, TODAY, now=now)}.get(iid)

    def test_two_empty_searches_make_a_dead_end(self):
        self.cat.record_searches("A", [("a2", False, False)], 1000.0)
        self.cat.record_searches("A", [("a2", False, False), ("aa1", True, False)], 2000.0)
        i = self.status("a2", 3000.0)
        self.assertEqual((i["status"], i["retry_after"]), ("Dead end", 2000.0 + 14 * self.DAY))
        self.assertEqual(self.status("aa1", 3000.0)["status"], "Wanted")  # searched once
        self.assertEqual(self.status("a2", 3000.0, "wanted")["status"], "Dead end")  # still listed as wanted
        self.assertNotIn("retry_after", self.status("aa1", 3000.0))

    def test_one_empty_search_isnt(self):
        self.cat.record_searches("A", [("a2", False, False)], 1000.0)
        self.assertEqual(self.status("a2", 2000.0)["status"], "Wanted")

    def test_dead_end_expires_after_14_days(self):
        self.cat.record_searches("A", [("a2", False, False)], 1000.0)
        self.cat.record_searches("A", [("a2", False, False)], 2000.0)
        self.assertEqual(self.status("a2", 2000.0 + 14 * self.DAY + 1)["status"], "Wanted")

    def test_a_find_clears_it(self):
        for t, found in ((1000.0, False), (2000.0, False), (3000.0, True)):
            self.cat.record_searches("A", [("a2", False, found)], t)
        self.assertEqual(self.status("a2", 4000.0)["status"], "Wanted")
        self.cat.record_searches("A", [("a2", False, False)], 5000.0)  # one miss after a find
        self.assertEqual(self.status("a2", 6000.0)["status"], "Wanted")

    def test_annual_and_issue_kept_apart(self):
        self.cat.record_searches("A", [("aa1", False, False)], 1000.0)  # same id, but the issue, not the annual
        self.cat.record_searches("A", [("aa1", False, False)], 2000.0)
        self.assertEqual(self.status("aa1", 3000.0)["status"], "Wanted")


class TestSharedIssueIds(CatalogueCase):
    """Mylar can hold one IssueID twice: as an issue of a standalone annual series and as an annual of the parent."""

    def setUp(self):
        super().setUp()
        c = sqlite3.connect(self.mylar)
        c.executescript("""
        insert into comics values ('J','Series A Annual','1988','Pub A',0,2,'q:\J');
        insert into issues values ('j1','J','Series A Annual','1',1000,'Wanted',null,'1988-01-01',''),
                                  ('aa1','J','Series A Annual','2',2000,'Downloaded','J 002.cbz','1989-01-01','');
        """)
        c.commit()
        c.close()
        self.cat.sync_from_mylar(self.mylar)

    def test_both_copies_kept(self):
        for mode in ("wanted", "all"):
            for ann in (True, False):
                self.assertEqual(self.cat.list_series(mode, ann, TODAY), mylar_db.list_series(self.mylar, mode, ann, TODAY))
                for cid in ("A", "J"):
                    self.assertEqual(plain(self.cat.missing_issues(cid, mode, ann, TODAY)),
                                     mylar_db.missing_issues(self.mylar, cid, mode, ann, TODAY))
        key = lambda i: (i["comic_id"], i["issue_id"], i["annual"])
        for ann in (True, False):
            self.assertEqual(sorted(self.cat.downloaded_issues(None, ann), key=key),
                             sorted(mylar_db.downloaded_issues(self.mylar, None, ann), key=key))
        self.assertEqual(self.cat.comic_for_issue("aa1"), mylar_db.comic_for_issue(self.mylar, "aa1"))

    def test_resync_keeps_both(self):
        self.cat.sync_from_mylar(self.mylar)
        self.assertEqual(self.cat.counts()["issues"], 12)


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


class FakeCV:
    def __init__(self, by_volume=None, fail=None):
        self.by_volume, self.fail, self.calls = by_volume or {}, fail or {}, []

    def volume_issues(self, vid, priority="user"):
        self.calls.append(vid)
        if vid in self.fail:
            raise self.fail[vid]
        return self.by_volume.get(vid, [])


def cvi(iid, num, date="2020-03-01"):
    return {"issue_id": iid, "number": num, "cover_date": date, "store_date": None,
            "cover_url": "https://cv/%s.jpg" % iid, "name": None}


class TestComicVineTopUp(CatalogueCase):
    def test_adds_new_issues_as_wanted(self):
        n = self.cat.add_cv_issues("A", [cvi("a1", "1"), cvi("a7", "7")], now=100.0)
        self.assertEqual(n, 1)
        wanted = self.cat.missing_issues("A", "wanted", True, TODAY)
        self.assertIn(("a7", "7", 2020), [(i["issue_id"], i["number"], i["year"]) for i in wanted])
        self.assertEqual([i["number"] for i in self.cat.missing_issues("A", "all", False, TODAY)], ["2", "3", "6", "7"])

    def test_cv_never_changes_mylar_rows(self):
        before = self.cat.missing_issues("A", "all", True, TODAY)
        self.cat.add_cv_issues("A", [cvi("a2", "99", "1999-01-01")], now=1.0)
        self.assertEqual(self.cat.missing_issues("A", "all", True, TODAY), before)

    def test_cover_url_follows_comicvine(self):
        # ComicVine first lists an upcoming issue with a placeholder image; the weekly refresh brings the real one
        self.cat.add_cv_issues("A", [cvi("a1", "1")], now=1.0)
        self.cat.add_cv_issues("A", [dict(cvi("a1", "1"), cover_url="https://cv/other.jpg")], now=2.0)
        self.cat.add_cv_issues("A", [dict(cvi("a1", "1"), cover_url=None)], now=3.0)  # no image: keep what we have
        conn = store.open_db(self.cat.path)
        try:
            self.assertEqual(conn.execute("select cover_url from issues where issue_id='a1'").fetchone()[0],
                             "https://cv/other.jpg")
        finally:
            conn.close()

    def test_mylar_takes_over_cv_issue(self):
        self.cat.add_cv_issues("A", [cvi("a7", "7")], now=1.0)
        c = sqlite3.connect(self.mylar)
        c.execute("insert into issues values ('a7','A','Series A','7',7000,'Skipped',null,'2020-03-01','')")
        c.commit()
        c.close()
        self.cat.sync_from_mylar(self.mylar)
        self.assertEqual(plain(self.cat.missing_issues("A", "all", True, TODAY)),
                         mylar_db.missing_issues(self.mylar, "A", "all", True, TODAY))

    def test_resync_keeps_cv_issues(self):
        self.cat.add_cv_issues("A", [cvi("a7", "7")], now=1.0)
        self.cat.sync_from_mylar(self.mylar)
        self.assertEqual(self.cat.comic_for_issue("a7"), "A")

    def test_odd_numbers_sort_last(self):
        self.cat.add_cv_issues("A", [cvi("ax", "AU"), cvi("an", None), cvi("a7", "7")], now=1.0)
        nums = [i["number"] for i in self.cat.missing_issues("A", "all", False, TODAY)]
        self.assertEqual(nums[:4], ["2", "3", "6", "7"])
        self.assertEqual(sorted(nums[4:]), ["AU", "None"])

    def test_due_for_refresh(self):
        day = 86400.0
        self.assertEqual(self.cat.due_for_refresh(now=0.0, today=TODAY, limit=10), ["A", "B"])
        self.cat.add_cv_issues("A", [], now=0.0)
        self.cat.add_cv_issues("B", [], now=0.0)
        # A and B have nothing dated within 365 days of TODAY, so they're "ended": due after 90 days
        self.assertEqual(self.cat.due_for_refresh(now=89 * day, today=TODAY, limit=10), [])
        self.assertEqual(self.cat.due_for_refresh(now=91 * day, today=TODAY, limit=10), ["A", "B"])
        self.assertEqual(self.cat.due_for_refresh(now=91 * day, today=TODAY, limit=1), ["A"])

    def test_paused_series_stay_quiet(self):
        # Mylar doesn't refresh a paused series, so ComicVine doesn't top it up either
        c = sqlite3.connect(self.mylar)
        c.execute("alter table comics add column Status text")
        c.execute("update comics set Status = case ComicID when 'B' then 'Paused' else 'Active' end")
        c.commit()
        c.close()
        self.cat.sync_from_mylar(self.mylar)
        self.assertEqual(self.cat.due_for_refresh(now=0.0, today=TODAY, limit=10), ["A"])
        c = sqlite3.connect(self.mylar)
        c.execute("update comics set Status = 'Active' where ComicID = 'B'")
        c.commit()
        c.close()
        self.cat.sync_from_mylar(self.mylar)
        self.assertEqual(self.cat.due_for_refresh(now=0.0, today=TODAY, limit=10), ["A", "B"])

    def test_ongoing_series_due_weekly(self):
        self.cat.add_cv_issues("A", [cvi("a8", "8", "2026-11-01")], now=0.0)
        self.cat.add_cv_issues("B", [], now=0.0)
        self.assertEqual(self.cat.due_for_refresh(now=8 * 86400.0, today=TODAY, limit=10), ["A"])


class TestRefresh(CatalogueCase):
    def setUp(self):
        super().setUp()
        self.feed = Activity()
        self.now = 0.0

    def make(self, cv, mylar=None):
        return catalogue.CatalogueRefresh(self.cat, mylar or self.mylar, cv, self.feed,
                                          clock=lambda: self.now, today=lambda: TODAY)

    def msgs(self):
        return [e["msg"] for e in self.feed.since(0)]

    def test_refresh_skips_sync_at_position_3(self):
        r = catalogue.CatalogueRefresh(self.cat, os.path.join(self.tmp.name, "gone.db"), None, self.feed,
                                       clock=lambda: self.now, today=lambda: TODAY, position=lambda: 3)
        r.tick()
        self.assertEqual(r.status()["sync_error"], "off (switchover position 3)")
        self.assertFalse(any("Mylar sync failed" in m for m in self.msgs()))

    def test_tick_syncs_then_tops_up(self):
        cv = FakeCV({"A": [cvi("a7", "7")]})
        r = self.make(cv)
        r.tick()
        self.assertEqual(sorted(cv.calls), ["A", "B"])
        st = r.status()
        self.assertEqual((st["cv"], st["cv_added"], st["series"], st["issues"]), ("ok", 1, 2, 11))
        self.assertTrue(any("1 new issue for Series A (2020)" in m for m in self.msgs()))

    def test_busy_ends_the_pass(self):
        cv = FakeCV(fail={"A": comicvine.ComicVineBusy("budget")})
        r = self.make(cv)
        r.tick()
        self.assertEqual(cv.calls, ["A"])
        self.assertEqual(r.status()["cv"], "busy")

    def test_error_is_recorded_and_not_retried_at_once(self):
        cv = FakeCV(fail={"A": comicvine.ComicVineError("Object Not Found")})
        r = self.make(cv)
        r.tick()
        self.now += 700
        r.tick()
        self.assertEqual(cv.calls.count("A"), 1)

    def add_series(self, *ids):
        c = sqlite3.connect(self.mylar)
        c.executemany("insert into comics values (?, ?, '2001', 'Pub', 0, 1, null)", [(i, "Series " + i) for i in ids])
        c.commit()
        c.close()

    def test_systemic_failure_stops_without_marking_series(self):
        # a bad key or ComicVine being down fails every lookup: stop, and don't put every series off for months
        self.add_series("C", "D", "E")
        cv = FakeCV(fail={k: comicvine.ComicVineError("Invalid API Key") for k in "ABCDE"})
        r = self.make(cv)
        r.tick()
        self.assertEqual(len(cv.calls), 3)
        self.assertEqual(r.status()["cv"], "Invalid API Key")
        self.assertEqual(self.cat.due_for_refresh(self.now + 3600, TODAY, 10), ["A", "B", "C", "D", "E"])

    def test_a_failed_series_is_retried_after_a_day(self):
        cv = FakeCV(fail={"A": comicvine.ComicVineError("Object Not Found")})
        r = self.make(cv)
        r.tick()
        self.assertEqual(self.cat.due_for_refresh(self.now + 3600, TODAY, 10), [])
        self.assertEqual(self.cat.due_for_refresh(self.now + 86401, TODAY, 10), ["A"])

    def test_unexpected_error_counts_as_a_failure(self):
        cv = FakeCV(fail={"A": KeyError("id")})
        r = self.make(cv)
        r.tick()
        self.assertEqual(sorted(cv.calls), ["A", "B"])
        self.assertEqual(r.status()["cv"], "ok")
        self.assertEqual(self.cat.due_for_refresh(self.now + 3600, TODAY, 10), [])

    def test_no_key_means_no_comicvine(self):
        r = self.make(None)
        r.tick()
        self.assertEqual(r.status()["cv"], "off")

    def test_key_added_later_turns_comicvine_on(self):
        cv = FakeCV()
        cv.api_key = ""
        r = self.make(cv)
        r.tick()
        self.assertEqual((r.status()["cv"], cv.calls), ("off", []))  # no key: ComicVine is never asked
        cv.api_key = "k" * 40
        self.now += 10 ** 6
        r.tick()
        self.assertEqual(r.status()["cv"], "ok")

    def test_sync_error_is_reported_then_cleared(self):
        r = self.make(None, mylar=os.path.join(self.tmp.name, "gone.db"))
        r.tick()
        self.assertTrue(r.status()["sync_error"])
        self.assertTrue(any("sync" in m.lower() for m in self.msgs()))
        r.mylar_path = self.mylar
        self.now += 200
        r.tick()
        self.assertIsNone(r.status()["sync_error"])


if __name__ == "__main__":
    unittest.main()


class ReadModelCase(CatalogueCase):
    """The fixture plus cover URLs and an Ignored issue, resynced."""

    def setUp(self):
        super().setUp()
        c = sqlite3.connect(self.mylar)
        c.executescript("""
            alter table comics add column ComicImageURL text;
            alter table issues add column ImageURL text;
            update comics set ComicImageURL = 'https://cv/uploads/scale_large/A.jpg' where ComicID = 'A';
            update issues set ImageURL = 'https://cv/uploads/scale_small/' || IssueID || '.jpg';
            insert into issues values ('a7','A','Series A','7',7000,'Ignored',null,'2020-03-01','',null);
        """)
        c.commit()
        c.close()
        self.cat.sync_from_mylar(self.mylar)

    def index(self, *rows):
        out = []
        for n, (cid, iid, a, kind, height, size, *variant) in enumerate(rows):
            out.append(dict(key="k%d" % n, path="q:\\x\\%s-%d.cbz" % (iid, n), comic_id=cid, issue_id=iid, annual=a,
                            how="number", kind=kind, height=height, size=size, grp="Empire", tags=["digital"],
                            variant=variant[0] if variant else None))
        self.cat.replace_files(out, 1000.0)

    def shelf(self, annuals=True):
        return {s["comic_id"]: s for s in self.cat.shelf(TODAY, annuals)}

    def gallery(self, cid="A", annuals=True, now=10000.0):
        return {(i["issue_id"], i["annual"]): i for i in self.cat.gallery(cid, TODAY, annuals, now=now)}


class TestShelf(ReadModelCase):
    KEYS = ("total", "have", "digital", "wanted", "scans")

    def counts(self, s):
        return tuple(s[k] for k in self.KEYS)

    def test_shelf_counts(self):
        # A: a1, a2, a3, a5, a6, a7 and aa1 are out (a4 isn't, aa2 is deleted, an undated issue counts as out)
        self.index(("A", "a1", 0, "digital", 3056, 10), ("B", "b1", 0, "scan", 1400, 5),
                   ("A", "a2", 0, "digital", 3056, 5, "Artgerm Variant"))
        s = self.shelf()
        self.assertEqual(self.counts(s["A"]), (7, 1, 1, 2, 0))  # wanted: a2 (a variant doesn't count), aa1
        self.assertEqual(self.counts(s["B"]), (2, 1, 0, 1, 1))  # b2 is a missing file, b1 a scan
        self.assertEqual(self.counts(self.shelf(annuals=False)["A"]), (6, 1, 1, 1, 0))
        self.assertEqual((s["A"]["name"], s["A"]["year"], s["A"]["publisher"]), ("Series A", "2020", "Pub A"))
        self.assertEqual(list(self.shelf()), ["A", "B"])

    def test_shelf_before_index(self):
        s = self.shelf()
        self.assertEqual(self.counts(s["A"]), (7, 2, 0, 2, 0))  # a1 Downloaded with a file name, a5 Archived
        self.assertEqual(self.counts(s["B"]), (2, 2, 0, 0, 0))

    def test_ongoing(self):
        self.assertFalse(self.shelf()["A"]["ongoing"])
        c = sqlite3.connect(self.mylar)
        c.execute("insert into issues values ('b3','B','Series B','3',3000,'Wanted',null,'2026-10-01','',null)")
        c.commit()
        c.close()
        self.cat.sync_from_mylar(self.mylar)
        self.assertTrue(self.shelf()["B"]["ongoing"])


class TestGallery(ReadModelCase):
    def test_statuses(self):
        self.index(("A", "a1", 0, "digital", 3056, 10), ("A", "a3", 0, "unknown", None, 7),
                   ("B", "b1", 0, "scan", 1400, 5))
        self.cat.record_searches("A", [("a2", False, False)], 1000.0)
        self.cat.record_searches("A", [("a2", False, False)], 2000.0)
        g = self.gallery()
        got = {k[0]: i["status"] for k, i in g.items()}
        self.assertEqual(got, {"a1": "Have digital", "a2": "Dead end", "a3": "Have", "a4": "Not out yet",
                               "a5": "Skipped", "a6": "Skipped", "a7": "Skipped", "aa1": "Wanted"})
        self.assertEqual(g[("a2", False)]["retry_after"], 2000.0 + catalogue.DEAD_END_FOR)
        self.assertIsNone(g[("a1", False)]["retry_after"])
        b = {k[0]: i["status"] for k, i in self.gallery("B").items()}
        self.assertEqual(b, {"b1": "Have scan", "b2": "Missing file"})
        self.assertEqual([k[0] for k in self.gallery()], ["a1", "a2", "a3", "a4", "a5", "a6", "a7", "aa1"])

    def test_before_index(self):
        g = self.gallery()
        self.assertEqual(g[("a1", False)]["status"], "Have")
        self.assertEqual(g[("a2", False)]["status"], "Wanted")
        self.assertEqual(g[("a1", False)]["files"], [])
        self.assertIsNone(g[("a1", False)]["best"])

    def test_fields(self):
        i = self.gallery()[("a1", False)]
        self.assertEqual((i["comic_id"], i["number"], i["year"], i["cover_date"], i["source"]),
                         ("A", "1", 2019, "2019-12-01", "mylar"))
        self.assertIs(i["annual"], False)
        self.assertIs(self.gallery()[("aa1", True)]["annual"], True)

    def test_best_file(self):
        self.index(("A", "a1", 0, "scan", 3200, 50), ("A", "a1", 0, "digital", 3000, 10),
                   ("B", "b1", 0, "scan", 1400, 90), ("B", "b1", 0, "scan", 1800, 20))
        a1 = self.gallery()[("a1", False)]
        self.assertEqual(a1["best"]["kind"], "digital")
        self.assertEqual(len(a1["files"]), 2)
        self.assertEqual(set(a1["best"]), {"path", "kind", "height", "grp", "tags", "size"})
        self.assertEqual(a1["best"]["tags"], ["digital"])
        self.assertEqual(self.gallery("B")[("b1", False)]["best"]["height"], 1800)

    def test_variants_counted_not_listed(self):
        self.index(("A", "a2", 0, "digital", 3056, 5, "Artgerm Variant"), ("A", "a2", 0, "digital", 3056, 5, "B"))
        a2 = self.gallery()[("a2", False)]
        self.assertEqual((a2["variants"], a2["files"], a2["status"]), (2, [], "Wanted"))

    def test_deleted_annual_never_listed(self):
        self.assertNotIn(("aa2", True), self.gallery())
        self.assertNotIn(("aa1", True), self.gallery(annuals=False))

    def test_unknown_series_is_empty(self):
        self.assertEqual(self.cat.gallery("nope", TODAY, True), [])


class TestDeadEndsList(ReadModelCase):
    def test_lists_across_series(self):
        self.index(("A", "a1", 0, "digital", 3056, 10))
        for t in (1000.0, 2000.0):
            self.cat.record_searches("A", [("a2", False, False), ("aa1", True, False)], t)
            self.cat.record_searches("B", [("b2", False, False)], t)
        self.cat.record_searches("B", [("b2", False, False)], 2500.0)
        got = {(d["comic_id"], d["issue_id"], d["annual"]): d for d in self.cat.dead_ends(TODAY, True, now=3000.0)}
        self.assertEqual(set(got), {("A", "a2", False), ("A", "aa1", True), ("B", "b2", False)})
        b2 = got[("B", "b2", False)]
        self.assertEqual((b2["series"], b2["number"], b2["year"], b2["searched"], b2["retry_after"]),
                         ("Series B", "2", 2019, 3, 2500.0 + catalogue.DEAD_END_FOR))
        self.assertEqual({d["issue_id"] for d in self.cat.dead_ends(TODAY, False, now=3000.0)}, {"a2", "b2"})


class TestCovers(ReadModelCase):
    def test_sync_copies_cover_urls_into_empty_only(self):
        self.assertEqual(self.cat.issue_cover_url("A", "a1", 0), "https://cv/uploads/scale_small/a1.jpg")
        self.assertIsNone(self.cat.issue_cover_url("A", "aa1", 1))  # Mylar's annuals have no cover URL
        self.cat.add_cv_issues("A", [dict(issue_id="a9", number="9", cover_url="https://cv/a9.jpg")], 1.0)
        c = sqlite3.connect(self.cat.path)
        c.execute("update issues set cover_url = 'https://mine/a2.jpg' where issue_id = 'a2'")
        c.commit()
        c.close()
        self.cat.sync_from_mylar(self.mylar)
        self.assertEqual(self.cat.issue_cover_url("A", "a2", 0), "https://mine/a2.jpg")
        self.assertEqual(self.cat.issue_cover_url("A", "a9", 0), "https://cv/a9.jpg")
        self.assertIsNone(self.cat.issue_cover_url("A", "nope", 0))

    def test_series_cover_url(self):
        self.assertEqual(self.cat.series_cover_url("A"), "https://cv/uploads/scale_large/A.jpg")
        self.assertIsNone(self.cat.series_cover_url("B"))
        self.assertIsNone(self.cat.series_cover_url("nope"))

    def test_mylar_without_cover_columns(self):
        plain = os.path.join(self.tmp.name, "plain.db")
        make_fixture_db(plain)
        cat = catalogue.Catalogue(os.path.join(self.tmp.name, "plain-app.db"))
        cat.sync_from_mylar(plain)
        self.assertIsNone(cat.issue_cover_url("A", "a1", 0))


class TestSettings(CatalogueCase):
    def test_round_trip_and_default(self):
        self.assertEqual(self.cat.settings_get("display", {"cards": []}), {"cards": []})
        self.cat.settings_set("display", {"cards": ["number"], "list": ["year"]})
        self.assertEqual(self.cat.settings_get("display", None), {"cards": ["number"], "list": ["year"]})
        self.cat.settings_set("display", {"cards": []})
        self.assertEqual(self.cat.settings_get("display", None), {"cards": []})


class TestWantedMeaning(CatalogueCase):
    """Two states: Wanted (Mylar's Wanted, Snatched, or Downloaded with no file) and Skipped (the rest)."""

    def sql(self, q, *args):
        c = store.open_db(self.cat.path)
        try:
            with c:
                c.execute(q, args)
        finally:
            c.close()

    def ids(self, mode, cid="A", annuals=True):
        return [i["issue_id"] for i in self.cat.missing_issues(cid, mode, annuals, TODAY)]

    def statuses(self, cid="A"):
        return {(i["issue_id"], i["annual"]): i["status"] for i in self.cat.gallery(cid, TODAY, True, now=0.0)}

    def wanted_series(self):
        return {s["comic_id"]: s["wanted"] for s in self.cat.list_series("wanted", True, TODAY)}

    def test_mylar_statuses_map_to_two_states(self):
        self.assertEqual([catalogue.wanted_state(s) for s in ("Wanted", "Snatched", "Missing file", "Skipped",
                                                               "Ignored", "Archived", None)],
                         ["Wanted", "Wanted", "Wanted", "Skipped", "Skipped", "Skipped", "Skipped"])

    def test_snatched_with_no_file_is_wanted(self):
        self.sql("update issues set status = 'Snatched' where issue_id = 'a3'")
        self.assertEqual(self.ids("wanted"), ["a2", "a3", "aa1"])
        self.assertEqual(self.wanted_series()["A"], 3)
        self.assertEqual(self.statuses()[("a3", False)], "Wanted")

    def test_skipped_ignored_archived_leave_wanted(self):
        for st in ("Skipped", "Ignored", "Archived"):
            self.sql("update issues set status = ? where issue_id = 'a2'", st)
            self.assertNotIn("a2", self.ids("wanted"), st)
            self.assertEqual(self.statuses()[("a2", False)], "Skipped", st)
        self.sql("update issues set status = 'Skipped' where issue_id = 'a2'")
        self.assertIn("a2", self.ids("all"))  # "all" still lists every issue with no file

    def test_paused_series_leaves_wanted(self):
        self.sql("update series set status = 'Paused' where comic_id = 'A'")
        self.assertEqual(self.ids("wanted"), [])
        self.assertNotIn("A", self.wanted_series())
        self.assertEqual(self.ids("all"), ["a2", "a3", "a6", "aa1"])
        a = {s["comic_id"]: s for s in self.cat.shelf(TODAY, True)}["A"]
        self.assertEqual((a["paused"], a["skip_annuals"], a["wanted"]), (True, False, 0))

    def test_skip_annuals_only_series_leaves_wanted(self):
        self.sql("update series set skip_annuals = 1 where comic_id = 'A'")
        self.assertEqual(self.ids("wanted"), ["a2"])
        self.assertEqual(self.statuses()[("aa1", True)], "Skipped")
        self.sql("update issues set status = 'Skipped' where issue_id = 'a2'")
        self.assertNotIn("A", self.wanted_series())
        self.assertEqual(self.ids("wanted", annuals=True), [])

    def test_new_issues_of_a_paused_series_arrive_skipped(self):
        self.sql("update series set status = 'Paused' where comic_id = 'A'")
        self.cat.add_cv_issues("A", [cvi("a9", "9")], now=1.0)
        self.cat.add_cv_issues("B", [cvi("b9", "9")], now=1.0)
        c = store.open_db(self.cat.path)
        try:
            got = dict(c.execute("select issue_id, status from issues where issue_id in ('a9', 'b9')").fetchall())
        finally:
            c.close()
        self.assertEqual(got, {"a9": "Skipped", "b9": "Wanted"})

    def test_cv_refresh_never_changes_series_details(self):
        before = self.cat.series_detail("A")
        self.cat.add_cv_issues("A", [cvi("a9", "9")], now=1.0)
        self.cat.cv_failed("A", 2.0, "boom")
        self.assertEqual(self.cat.series_detail("A"), before)

    def test_filing_info_ignores_pause_and_skip(self):
        before = self.cat.filing_info("A", "a2", 0)
        self.sql("update series set status = 'Paused', skip_annuals = 1 where comic_id = 'A'")
        self.sql("update issues set status = 'Skipped' where issue_id = 'a2'")
        self.assertEqual(self.cat.filing_info("A", "a2", 0), before)

    def test_series_detail(self):
        d = self.cat.series_detail("A")
        self.assertEqual(set(d), {"comic_id", "name", "year", "publisher", "location", "paused", "skip_annuals",
                                  "format", "trades"})
        self.assertEqual((d["name"], d["year"], d["publisher"], d["paused"], d["skip_annuals"]),
                         ("Series A", "2020", "Pub A", False, False))
        self.assertIsNone(self.cat.series_detail("nope"))


class TestEdits(CatalogueCase):
    """Edits report what they changed (old and new), lock out the Mylar sync, and revert only what's unchanged."""

    def sql(self, q, *args):
        c = store.open_db(self.cat.path)
        try:
            with c:
                return c.execute(q, args).fetchall()
        finally:
            c.close()

    def status(self, iid, annual=0):
        return self.sql("select status from issues where issue_id = ? and annual = ?", iid, annual)[0][0]

    def test_set_issue_status_returns_only_real_changes(self):
        got = self.cat.set_issue_status("A", [("a2", 0), ("a3", 0)], "Skipped")
        self.assertEqual([{k: g[k] for k in ("kind", "comic_id", "issue_id", "annual", "field", "old", "new")}
                          for g in got],
                         [dict(kind="issue", comic_id="A", issue_id="a2", annual=0, field="status",
                               old="Wanted", new="Skipped")])
        self.assertEqual(got[0]["label"], "Series A #2")
        self.assertEqual((self.status("a2"), self.status("a3")), ("Skipped", "Skipped"))

    def test_compares_meaning_not_stored_value(self):
        self.sql("update issues set status = 'Snatched' where issue_id = 'a3'")
        self.assertEqual(self.cat.set_issue_status("A", [("a3", 0)], "Wanted"), [])
        self.assertEqual(self.status("a3"), "Snatched")
        self.sql("update issues set location = null where issue_id = 'a5'")
        self.assertEqual(self.cat.set_issue_status("A", [("a6", 0)], "Skipped"), [])
        self.sql("update issues set status = 'Ignored' where issue_id = 'a6'")
        self.assertEqual(self.cat.set_issue_status("A", [("a6", 0)], "Skipped"), [])
        self.assertEqual(self.status("a6"), "Ignored")

    def test_issue_with_a_file_left_alone(self):
        self.assertEqual(self.cat.set_issue_status("A", [("a1", 0)], "Skipped"), [])  # Mylar's file, before the index
        self.assertEqual(self.status("a1"), "Downloaded")
        self.sql("update issues set location = null where issue_id = 'a1'")  # Downloaded, no file: wanted
        self.assertEqual(len(self.cat.set_issue_status("A", [("a1", 0)], "Skipped")), 1)

    def test_set_issue_status_unknown_key_changes_nothing(self):
        with self.assertRaises(catalogue.CatalogueError):
            self.cat.set_issue_status("A", [("a2", 0), ("zz", 0)], "Skipped")
        self.assertEqual(self.status("a2"), "Wanted")
        self.assertFalse(self.cat.settings_get("catalogue_edited", False))

    def test_edit_sets_the_mark_and_locks_out_the_sync(self):
        self.cat.set_issue_status("A", [("a3", 0)], "Skipped")  # no change: no mark
        self.assertFalse(self.cat.settings_get("catalogue_edited", False))
        self.cat.set_issue_status("A", [("a2", 0)], "Skipped")
        self.assertTrue(self.cat.settings_get("catalogue_edited", False))
        with self.assertRaises(catalogue.CatalogueError):
            self.cat.sync_from_mylar(self.mylar)
        self.assertEqual(self.status("a2"), "Skipped")

    def test_refresh_at_position_1_leaves_edits_alone(self):
        self.cat.set_series_fields("A", {"status": "Paused"})
        r = catalogue.CatalogueRefresh(self.cat, self.mylar, None, Activity(), position=lambda: 1)
        r.tick()
        self.assertTrue(self.cat.series_detail("A")["paused"])

    def test_rename_series_renames_main_run_issue_names_not_annuals(self):
        got = self.cat.set_series_fields("A", {"name": "Series Alpha", "year": "2020"})
        self.assertEqual([(g["field"], g["old"], g["new"]) for g in got], [("name", "Series A", "Series Alpha")])
        self.assertEqual(self.cat.filing_info("A", "a2", 0)["series_name"], "Series Alpha")
        self.assertEqual(self.cat.filing_info("A", "aa1", 1)["series"], "Series A Annual")

    def test_series_flags(self):
        got = self.cat.set_series_fields("A", {"status": "Paused", "skip_annuals": True})
        self.assertEqual([(g["field"], g["old"], g["new"]) for g in got],
                         [("status", None, "Paused"), ("skip_annuals", 0, 1)])  # the fixture's series have no status
        d = self.cat.series_detail("A")
        self.assertEqual((d["paused"], d["skip_annuals"]), (True, True))
        with self.assertRaises(catalogue.CatalogueError):
            self.cat.set_series_fields("nope", {"status": "Paused"})
        with self.assertRaises(catalogue.CatalogueError):
            self.cat.set_series_fields("A", {"have": 3})

    def test_revert_restores_old_values(self):
        changes = (self.cat.set_issue_status("A", [("a2", 0)], "Skipped")
                   + self.cat.set_series_fields("A", {"name": "Series Alpha", "status": "Paused"}))
        self.assertEqual([self.cat.revert_edit(ch) for ch in reversed(changes)], [None, None, None])
        self.assertEqual(self.status("a2"), "Wanted")
        d = self.cat.series_detail("A")
        self.assertEqual((d["name"], d["paused"]), ("Series A", False))
        self.assertEqual(self.cat.filing_info("A", "a2", 0)["series_name"], "Series A")

    def test_revert_skips_a_value_changed_since(self):
        [ch] = self.cat.set_issue_status("A", [("a2", 0)], "Skipped")
        self.cat.set_issue_status("A", [("a2", 0)], "Wanted")
        self.sql("update issues set status = 'Snatched' where issue_id = 'a2'")
        self.assertEqual(self.cat.revert_edit(ch), "Series A #2 has changed since; left as it is")
        self.assertEqual(self.status("a2"), "Snatched")
        [ch] = self.cat.set_series_fields("A", {"name": "Series Alpha"})
        self.cat.set_series_fields("A", {"name": "Series Beta"})
        self.assertEqual(self.cat.revert_edit(ch), "The name of Series A (2020) has changed since; left as it is")

    def test_revert_touches_only_journalled_rows(self):
        changes = self.cat.set_issue_status("A", [("a2", 0), ("aa1", 1)], "Skipped")
        self.cat.add_cv_issues("A", [cvi("a9", "9")], now=1.0)
        for ch in changes:
            self.assertIsNone(self.cat.revert_edit(ch))
        self.assertEqual((self.status("a2"), self.status("aa1", 1), self.status("a9")), ("Wanted", "Wanted", "Wanted"))


class TestFilingInfo(CatalogueCase):
    def test_filing_info(self):
        got = self.cat.filing_info("B", "b1", 0)
        self.assertEqual({k: got[k] for k in ("series", "number", "year", "cover_date", "publisher", "series_name",
                                              "start_year", "location")},
                         {"series": "Series B", "number": "1", "year": 2019, "cover_date": "2019-01-01",
                          "publisher": "Pub B", "series_name": "Series B", "start_year": "2019", "location": "q:\\B"})
        self.assertIn("volume", got)
        self.assertEqual(self.cat.filing_info("A", "aa1", 1)["series"], "Series A Annual")
        self.assertIsNone(self.cat.filing_info("A", "nope", 0))


class TestAppSeries(CatalogueCase):
    LOC = "q:\\L\\Pub Z\\Series Z\\V2021"

    def source(self, cid):
        c = sqlite3.connect(self.cat.path)
        try:
            r = c.execute("select source, location, status from series where comic_id = ?", (cid,)).fetchone()
        finally:
            c.close()
        return r

    def test_add_series(self):
        self.cat.add_series("Z", "Series Z", "2021", "Pub Z", self.LOC, "https://cv/z.jpg")
        self.assertEqual(self.source("Z"), ("app", self.LOC, "Active"))
        self.assertEqual(self.cat.add_cv_issues("Z", [cvi("z1", "1"), cvi("z2", "2")], now=100.0), 2)
        self.assertEqual([i["number"] for i in self.cat.missing_issues("Z", "all", False, TODAY)], ["1", "2"])
        with self.assertRaises(catalogue.CatalogueError):
            self.cat.add_series("A", "Series A", "2020", "Pub A", None, None)

    def test_sync_keeps_app_series(self):
        self.cat.add_series("Z", "Series Z", "2021", "Pub Z", self.LOC, None)
        self.cat.add_cv_issues("Z", [cvi("z1", "1")], now=100.0)
        self.cat.sync_from_mylar(self.mylar)
        self.assertEqual(self.source("Z")[0], "app")
        self.assertEqual([i["number"] for i in self.cat.missing_issues("Z", "all", False, TODAY)], ["1"])

    def test_sync_takes_over_app_series_mylar_has(self):
        self.cat.add_series("Z", "Series Z", "2021", "Pub Z", self.LOC, None)
        m = sqlite3.connect(self.mylar)
        m.execute("insert into comics values ('Z', 'Series Z', '2021', 'Pub Z', 0, 0, 'q:\\Z')")
        m.commit()
        m.close()
        self.cat.sync_from_mylar(self.mylar)
        self.assertEqual(self.source("Z")[:2], (None, "q:\\Z"))


class TestFormats(CatalogueCase):
    """Task 1: a format per series, read once from Mylar's Type."""

    def mylar_types(self, rows):
        m = sqlite3.connect(self.mylar)
        m.execute("alter table comics add column Type text")
        for cid, t in rows:
            m.execute("insert into comics (ComicID, ComicName, ComicYear, ComicPublisher, Have, Total, ComicLocation, "
                      "Type) values (?, ?, '2020', 'Pub', 0, 1, null, ?)", (cid, "S " + cid, t))
        m.commit()
        m.close()
        self.cat.sync_from_mylar(self.mylar)

    def fmt(self, cid):
        c = sqlite3.connect(self.cat.path)
        try:
            return c.execute("select format, format_source from series where comic_id = ?", (cid,)).fetchone()
        finally:
            c.close()

    def test_import_maps_mylar_types(self):
        self.mylar_types([("t", "TPB"), ("g", "GN"), ("h", "HC"), ("o", "One-Shot"), ("p", "Print"),
                          ("d", "Digital"), ("n", None)])
        self.assertEqual(self.cat.import_formats(self.mylar), 9)  # the fixture's A and B too
        self.assertEqual({cid: self.fmt(cid) for cid in "tghopdnA"},
                         {"t": ("trade", "mylar"), "g": ("gn", "mylar"), "h": ("hc", "mylar"), "o": ("oneshot", "mylar"),
                          "p": ("issues", "mylar"), "d": ("issues", "mylar"), "n": ("issues", "mylar"),
                          "A": ("issues", "mylar")})

    def test_import_skips_series_you_set(self):
        self.mylar_types([("t", "TPB")])
        c = sqlite3.connect(self.cat.path)
        c.execute("update series set format = 'issues', format_source = 'you' where comic_id = 't'")
        c.commit()
        c.close()
        self.cat.import_formats(self.mylar)
        self.assertEqual(self.fmt("t"), ("issues", "you"))

    def test_import_runs_on_an_edited_catalogue(self):
        self.mylar_types([("t", "TPB")])
        self.cat.set_series_fields("A", {"name": "Renamed A"})
        before = self.cat.series_detail("A")
        self.cat.import_formats(self.mylar)
        self.assertEqual(self.fmt("t"), ("trade", "mylar"))
        after = self.cat.series_detail("A")
        self.assertEqual({k: v for k, v in after.items() if k not in ("format", "trades")},
                         {k: v for k, v in before.items() if k not in ("format", "trades")})

    def test_missing_mylar_db_raises(self):
        with self.assertRaises(catalogue.CatalogueError):
            self.cat.import_formats(os.path.join(self.tmp.name, "nope.db"))

    def test_detail_and_shelf_carry_format_and_trades(self):
        d = self.cat.series_detail("A")
        self.assertEqual((d["format"], d["trades"]), ("issues", "show"))
        row = next(r for r in self.cat.shelf(TODAY, True) if r["comic_id"] == "A")
        self.assertEqual((row["format"], row["trades"]), ("issues", "show"))

    def test_import_once(self):
        self.mylar_types([])
        feed = Activity()
        catalogue.import_formats_once(self.cat, self.mylar, feed)
        self.assertTrue(self.cat.settings_get("formats_imported", False))
        catalogue.import_formats_once(self.cat, os.path.join(self.tmp.name, "nope.db"), feed)  # already done: no read
        lines = [e["msg"] for e in feed.since(0)]
        self.assertEqual(len(lines), 1)
        self.assertIn("Formats read from Mylar for", lines[0])

    def test_import_once_failure_says_so_and_retries_later(self):
        feed = Activity()
        catalogue.import_formats_once(self.cat, os.path.join(self.tmp.name, "nope.db"), feed)
        self.assertFalse(self.cat.settings_get("formats_imported", False))
        self.assertIn("Couldn't read formats from Mylar", feed.since(0)[0]["msg"])


class TestTradeIssueDicts(CatalogueCase):
    def test_missing_issues_carry_format_and_count(self):
        c = sqlite3.connect(self.cat.path)
        c.execute("update series set format = 'trade' where comic_id = 'A'")
        c.commit()
        c.close()
        out = self.cat.missing_issues("A", "wanted", True, TODAY)
        mains = [i for i in out if not i["annual"]]
        self.assertTrue(mains)
        self.assertEqual({(i["format"], i["series"]) for i in mains}, {("trade", "Series A")})
        self.assertEqual({i["count"] for i in out}, {self.main_count("A")})
        info = self.cat.filing_info("A", mains[0]["issue_id"], 0)
        self.assertEqual((info["format"], info["count"]), ("trade", self.main_count("A")))

    def main_count(self, cid):
        c = sqlite3.connect(self.cat.path)
        try:
            return c.execute("select count(*) from issues where comic_id = ? and annual = 0", (cid,)).fetchone()[0]
        finally:
            c.close()


class TestSiblingTrades(CatalogueCase):
    def add_trade(self, cid, name, status="Wanted", pub="Marvel", have=False):
        self.cat.add_series(cid, name, "2018", pub, "q:\\" + cid, None)
        self.cat.add_cv_issues(cid, [dict(issue_id=cid + "1", number="1", cover_date="2018-01-01", store_date=None,
                                         cover_url=None, name=None)], now=1.0)
        c = sqlite3.connect(self.cat.path)
        c.execute("update series set format = 'trade' where comic_id = ?", (cid,))
        c.execute("update issues set status = ? where comic_id = ?", ("Downloaded" if have else status, cid))
        if have:
            c.execute("update issues set location = 'x.cbz' where comic_id = ?", (cid,))
        c.commit()
        c.close()

    def test_sibling_trades(self):
        self.add_trade("L", "The Unbelievable Gwenpool: Lost In The Plot")
        self.add_trade("H", "Gwenpool, The Unbelievable: Head of M.O.D.O.K.")
        self.add_trade("T", "The Unbelievable Gwenpool: Totally In Continuity", have=True)
        self.add_trade("X", "The Unbelievable Gwenpool: Other Publisher", pub="Elsewhere")
        sib = self.cat.sibling_trades("L", TODAY)
        self.assertEqual([(i["comic_id"], i["format"], i["series"]) for i in sib],
                         [("H", "trade", "Gwenpool, The Unbelievable: Head of M.O.D.O.K.")])
        self.assertEqual(self.cat.sibling_trades("A", TODAY), [])  # not a trade



class TrCV:
    """A fake ComicVine for the trades lookup."""
    def __init__(self, found=None, busy=False):
        self.found, self.busy, self.searched = found or [], busy, []

    def volume_issues(self, vid, priority="user"):
        return [cvi(vid + "-1", "1", "2018-01-01")]

    def volume(self, vid, priority="user"):
        return next(dict(v) for v in self.found if v["volume_id"] == vid)

    def search_volumes(self, name, limit=20, priority="user"):
        self.searched.append(name)
        if self.busy:
            raise comicvine.ComicVineBusy("busy")
        return [dict(v) for v in self.found]


GWEN_TRADES = [dict(volume_id="901", name="The Unbelievable Gwenpool: Lost In The Plot", start_year="2021",
                    publisher="Pub A", issues=1, cover_url="https://cv/l.jpg", deck="Collects #20-25")]


class TestTradesLookup(CatalogueCase):
    def setUp(self):
        super().setUp()
        self.feed = Activity()
        c = sqlite3.connect(self.cat.path)
        c.execute("update series set name = 'The Unbelievable Gwenpool' where comic_id = 'A'")
        c.commit()
        c.close()

    def refresh(self, cv):
        r = catalogue.CatalogueRefresh(self.cat, self.mylar, cv, self.feed, clock=lambda: 1000.0, today=lambda: TODAY,
                                       position=lambda: 3, roots=lambda: (self.tmp.name,))
        r._trades_pass(1000.0)
        return r

    def test_show_caches_and_lists(self):
        self.refresh(TrCV(GWEN_TRADES))
        t = self.cat.trades_of("A")
        self.assertEqual(t["setting"], "show")
        self.assertEqual([v["volume_id"] for v in t["on_comicvine"]], ["901"])
        self.assertNotIn("901", self.cat.comics_info())

    def test_collect_adds_as_wanted_trade(self):
        self.cat.set_series_trades("A", "collect")
        self.refresh(TrCV(GWEN_TRADES))
        self.assertIn("901", self.cat.comics_info())
        self.assertEqual(self.cat.series_detail("901")["format"], "trade")
        self.assertEqual([i["status"] for i in self.cat.missing_issues("901", "wanted", False, TODAY)], ["Wanted"])
        t = self.cat.trades_of("A")
        self.assertEqual(([v["comic_id"] for v in t["in_catalogue"]], t["on_comicvine"]), (["901"], []))

    def test_hidden_trades_stay_out(self):
        self.cat.hide_trade("A", "901", True)
        self.cat.set_series_trades("A", "collect")
        self.refresh(TrCV(GWEN_TRADES))
        self.assertNotIn("901", self.cat.comics_info())
        self.assertEqual((self.cat.trades_of("A")["on_comicvine"], self.cat.trades_of("A")["hidden"]), ([], 1))
        self.assertEqual([v["volume_id"] for v in self.cat.trades_of("A")["hidden_trades"]], ["901"])
        self.cat.hide_trade("A", "901", False)
        self.assertEqual(self.cat.trades_of("A")["hidden"], 0)

    def test_off_series_never_looked_up_and_five_per_pass(self):
        c = sqlite3.connect(self.cat.path)
        for n in range(8):
            c.execute("insert into series (comic_id, name, year, publisher) values (?, ?, '2020', 'Pub A')",
                      ("Z%d" % n, "Z%d" % n))
        c.execute("update series set trades = 'off' where comic_id = 'A'")
        c.commit()
        c.close()
        cv = TrCV()
        self.refresh(cv)
        self.assertEqual(len(cv.searched), catalogue.TRADES_PER_PASS)
        self.assertNotIn("The Unbelievable Gwenpool", cv.searched)

    def test_busy_leaves_series_unchecked(self):  # Review Focus 5
        cv = TrCV(busy=True)
        self.refresh(cv)
        self.assertEqual(len(cv.searched), 1)
        c = sqlite3.connect(self.cat.path)
        self.assertEqual(c.execute("select count(*) from series where trades_checked_at is not null").fetchone()[0], 0)
        c.close()


class TestGalleryTrades(CatalogueCase):
    def test_gallery_rows_carry_format_count_and_volume(self):
        c = sqlite3.connect(self.cat.path)
        c.execute("update series set format = 'trade' where comic_id = 'A'")
        c.execute("update issues set trade_volume = 5 where comic_id = 'A' and issue_id = 'a1'")
        c.commit()
        c.close()
        rows = self.cat.gallery("A", TODAY, True)
        a1 = next(i for i in rows if i["issue_id"] == "a1")
        self.assertEqual((a1["format"], a1["trade_volume"]), ("trade", 5))
        self.assertEqual({i["count"] for i in rows}, {sum(1 for i in rows if not i["annual"])})
        self.assertEqual({i["format"] for i in rows if i["annual"]}, {"issues"})



class TestStripStateAndParents(CatalogueCase):
    """Final review: the strip's have/wanted comes from the files on disk; a trade run is never a parent."""
    def add(self, cid, name, year, fmt, status="Wanted"):
        c = sqlite3.connect(self.cat.path)
        c.execute("insert into series (comic_id, name, year, publisher, format) values (?, ?, ?, 'Pub A', ?)",
                  (cid, name, year, fmt))
        c.execute("insert into issues (issue_id, comic_id, series_name, number, int_number, status, issue_date, annual, "
                  "deleted, source) values (?, ?, ?, '1', 1, ?, ?, 0, 0, 'cv')", (cid + "1", cid, name, status, year + "-01-01"))
        c.commit()
        c.close()

    def test_have_from_files(self):
        c = sqlite3.connect(self.cat.path)
        c.execute("update series set name = 'Gwen' where comic_id = 'A'")
        c.commit()
        c.close()
        self.add("T", "Gwen: The Book", "2021", "trade")
        c = sqlite3.connect(self.cat.path)
        c.execute("insert into meta (key, value) values ('library_indexed_at', '1') on conflict do nothing")
        c.execute("insert into files (key, path, comic_id, issue_id, annual, kind) values ('k', 'x.cbz', 'T', 'T1', 0, 'digital')")
        c.commit()
        c.close()
        [t] = self.cat.trades_of("A")["in_catalogue"]
        self.assertEqual((t["have"], t["wanted"]), (1, 0))

    def test_trade_run_is_not_a_parent(self):
        self.add("W3", "Walking", "2003", "issues")
        self.add("W4", "Walking", "2004", "trade")
        self.add("N", "Walking: Negan", "2017", "trade")
        self.assertEqual([t["comic_id"] for t in self.cat.trades_of("W3")["in_catalogue"]], ["N"])
        self.assertEqual(self.cat.trades_of("W4")["in_catalogue"], [])



class TestCollectOnlyTrades(TestTradesLookup):
    """Final review: Collect adds only what looks collected, keeps ComicVine's guess, and catches up on later passes."""
    MIXED = GWEN_TRADES + [dict(volume_id="902", name="The Unbelievable Gwenpool: Urban Legends", start_year="2021",
                                publisher="Pub A", issues=20, cover_url=None, deck="An anthology series")]

    def test_collect_skips_non_trades_and_keeps_the_guess(self):
        self.cat.set_series_trades("A", "collect")
        self.refresh(TrCV(self.MIXED))
        have = self.cat.comics_info()
        self.assertIn("901", have)
        self.assertNotIn("902", have)
        c = sqlite3.connect(self.cat.path)
        self.assertEqual(c.execute("select format, format_source from series where comic_id = '901'").fetchone(),
                         ("trade", "cv"))
        c.close()
        self.assertEqual([v["volume_id"] for v in self.cat.trades_of("A")["on_comicvine"]], ["902"])  # Add by hand

    def test_collect_set_later_catches_up_without_a_new_lookup(self):
        self.refresh(TrCV(self.MIXED))           # Show: looked up, nothing added
        self.assertNotIn("901", self.cat.comics_info())
        self.cat.set_series_trades("A", "collect")
        cv = TrCV(self.MIXED)
        self.refresh(cv)
        self.assertEqual(cv.searched, [n for n in cv.searched if n != "The Unbelievable Gwenpool"])
        self.assertIn("901", self.cat.comics_info())
