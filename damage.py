"""The library check: is each comic whole? Every file is tested once, one at a time, on a thread of its own, and again
only when it changes. It is off until started, remembers what it found in the database (a restart carries on), and only
ever reads: nothing in a comic is changed, and nothing is searched for or replaced here."""
import logging
import os
import subprocess
import threading
import time

import filing
import store

log = logging.getLogger("mylar-airdcpp")

REST = 2  # seconds of rest for each second of reading, so the library's drive stays free for everything else
LEAST_REST = 0.25
IDLE = 1800  # seconds between looks for files that are new or changed
START_AFTER = 90


def gently(args, run=subprocess.run, **kw):
    """subprocess.run, below the priority of everything else."""
    kw["creationflags"] = kw.get("creationflags", 0) | getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)
    return run(args, **kw)


def examine(path):
    return filing.wrong_with(path, run=gently)


class LibraryCheck:
    SETTING = "library_check"

    def __init__(self, db_path, cat, examine=examine, sleep=time.sleep, clock=time.time):
        self.db_path, self.cat, self.examine, self.sleep, self.clock = db_path, cat, examine, sleep, clock
        self.now = None  # the file being read
        self._wake = threading.Event()
        self._trouble = set()  # (key, size, mtime) that couldn't be read, for reasons of ours: not again until a restart

    def _q(self, sql, args=(), write=False):
        c = store.open_db(self.db_path)
        try:
            if write:
                with c:
                    return c.execute(sql, args)
            return c.execute(sql, args).fetchall()
        finally:
            c.close()

    def _kept(self, sql, args=()):
        """_q, its answer remembered until the database changes."""
        return store.remembered(self.db_path, ("damage", sql, args), lambda: self._q(sql, args))

    # a check counts for the file as it was then: another size or date is another file
    _CHECKED = ("from files f join file_checks k on k.key = f.key and k.size = coalesce(f.size, 0) "
                "and k.mtime = coalesce(f.mtime, 0) ")

    def running(self) -> bool:
        return bool(self.cat.settings_get(self.SETTING, False))

    def set_running(self, on: bool) -> None:
        self.cat.settings_set(self.SETTING, bool(on))
        if on:
            self._wake.set()

    def pending(self) -> list:
        return [r for r in self._q(
            "select f.key, f.path, coalesce(f.size, 0), coalesce(f.mtime, 0) from files f where not exists (select 1 "
            "from file_checks k where k.key = f.key and k.size = coalesce(f.size, 0) and k.mtime = coalesce(f.mtime, 0)) "
            "order by f.key") if (r[0], r[2], r[3]) not in self._trouble]

    def _test(self, key, path, size, mtime):
        """Read one file whole and remember what's wrong with it, None for nothing. FilingError when that can't be told."""
        self.now = os.path.basename(path)
        try:
            wrong = self.examine(path)
        except (filing.FilingError, OSError, subprocess.SubprocessError):
            self._trouble.add((key, size, mtime))
            raise
        finally:
            self.now = None
        self._q("insert into file_checks (key, size, mtime, wrong, at) values (?, ?, ?, ?, ?) on conflict (key) do update set "
                "left_alone = case when size = excluded.size and mtime = excluded.mtime then left_alone else 0 end, "
                "size = excluded.size, mtime = excluded.mtime, wrong = excluded.wrong, at = excluded.at",
                (key, size, mtime, wrong, self.clock()), write=True)
        return wrong

    def run_once(self) -> int:
        """Test every file not tested yet, for as long as it's switched on; how many."""
        n = 0
        if not self.running():
            return n
        for key, path, size, mtime in self.pending():
            if not self.running():
                break
            if not os.path.isfile(path):  # gone, or its drive is away
                continue
            t = time.monotonic()
            try:
                self._test(key, path, size, mtime)
            except (filing.FilingError, OSError, subprocess.SubprocessError) as e:
                log.warning("library check: %s couldn't be tested: %s", os.path.basename(path), e)
            n += 1
            self.sleep(max(LEAST_REST, REST * (time.monotonic() - t)))
        return n

    def check(self, key):
        """Test one file now, whether or not the check is on: what's wrong with it, or None. KeyError: no such file."""
        r = self._q("select key, path, coalesce(size, 0), coalesce(mtime, 0) from files where key = ?", (key,))
        if not r:
            raise KeyError(key)
        return self._test(*r[0])

    def is_damaged(self, path) -> bool:
        """Whether a sound copy may take this file's place. Said only after reading it again: it goes to the Recycle Bin."""
        r = self._q("select f.key " + self._CHECKED + "where k.wrong is not null and f.path = ?", (path,))
        try:
            return bool(r) and self.check(r[0][0]) is not None
        except (filing.FilingError, OSError, subprocess.SubprocessError, KeyError):
            return False

    def damaged(self, comic_id=None) -> list:
        """The damaged comics still there, by series."""
        rows = self._kept(
            "select f.key, f.path, f.comic_id, f.issue_id, f.annual, f.variant, s.name, s.year, i.number, k.wrong, k.left_alone "
            + self._CHECKED + "left join series s on s.comic_id = f.comic_id left join issues i on i.comic_id = f.comic_id "
            "and i.issue_id = f.issue_id and i.annual = f.annual where k.wrong is not null and (? is null or f.comic_id = ?) "
            "order by lower(coalesce(s.name, f.path)), s.year, i.int_number, f.path", (comic_id, comic_id))
        return [dict(key=key, path=path, name=os.path.basename(path), comic_id=cid, issue_id=iid, annual=bool(annual), variant=variant,
                     series=series, year=year, number=number, wrong=wrong, left=bool(left))
                for key, path, cid, iid, annual, variant, series, year, number, wrong, left in rows if os.path.isfile(path)]

    def leave(self, key, left: bool) -> bool:
        return self._q("update file_checks set left_alone = ? where key = ?", (1 if left else 0, key), write=True).rowcount > 0

    def status(self) -> dict:
        total, size = self._kept("select count(*), coalesce(sum(size), 0) from files")[0]
        checked, done = self._kept("select count(*), coalesce(sum(f.size), 0) " + self._CHECKED)[0]
        untested = sum(1 for r in self._q("select key, coalesce(size, 0), coalesce(mtime, 0) from files") if tuple(r) in self._trouble) \
            if self._trouble else 0
        return dict(running=self.running(), checked=checked, untested=untested, total=total, bytes_left=max(0, size - done), now=self.now,
                    damaged=sum(1 for f in self.damaged() if not f["left"]))

    def start(self):
        threading.Thread(target=self._loop, daemon=True, name="library-check").start()

    def _loop(self):
        self._wake.wait(START_AFTER)
        while True:
            self._wake.clear()
            try:
                n = self.run_once()
                if n:
                    log.info("library check: tested %d files, %d damaged so far", n, self.status()["damaged"])
            except Exception:  # noqa: BLE001 - never stop the thread
                log.exception("the library check failed")
            self._wake.wait(IDLE)
