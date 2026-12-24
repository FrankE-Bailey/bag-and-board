import os
import tempfile
import unittest

import catalogue
import editing
from editing import EditError, Editor
from journal import Journal
import store
from tests.fakes import make_fixture_db


class EditorCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = self.tmp.name
        self.root = os.path.join(t, "Comics")
        self.a, self.b = os.path.join(self.root, "Pub", "A"), os.path.join(self.root, "Pub", "B")
        for d in (self.a, self.b, os.path.join(t, "Comics2", "X"), os.path.join(t, "Elsewhere")):
            os.makedirs(d)
        mylar = os.path.join(t, "mylar.db")
        make_fixture_db(mylar)
        self.cat = catalogue.Catalogue(os.path.join(t, "app.db"))
        self.cat.sync_from_mylar(mylar)
        self.sql("update series set location = ? where comic_id = 'A'", self.a)
        self.sql("update series set location = ? where comic_id = 'B'", self.b)
        self.pos = 3
        self.wakes = 0
        self.journal = Journal(self.cat.path, revert=lambda changes: self.ed.revert(changes))
        self.ed = Editor(self.cat, self.journal, lambda: self.pos, lambda: (self.root,), self.wake)

    def tearDown(self):
        self.tmp.cleanup()

    def wake(self):
        self.wakes += 1

    def sql(self, q, *args):
        c = store.open_db(self.cat.path)
        try:
            with c:
                return c.execute(q, args).fetchall()
        finally:
            c.close()

    def status(self, iid, annual=0):
        return self.sql("select status from issues where issue_id = ? and annual = ?", iid, annual)[0][0]

    def refused(self, code, fn, *args):
        with self.assertRaises(EditError) as cm:
            fn(*args)
        self.assertEqual(cm.exception.status, code, str(cm.exception))
        return str(cm.exception)


class TestEditor(EditorCase):
    def test_closed_below_position_3(self):
        self.pos = 2
        self.assertEqual(self.refused(409, self.ed.set_issues, "A", [("a2", 0)], "Skipped"), editing.CLOSED)
        self.assertEqual(self.refused(409, self.ed.set_series, "A", {"paused": True}), "Editing opens at position 3")
        self.assertEqual(self.status("a2"), "Wanted")
        self.assertFalse(self.cat.settings_get("catalogue_edited", False))

    def test_bulk_skip_is_one_batch(self):
        got = self.ed.set_issues("A", [("a2", 0), ("aa1", 1)], "Skipped")
        self.assertEqual(got["changed"], 2)
        [b] = self.journal.batches()
        self.assertEqual((b["id"], b["kind"], b["title"]), (got["batch"], "edit", "Skipped 2 issues of Series A (2020)"))
        got = self.ed.set_issues("A", [("a2", 0)], "Wanted")
        self.assertEqual(self.journal.batches()[0]["title"], "Wanted 1 issue of Series A (2020)")

    def test_no_change_no_batch(self):
        self.assertEqual(self.ed.set_issues("A", [("a3", 0)], "Skipped"), {"changed": 0, "batch": None})
        self.assertEqual(self.journal.batches(), [])

    def test_first_edit_sets_the_mark(self):
        self.ed.set_issues("A", [("a2", 0)], "Skipped")
        self.assertTrue(self.cat.settings_get("catalogue_edited", False))

    def test_pause_and_resume(self):
        got = self.ed.set_series("A", {"paused": True})
        self.assertTrue(got["series"]["paused"])
        self.assertEqual(self.journal.batches()[0]["title"], "Paused Series A (2020)")
        self.ed.set_series("A", {"paused": False})
        self.assertEqual(self.journal.batches()[0]["title"], "Resumed Series A (2020)")
        self.assertFalse(self.cat.series_detail("A")["paused"])
        self.ed.set_series("A", {"skip_annuals": True})
        self.assertEqual(self.journal.batches()[0]["title"], "Skipping annuals of Series A (2020)")

    def test_rename_and_undo(self):
        got = self.ed.set_series("A", {"name": " Series Alpha ", "year": 2021, "publisher": "Pub A"})
        self.assertEqual((got["series"]["name"], got["series"]["year"]), ("Series Alpha", "2021"))
        self.assertEqual(self.journal.batches()[0]["title"], "Edited Series A (2020): name, start year")
        self.assertEqual(self.journal.undo(got["batch"]), [])
        d = self.cat.series_detail("A")
        self.assertEqual((d["name"], d["year"]), ("Series A", "2020"))

    def test_folder_must_exist_under_a_root(self):
        t = self.tmp.name
        for bad in (os.path.join(self.root, "Pub", "Nope"), os.path.join(t, "Elsewhere"),
                    os.path.join(t, "Comics2", "X"), self.root, ""):
            self.refused(400, self.ed.set_series, "A", {"location": bad})
        new = os.path.join(self.root, "Pub", "A2")
        os.makedirs(new)
        self.assertEqual(self.ed.set_series("A", {"location": new})["series"]["location"], new)

    def test_folder_used_by_another_series_refused(self):
        msg = self.refused(409, self.ed.set_series, "A", {"location": self.b.upper() + os.sep})
        self.assertIn("Series B", msg)
        self.assertEqual(self.cat.series_detail("A")["location"], self.a)
        self.assertEqual(self.ed.set_series("A", {"location": self.a})["batch"], None)  # its own folder: no change

    def test_folder_change_and_its_undo_wake_the_index(self):
        new = os.path.join(self.root, "Pub", "A2")
        os.makedirs(new)
        b = self.ed.set_series("A", {"location": new})["batch"]
        self.assertEqual(self.wakes, 1)
        self.ed.set_series("A", {"paused": True})
        self.assertEqual(self.wakes, 1)
        self.assertEqual(self.journal.undo(b), [])
        self.assertEqual((self.cat.series_detail("A")["location"], self.wakes), (self.a, 2))

    def test_bad_values_refused(self):
        self.refused(400, self.ed.set_issues, "A", [("a2", 0)], "Ignored")
        self.refused(400, self.ed.set_issues, "A", [], "Skipped")
        self.refused(400, self.ed.set_issues, "A", [("zz", 0)], "Skipped")
        self.refused(404, self.ed.set_issues, "nope", [("a2", 0)], "Skipped")
        self.refused(404, self.ed.set_series, "nope", {"paused": True})
        for body in ({"year": "19"}, {"year": 2200}, {"name": "  "}, {"name": "x" * 201}, {"publisher": "p" * 101},
                     {"have": 3}, {}, {"paused": "yes"}, {"paused": True, "name": "X"}):
            self.refused(400, self.ed.set_series, "A", body)
        self.assertEqual(self.journal.batches(), [])
        self.ed.set_series("A", {"year": ""})
        self.assertIsNone(self.cat.series_detail("A")["year"])


