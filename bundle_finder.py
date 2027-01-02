"""Possible bundles: comic files that look like they hold several issues (chapters c001, c002... in their page names, or
a range in the file name), for a person to confirm on the Possible bundles page.

Only series with a missing issue matter: that's where a bundle would fill a gap. Their files' page names are read once, slowly, on a thread; only an archive's index is read and nothing in it
is ever changed. A file is looked at again only when it changes."""
import logging
import os
import threading
import time
import zipfile

import bundles
import catalogue
import library
import store

log = logging.getLogger(__name__)
PAUSE = 0.25  # seconds between files, so the drives stay free for everything else
START_AFTER = 60
IDLE = 1800  # seconds between looks for files that are new or changed


def page_names(path: str) -> list:
    """The names in a comic archive, from its index; [] for a kind that isn't read or a file that can't be."""
    try:
        if zipfile.is_zipfile(path):
            with zipfile.ZipFile(path) as z:
                return z.namelist()
    except (OSError, ValueError, zipfile.BadZipFile):
        return []
    return library._unrar_names(path) if path.lower().endswith((".cbr", ".cbz")) else []


class BundleFinder:
    def __init__(self, db_path, names=page_names, sleep=time.sleep, exists=os.path.isfile):
        self.db_path, self.names, self.sleep, self.exists = db_path, names, sleep, exists

    def _q(self, sql, args=(), write=False):
        c = store.open_db(self.db_path)
        try:
            if write:
                with c:
                    return c.execute(sql, args)
            return c.execute(sql, args).fetchall()
        finally:
            c.close()

    # one row per matched issue file, not marked as a bundle yet, of a series numbered by issues that misses one
    _FILES = ("from files f join series s on s.comic_id = f.comic_id left join bundle_guesses g on g.key = f.key "
              "where f.issue_id is not null and f.variant is null and f.annual = 0 and s.format = 'issues' "
              "and not exists (select 1 from bundle_specs b where b.key = f.key) and f.comic_id in ("
              "select i.comic_id from issues i where i.annual = 0 and i.deleted = 0 and not exists (select 1 from files h "
              "where h.comic_id = i.comic_id and h.issue_id = i.issue_id and h.annual = 0 and h.variant is null)) ")
    _STALE = "and (g.key is null or g.size <> coalesce(f.size, 0) or g.mtime <> coalesce(f.mtime, 0)) "

    def pending(self) -> list:
        return self._q("select f.key, f.path, coalesce(f.size, 0), coalesce(f.mtime, 0) " + self._FILES + self._STALE +
                       "order by f.seen_at desc")

    def check(self, key, path, size, mtime):
        """Read one file's page names and remember the range they suggest ('' for none)."""
        spec = bundles.suggest(os.path.basename(path), self.names(path)) or ""
        self._q("insert or replace into bundle_guesses (key, size, mtime, spec, dismissed) values (?, ?, ?, ?, 0)",
                (key, size, mtime, spec), write=True)
        return spec

    def run_once(self) -> int:
        """Look at every file not looked at yet; how many."""
        n = 0
        for key, path, size, mtime in self.pending():
            if not self.exists(path):
                continue
            self.check(key, path, size, mtime)
            n += 1
            if n % 1000 == 0:
                self._said(n)
            self.sleep(PAUSE)
        return n

    def waiting(self) -> list:
        """The files to ask about, by series: {key, name, path, comic_id, issue_id, series, year, number, spec, holds (issue
        numbers), new (those with no file of their own)}. A range without the file's own issue, or one that adds no
        issue you're missing, isn't worth asking about; nor is a manga volume's, whose chapters aren't issues."""
        def work():
            c = store.open_db(self.db_path)
            try:
                return self._waiting(c)
            finally:
                c.close()
        return [dict(f) for f in store.remembered(self.db_path, "bundles_waiting", work)]

    def _waiting(self, c) -> list:
        out = []
        for key, path, cid, iid, series, year, publisher, spec in c.execute(
                "select f.key, f.path, f.comic_id, f.issue_id, s.name, s.year, s.publisher, g.spec " + self._FILES +
                "and g.spec <> '' and g.dismissed = 0 order by lower(s.name), f.path").fetchall():
            if catalogue.manga_publisher(publisher):
                continue
            spans = bundles.parse(spec)
            held = [(i, n, had) for i, n, had in c.execute(
                "select i.issue_id, i.number, exists (select 1 from files f where f.comic_id = i.comic_id and f.issue_id = i.issue_id "
                "and f.annual = 0 and f.variant is null) or exists (select 1 from bundles b where b.comic_id = i.comic_id "
                "and b.issue_id = i.issue_id and b.annual = 0) from issues i where i.comic_id = ? and i.annual = 0 and i.deleted = 0 "
                "order by i.int_number, i.rowid", (cid,)) if bundles.covers(spans, n)]
            new = [str(n) for _, n, had in held if not had]
            if iid not in [i for i, _, _ in held] or not new:
                continue
            out.append(dict(key=key, name=os.path.basename(path), path=path, comic_id=cid, issue_id=iid, series=series, year=year,
                            number=next(str(n) for i, n, _ in held if i == iid), spec=spec, holds=[str(n) for _, n, _ in held], new=new))
        return out

    def _kept(self, sql):
        """_q, its answer remembered until the database changes."""
        return store.remembered(self.db_path, ("finder", sql), lambda: self._q(sql))

    def progress(self) -> dict:
        total = self._kept("select count(*) " + self._FILES)[0][0]
        left = self._kept("select count(*) " + self._FILES + self._STALE)[0][0]
        return dict(checked=total - left, total=total)

    def dismiss(self, key) -> bool:
        return self._q("update bundle_guesses set dismissed = 1 where key = ?", (key,), write=True).rowcount > 0

    def _said(self, n):
        log.info("possible bundles: looked at %d files, %d to confirm", n, len(self.waiting()))

    def start(self):
        threading.Thread(target=self._loop, daemon=True, name="bundle-finder").start()

    def _loop(self):
        self.sleep(START_AFTER)
        while True:
            try:
                n = self.run_once()
                if n:
                    self._said(n)
            except Exception:  # noqa: BLE001 - never stop the thread
                log.exception("the look through page names failed")
            self.sleep(IDLE)
