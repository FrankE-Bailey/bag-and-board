"""Daily copies of the app database (spec 1): SQLite's online backup, checked, kept 7 days plus 4 weeks."""
import datetime as dt
import logging
import os
import re
import sqlite3
import threading
import time

log = logging.getLogger("mylar-airdcpp")

NAME = re.compile(r"^app-(\d{4})-(\d{2})-(\d{2})-(\d{2})(\d{2})\.db$")
KEEP_DAYS, KEEP_WEEKS = 7, 4
DAILY_AT = dt.time(3, 0)
CHECK_EVERY = 600  # seconds between "is a backup due?" checks


class BackupError(Exception):
    pass


def _integrity(path: str) -> str:
    c = sqlite3.connect(path)
    try:
        return c.execute("pragma integrity_check").fetchone()[0]
    finally:
        c.close()


def _when(name: str):
    m = NAME.match(name)
    return dt.datetime(*map(int, m.groups())) if m else None


def backup_now(db_path: str, folder: str, now: dt.datetime) -> dict:
    """Copy db_path into folder as app-YYYY-MM-DD-HHMM.db and check the copy. {path, size, at}."""
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, now.strftime("app-%Y-%m-%d-%H%M.db"))
    src = sqlite3.connect(db_path, timeout=30)
    try:
        dst = sqlite3.connect(path)
        try:
            src.backup(dst)
        finally:
            dst.close()
    finally:
        src.close()
    ok = _integrity(path)
    if ok != "ok":
        os.remove(path)
        raise BackupError("the copy failed its integrity check (%s); it was deleted" % ok)
    return {"path": path, "size": os.path.getsize(path), "at": now}


def _backups(folder: str) -> list:
    try:
        names = os.listdir(folder)
    except OSError:
        return []
    return sorted(((w, n) for n in names for w in [_when(n)] if w), reverse=True)


def newest(folder: str):
    """{path, size, at} of the newest backup in folder, or None."""
    b = _backups(folder)
    if not b:
        return None
    at, n = b[0]
    p = os.path.join(folder, n)
    return {"path": p, "size": os.path.getsize(p), "at": at}


def prune(folder: str, now: dt.datetime) -> list:
    """Delete backups beyond the newest of each of the last 7 days that have one and the newest of each of the
    4 ISO weeks before the current week. Returns the deleted paths. Only app-…​.db files are touched."""
    keep, days = set(), []
    for at, n in _backups(folder):
        if at.date() not in days and len(days) < KEEP_DAYS:
            days.append(at.date())
            keep.add(n)
    this_week = now.date() - dt.timedelta(days=now.weekday())
    for w in range(1, KEEP_WEEKS + 1):
        start = this_week - dt.timedelta(weeks=w)
        inweek = [n for at, n in _backups(folder) if start <= at.date() < start + dt.timedelta(days=7)]
        if inweek:
            keep.add(inweek[0])
    gone = []
    for _, n in _backups(folder):
        if n not in keep:
            p = os.path.join(folder, n)
            try:
                os.remove(p)
                gone.append(p)
            except OSError as e:
                log.warning("couldn't delete old backup %s: %s", p, e)
    return gone


def due(now: dt.datetime, newest_at) -> bool:
    """A backup is due when there is none, the newest is over 24 h old, or it's past 03:00 and none since 03:00."""
    if newest_at is None or now - newest_at > dt.timedelta(hours=24):
        return True
    today_at = dt.datetime.combine(now.date(), DAILY_AT)
    return now >= today_at and newest_at < today_at


class Scheduler:
    def __init__(self, db_path: str, folder_fn, feed, clock=dt.datetime.now, sleep=time.sleep):
        self.db_path, self.folder_fn, self.feed, self.clock, self.sleep = db_path, folder_fn, feed, clock, sleep
        self.lock = threading.Lock()
        self.last_error = None

    def run_once(self, force: bool = False):
        """Back up if due (or forced); say what happened. Returns the backup dict or None."""
        with self.lock:
            folder, now = self.folder_fn(), self.clock()
            n = newest(folder)
            if not force and not due(now, n["at"] if n else None):
                return None
            try:
                out = backup_now(self.db_path, folder, now)
                gone = prune(folder, now)
            except (OSError, sqlite3.Error, BackupError) as e:
                msg = "Backup failed: %s" % e
                if msg != self.last_error:
                    self.feed.add("backup", msg, level="error", event="backup_failed")
                self.last_error = msg
                return None
            self.last_error = None
            self.feed.add("backup", "Backed up the app database (%.1f MB)%s" % (
                out["size"] / 1048576, "; removed %d old backup%s" % (len(gone), "" if len(gone) == 1 else "s")
                if gone else ""))
            return out

    def start(self):
        def loop():
            while True:
                try:
                    self.run_once()
                except Exception:  # noqa: BLE001 - the backup thread never dies
                    log.exception("backup check failed")
                self.sleep(CHECK_EVERY)
        threading.Thread(target=loop, name="backups", daemon=True).start()
