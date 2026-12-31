"""What to read next, beside Continue reading: a pile the person makes, "Not now" for a series, and a pick at random."""
import random
import time

import store


class Pile:
    def __init__(self, db_path: str, clock=time.time):
        self.db_path, self.clock = db_path, clock

    def _q(self, fn, write=False):
        c = store.open_db(self.db_path)
        try:
            if write:
                with c:
                    return fn(c)
            return fn(c)
        finally:
            c.close()

    # --- the pile
    def add(self, issues) -> int:
        """Put issues (comic_id, issue_id, annual) at the bottom, in the order given; how many weren't there yet. One that
        was there but has been read since goes back on."""
        def w(c):
            now, n = self.clock(), 0
            last = c.execute("select coalesce(max(place), 0) from pile").fetchone()[0]
            for cid, iid, a in issues:
                k = (str(cid), str(iid), 1 if a else 0)
                if c.execute("select 1 from pile p where p.comic_id = ? and p.issue_id = ? and p.annual = ? and not exists "
                             "(%s)" % _READ, k).fetchone():
                    continue
                last, n = last + 1, n + 1
                c.execute("insert or replace into pile (comic_id, issue_id, annual, place, at) values (?, ?, ?, ?, ?)", k + (last, now))
            return n
        return self._q(w, write=True)

    def remove(self, comic_id, issue_id, annual) -> bool:
        return self._q(lambda c: c.execute("delete from pile where comic_id = ? and issue_id = ? and annual = ?",
                                           (str(comic_id), str(issue_id), 1 if annual else 0)).rowcount > 0, write=True)

    def top(self, comic_id, issue_id, annual) -> bool:
        return self._q(lambda c: c.execute("update pile set place = (select min(place) - 1 from pile) where comic_id = ? and issue_id = ? "
                                           "and annual = ?", (str(comic_id), str(issue_id), 1 if annual else 0)).rowcount > 0, write=True)

    def items(self, shelf) -> list:
        """The pile, top first: what has a file, and hasn't been finished since it was put there."""
        rows = self._q(lambda c: c.execute(
            "select p.comic_id, p.issue_id, p.annual, r.page, r.pages, r.updated > p.at, r.finished from pile p left join reading r on "
            "r.comic_id = p.comic_id and r.issue_id = p.issue_id and r.annual = p.annual where not exists (%s) order by p.place" % _READ).fetchall())
        out = []
        for cid, iid, a, page, pages, since, done in rows:
            f = shelf.issue_copy(cid, iid, a)
            if f is not None:
                out.append(dict(key=f["key"], label=f["label"], comic_id=cid, issue_id=iid, annual=bool(a),
                                progress=round((page + 1) / pages, 2) if pages and (since or not done) else None))
        return out

    # --- Not now
    def not_now(self, comic_id, undo: bool = False) -> None:
        """Keep a series out of Continue reading until it's opened again."""
        def w(c):
            c.execute("delete from not_now where comic_id = ?", (str(comic_id),))
            if not undo:
                c.execute("insert into not_now (comic_id, at) values (?, ?)", (str(comic_id), self.clock()))
        self._q(w, write=True)

    def hidden(self) -> dict:
        return dict(self._q(lambda c: c.execute("select comic_id, at from not_now").fetchall()))

    # --- Surprise me
    def surprise(self, shelf, series=None, rng=random):
        """The first unread issue here of a series picked at random, among `series` (all of them when None); None when there's
        nothing unread."""
        ids = sorted(r[0] for r in self._q(lambda c: c.execute(
            "select distinct f.comic_id from files f where f.issue_id is not null and f.variant is null and not exists (select 1 from reading r "
            "where r.comic_id = f.comic_id and r.issue_id = f.issue_id and r.annual = f.annual and r.finished = 1)").fetchall()))
        if series is not None:
            wanted = {str(s) for s in series}
            ids = [i for i in ids if i in wanted]
        if not ids:
            return None
        cid = rng.choice(ids)
        done = {(r[0], r[1]) for r in self._q(lambda c: c.execute(
            "select issue_id, annual from reading where comic_id = ? and finished = 1", (cid,)).fetchall())}
        f = next((f for f in shelf.series_issues(cid) if (f["issue_id"], f["annual"]) not in done), None)
        return f and dict(key=f["key"], label=f["label"], comic_id=cid, issue_id=f["issue_id"], annual=bool(f["annual"]))


_READ = "select 1 from reading x where x.comic_id = p.comic_id and x.issue_id = p.issue_id and x.annual = p.annual and x.finished = 1 and x.updated > p.at"
