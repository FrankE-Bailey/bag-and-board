import datetime as dt
import os
import sqlite3
import tempfile
import unittest
from unittest import mock

import backups
from activity import Activity

D = dt.datetime


class TestBackups(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self.tmp.name, "app.db")
        c = sqlite3.connect(self.db)
        c.execute("create table t (x)")
        c.executemany("insert into t values (?)", [(i,) for i in range(50)])
        c.commit()
        c.close()
        self.folder = os.path.join(self.tmp.name, "backups")

    def tearDown(self):
        self.tmp.cleanup()

    def test_backup_has_the_rows(self):
        out = backups.backup_now(self.db, self.folder, D(2026, 12, 24, 9, 5))
        self.assertEqual(os.path.basename(out["path"]), "app-2026-12-24-0905.db")
        c = sqlite3.connect(out["path"])
        self.assertEqual(c.execute("select count(*) from t").fetchone()[0], 50)
        c.close()
        self.assertEqual(out["size"], os.path.getsize(out["path"]))

    def test_integrity_failure_deletes_the_copy(self):
        with mock.patch.object(backups, "_integrity", return_value="row 3 missing from index"):
            with self.assertRaises(backups.BackupError):
                backups.backup_now(self.db, self.folder, D(2026, 12, 24, 9, 5))
        self.assertEqual(os.listdir(self.folder), [])

    def test_prune_keeps_7_days_and_4_weeks(self):
        os.makedirs(self.folder)
        start = D(2026, 11, 13, 4, 0)  # a Friday; 42 days of daily backups, two on the last day
        names = []
        for d in range(42):
            names.append((start + dt.timedelta(days=d)).strftime("app-%Y-%m-%d-%H%M.db"))
        names.append("app-2026-12-24-1500.db")
        names.append("notes.txt")
        for n in names:
            open(os.path.join(self.folder, n), "w").close()
        now = D(2026, 12, 24, 16, 0)
        gone = backups.prune(self.folder, now)
        kept = sorted(os.listdir(self.folder))
        self.assertIn("notes.txt", kept)
        dbs = [k for k in kept if k.endswith(".db")]
        # newest 7 days (one file a day, the newest that day) + newest of each of the 4 ISO weeks before
        # weeks before the current one (Mon 21 Dec): ends 29 Nov, 6 Dec, 13 Dec, 20 Dec (20 Dec is a kept day)
        self.assertEqual(dbs, sorted(["app-2026-11-29-0400.db", "app-2026-12-06-0400.db", "app-2026-12-13-0400.db"]
                                     + ["app-2026-12-%02d-0400.db" % d for d in range(18, 24)]
                                     + ["app-2026-12-24-1500.db"]))
        self.assertEqual(len(gone) + len(dbs), 43)

    def test_due(self):
        due = backups.due
        self.assertTrue(due(D(2026, 12, 24, 1, 0), None))
        self.assertFalse(due(D(2026, 12, 24, 2, 0), D(2026, 12, 23, 5, 0)))     # 21 h old, before 03:00
        self.assertTrue(due(D(2026, 12, 24, 3, 30), D(2026, 12, 23, 5, 0)))     # after 03:00, newest yesterday
        self.assertFalse(due(D(2026, 12, 24, 9, 0), D(2026, 12, 24, 3, 30)))    # already done today
        self.assertTrue(due(D(2026, 12, 24, 2, 0), D(2026, 12, 22, 23, 0)))     # more than 24 h old

    def test_scheduler_runs_once_and_says_so(self):
        feed = Activity()
        s = backups.Scheduler(self.db, lambda: self.folder, feed, clock=lambda: D(2026, 12, 24, 9, 5))
        s.run_once()
        self.assertEqual(len(os.listdir(self.folder)), 1)
        self.assertTrue(any("Backed up" in e["msg"] for e in feed.since(0)))
        s.run_once()  # not due again
        self.assertEqual(len(os.listdir(self.folder)), 1)

    def test_a_failed_backup_is_an_event(self):
        feed = Activity()
        os.makedirs(self.folder, exist_ok=True)
        blocked = os.path.join(self.folder, "not-a-folder")
        with open(blocked, "w") as f:
            f.write("x")
        s = backups.Scheduler(self.db, lambda: blocked, feed, clock=lambda: D(2026, 12, 24, 9, 5))
        s.run_once()
        self.assertEqual([e["event"] for e in feed.since(0) if e["level"] == "error"], ["backup_failed"])

    def test_newest(self):
        self.assertIsNone(backups.newest(self.folder))
        backups.backup_now(self.db, self.folder, D(2026, 12, 24, 9, 5))
        backups.backup_now(self.db, self.folder, D(2026, 12, 24, 10, 0))
        n = backups.newest(self.folder)
        self.assertEqual(n["at"], D(2026, 12, 24, 10, 0))
