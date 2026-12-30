"""How many pages each comic has, for the cards: counted once from the archive's list of contents, one file at a time on a
thread of its own, and again only when the file changes. A series somebody opens is counted first. Only ever reads."""
import logging
import os
import threading
import time

import store

log = logging.getLogger("mylar-airdcpp")

REST = 1  # seconds of rest for each second of reading, so the library's drive stays free for everything else
IDLE = 600  # seconds between looks for files that are new or changed
START_AFTER = 60


class PageCounter:
    def __init__(self, db_path, count, sleep=time.sleep):
        self.db_path, self.count, self.sleep = db_path, count, sleep
        self._first = []  # series opened lately, the last one first
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._trouble = set()  # (key, size, mtime) that couldn't be read: not again until a restart

    def _q(self, sql, args=(), write=False):
        c = store.open_db(self.db_path)
        try:
            if write:
                with c:
                    return c.execute(sql, args)
            return c.execute(sql, args).fetchall()
        finally:
            c.close()

    def first(self, comic_id) -> None:
        """Count this series' comics before the rest."""
        with self._lock:
            self._first = [comic_id] + [x for x in self._first if x != comic_id][:9]
        self._wake.set()

    def pending(self, comic_id=None) -> list:
        return [r for r in self._q(
            "select f.key, f.path, coalesce(f.size, 0), coalesce(f.mtime, 0) from files f where (? is null or f.comic_id = ?) "
            "and not exists (select 1 from page_counts p where p.key = f.key and p.size = coalesce(f.size, 0) "
            "and p.mtime = coalesce(f.mtime, 0)) order by f.key", (comic_id, comic_id)) if (r[0], r[2], r[3]) not in self._trouble]

    def _one(self, key, path, size, mtime) -> bool:
        if not os.path.isfile(path):  # gone, or its drive is away
            return False
        try:
            n = self.count(path)
        except Exception:  # noqa: BLE001 - whatever is wrong with one comic, the others still get theirs
            self._trouble.add((key, size, mtime))
            return False
        self._q("insert or replace into page_counts (key, size, mtime, pages) values (?, ?, ?, ?)", (key, size, mtime, n), write=True)
        return True

    def _opened(self) -> int:
        """Count the series somebody opened, without resting; how many files."""
        n = 0
        while True:
            with self._lock:
                if not self._first:
                    return n
                cid = self._first.pop(0)
            n += sum(self._one(*r) for r in self.pending(cid))

    def run_once(self) -> int:
        """Count every file not counted yet; how many."""
        n = 0
        while True:
            n += self._opened()
            for r in self.pending():
                t = time.monotonic()
                n += self._one(*r)
                self.sleep(REST * (time.monotonic() - t))
                if self._first:
                    break
            else:
                return n

    def start(self):
        threading.Thread(target=self._loop, daemon=True, name="page-counts").start()

    def _loop(self):
        self._wake.wait(START_AFTER)
        while True:
            self._wake.clear()
            try:
                n = self.run_once()
                if n:
                    log.info("page counts: %d comics counted", n)
            except Exception:  # noqa: BLE001 - never stop the thread
                log.exception("counting pages failed")
            self._wake.wait(IDLE)