class TestAtomicAndBatched(EditorCase):
    def test_edit_and_its_history_are_one_write(self):
        self.sql("drop table journal")  # the history can't be written: the edit mustn't land either
        with self.assertRaises(Exception):
            self.ed.set_issues("A", [("a2", 0)], "Skipped")
        self.assertEqual(self.status("a2"), "Wanted")
        self.assertFalse(self.cat.settings_get("catalogue_edited", False))
        self.assertEqual(self.sql("select count(*) from journal_batches")[0][0], 0)

    def test_undoing_a_big_bulk_edit_is_one_transaction(self):
        from unittest import mock
        c = store.open_db(self.cat.path)
        with c:
            c.executemany("insert into issues (issue_id, comic_id, series_name, number, int_number, status, annual, "
                          "deleted, source) values (?, 'A', 'Series A', ?, ?, 'Wanted', 0, 0, 'mylar')",
                          [("x%d" % n, str(100 + n), (100 + n) * 1000) for n in range(300)])
        c.close()
        b = self.ed.set_issues("A", [("x%d" % n, 0) for n in range(300)], "Skipped")["batch"]
        with mock.patch.object(store, "open_db", wraps=store.open_db) as opened:
            self.assertEqual(self.journal.undo(b), [])
        self.assertLessEqual(opened.call_count, 6)
        self.assertEqual(self.sql("select count(*) from issues where issue_id like 'x%' and status = 'Wanted'")[0][0],
                         300)


class TestFormatAndTrades(EditorCase):
    def fmt(self):
        return tuple(self.sql("select format, format_source, trades from series where comic_id = 'A'")[0])

    def test_format_edit_and_undo(self):
        before = self.fmt()
        got = self.ed.set_series("A", {"format": "trade"})
        self.assertEqual(self.fmt()[:2], ("trade", "you"))
        self.assertEqual(got["series"]["format"], "trade")
        [b] = self.journal.batches()
        self.assertEqual(b["title"], "Edited Series A (2020): format")
        self.assertEqual(self.journal.undo(got["batch"]), [])
        self.assertEqual(self.fmt(), before)

    def test_trades_setting_and_undo(self):
        got = self.ed.set_series("A", {"trades": "collect"})
        self.assertEqual(self.journal.batches()[0]["title"], "Trades collected for Series A (2020)")
        self.ed.set_series("A", {"trades": "off"})
        self.assertEqual(self.journal.batches()[0]["title"], "Trades off for Series A (2020)")
        self.ed.set_series("A", {"trades": "show"})
        self.assertEqual(self.journal.batches()[0]["title"], "Trades shown for Series A (2020)")
        self.journal.undo(self.journal.batches()[0]["id"])
        self.assertEqual(self.fmt()[2], "off")
        self.assertEqual(got["series"]["trades"], "collect")

    def test_bad_values(self):
        self.assertIn("Format must be one of", self.refused(400, self.ed.set_series, "A", {"format": "comic"}))
        self.refused(400, self.ed.set_series, "A", {"trades": "maybe"})
        self.refused(400, self.ed.set_series, "A", {"trades": True})
        self.pos = 2
        self.refused(409, self.ed.set_series, "A", {"format": "trade"})
        self.refused(409, self.ed.set_series, "A", {"trades": "off"})
