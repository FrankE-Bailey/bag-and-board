"""The app's own catalogue of series and issues, kept in data/app.db.

While the app runs side by side with Mylar, the catalogue is copied from mylar.db (Mylar's rows win) and topped up
from ComicVine with issues Mylar doesn't know yet. Its query methods answer exactly as the mylar_db functions of the
same name do, so callers only change where they read from."""
import os
import sqlite3
import time

import mylar_db
import store

EXCLUDED = mylar_db.EXCLUDED
_CANDIDATE = "(location is null or location = '' or status = 'Wanted') and status not in (?, ?)"


class CatalogueError(Exception):
    pass


class Catalogue:
    def __init__(self, path: str):
        self.path = path
        self._conn().close()  # create and migrate now, so a bad path fails at start-up

    def _conn(self):
        try:
            c = store.open_db(self.path)
        except store.StoreError as e:
            raise CatalogueError(str(e)) from e
        c.isolation_level = None  # transactions are begun and committed explicitly
        return c

    def _read(self, fn):
        c = self._conn()
        try:
            return fn(c)
        except sqlite3.Error as e:
            raise CatalogueError(str(e)) from e
        finally:
            c.close()

    # ---------- sync from Mylar ----------

    def sync_from_mylar(self, mylar_path: str) -> dict:
        """Copy Mylar's comics, issues and annuals in, in one transaction. On any error nothing changes."""
        try:
            m = mylar_db._connect(mylar_path)
        except mylar_db.MylarDbError as e:
            raise CatalogueError("Mylar database unreadable: %s" % e) from e
        try:
            series, issues = _read_mylar(m)
        except (sqlite3.Error, mylar_db.MylarDbError) as e:
            raise CatalogueError("Mylar database unreadable: %s" % e) from e
        finally:
            m.close()
        c = self._conn()
        try:
            c.execute("begin immediate")
            c.executemany("""
                insert into series (comic_id, name, year, publisher, location, have, total, volume)
                values (?, ?, ?, ?, ?, ?, ?, ?)
                on conflict(comic_id) do update set name = excluded.name, year = excluded.year,
                  publisher = excluded.publisher, location = excluded.location, have = excluded.have,
                  total = excluded.total, volume = excluded.volume""", series)
            known = {s[0] for s in series}
            issues = [i for i in issues if i[1] in known]  # rows left behind by a series Mylar deleted
            c.executemany("""
                insert into issues (issue_id, comic_id, series_name, number, int_number, status, location,
                                    issue_date, release_date, annual, deleted, source)
                values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'mylar')
                on conflict(issue_id) do update set comic_id = excluded.comic_id,
                  series_name = excluded.series_name, number = excluded.number, int_number = excluded.int_number,
                  status = excluded.status, location = excluded.location, issue_date = excluded.issue_date,
                  release_date = excluded.release_date, annual = excluded.annual, deleted = excluded.deleted,
                  source = 'mylar'""", issues)
            c.execute("create temp table seen_series (id text primary key)")
            c.executemany("insert or ignore into seen_series values (?)", [(s[0],) for s in series])
            c.execute("delete from series where comic_id not in (select id from seen_series)")
            c.execute("create temp table seen_issues (id text primary key)")
            c.executemany("insert or ignore into seen_issues values (?)", [(i[0],) for i in issues])
            c.execute("delete from issues where source = 'mylar' and issue_id not in (select id from seen_issues)")
            c.execute("insert into meta (key, value) values ('mylar_synced_at', ?) "
                      "on conflict(key) do update set value = excluded.value", (repr(time.time()),))
            c.execute("commit")
            return {"series": len(series), "issues": len(issues)}
        except sqlite3.Error as e:
            if c.in_transaction:
                c.execute("rollback")
            raise CatalogueError(str(e)) from e
        finally:
            c.close()

    def synced_at(self):
        def q(c):
            r = c.execute("select value from meta where key = 'mylar_synced_at'").fetchone()
            return float(r[0]) if r else None
        return self._read(q)

    # ---------- queries (same answers as mylar_db) ----------

    def list_series(self, mode: str, annuals_on: bool, today: str) -> list:
        def q(c):
            counts = {}
            for i in _missing(c, None, "all", annuals_on, today):
                m = counts.setdefault(i["comic_id"], [0, 0])
                m[0] += 1
                m[1] += i["status"] == "Wanted"
            out = []
            for cid, name, year, pub, have, total in c.execute(
                    "select comic_id, name, year, publisher, have, total from series order by rowid"):
                missing, wanted = counts.get(cid, (0, 0))
                if (wanted if mode == "wanted" else missing) > 0:
                    out.append(dict(comic_id=cid, name=name, year=year, publisher=pub,
                                    have=have, total=total, missing=missing, wanted=wanted))
            return out
        return self._read(q)

    def missing_issues(self, comic_id: str, mode: str, annuals_on: bool, today: str) -> list:
        def q(c):
            out = _missing(c, comic_id, mode, annuals_on, today)
            vol = _volume(c, comic_id)
            for i in out:
                i["volume"] = None if i["annual"] else vol  # an annual's run is numbered on its own
            return out
        return self._read(q)

    def downloaded_issues(self, comic_id, annuals_on: bool) -> list:
        def q(c):
            folders = dict(c.execute("select comic_id, location from series"))
            where = "location is not null and location != '' and status in ('Downloaded', 'Archived')"
            args = []
            if comic_id is not None:
                where += " and comic_id = ?"
                args.append(comic_id)
            cols = "issue_id, comic_id, series_name, number, issue_date, release_date, status, location"
            rows = [(r, False) for r in c.execute(
                "select %s from issues where %s and annual = 0 order by comic_id, int_number" % (cols, where), args)]
            if annuals_on:
                rows += [(r, True) for r in c.execute(
                    "select %s from issues where %s and annual = 1 and deleted = 0 order by comic_id, int_number"
                    % (cols, where), args)]
            vol = _volume(c, comic_id) if comic_id is not None else None
            out = []
            for (iid, cid, name, num, idate, rdate, status, loc), annual in rows:
                d = mylar_db._effective_date(rdate, idate)
                folder = folders.get(cid)
                i = dict(issue_id=iid, comic_id=cid, series=name, number=str(num),
                         year=int(d[:4]) if d else None, status=status, annual=annual,
                         path=os.path.join(folder, loc) if folder else None)
                if comic_id is not None:
                    i["volume"] = None if annual else vol
                out.append(i)
            return out
        return self._read(q)

    def comics_info(self) -> dict:
        return self._read(lambda c: {
            cid: dict(comic_id=cid, name=name, year=year, publisher=pub, have=have, total=total)
            for cid, name, year, pub, have, total in
            c.execute("select comic_id, name, year, publisher, have, total from series order by rowid")})

    def series_volume(self, comic_id: str):
        return self._read(lambda c: _volume(c, comic_id))

    def comic_for_issue(self, issue_id: str):
        def q(c):
            r = c.execute("select comic_id from issues where issue_id = ?", (issue_id,)).fetchone()
            return r[0] if r else None
        return self._read(q)

    def comic_location(self, comic_id: str):
        """The series folder issues are filed into, or None."""
        def q(c):
            r = c.execute("select location from series where comic_id = ?", (comic_id,)).fetchone()
            return str(r[0]) if r and r[0] else None
        return self._read(q)


def _read_mylar(m):
    """Mylar's series and issue rows, shaped for the catalogue's upserts."""
    series = []
    for cid, name, year, pub, loc, have, total in m.execute(
            "select ComicID, ComicName, ComicYear, ComicPublisher, ComicLocation, Have, Total from comics"):
        series.append((str(cid), name, year, pub, loc, have, total, mylar_db._volume(m, cid)))
    cols = "IssueID, ComicID, %s, Issue_Number, Int_IssueNumber, Status, Location, IssueDate, ReleaseDate"
    issues = [(str(r[0]), str(r[1])) + tuple(r[2:]) + (0, 0)
              for r in m.execute("select %s from issues" % (cols % "ComicName"))]
    acols = [x[1] for x in m.execute("pragma table_info(annuals)")]
    if acols:
        # Mylar keeps the parent series in ComicName and the annual's own title ("JLA Annual") in ReleaseComicName
        name = ("coalesce(nullif(ReleaseComicName, ''), ComicName || ' Annual')" if "ReleaseComicName" in acols
                else "ComicName || ' Annual'")
        deleted = ("case when Deleted is null or Deleted = 0 or Deleted = '' then 0 else 1 end"
                   if "Deleted" in acols else "0")
        issues += [(str(r[0]), str(r[1])) + tuple(r[2:-1]) + (1, r[-1])
                   for r in m.execute("select %s, %s from annuals" % (cols % name, deleted))]
    return series, issues


def _candidates(c, comic_id, annuals_on):
    """Not-have issues as rows, issues first then annuals, each in issue-number order."""
    where = _CANDIDATE
    args = list(EXCLUDED)
    if comic_id is not None:
        where += " and comic_id = ?"
        args.append(comic_id)
    cols = "issue_id, comic_id, series_name, number, int_number, status, issue_date, release_date"
    out = [(r, False) for r in c.execute(
        "select %s from issues where %s and annual = 0 order by int_number" % (cols, where), args)]
    if annuals_on:
        out += [(r, True) for r in c.execute(
            "select %s from issues where %s and annual = 1 and deleted = 0 order by int_number" % (cols, where), args)]
    return out


def _missing(c, comic_id, mode, annuals_on, today):
    res = []
    for r, annual in _candidates(c, comic_id, annuals_on):
        iid, cid, name, num, _, status, idate, rdate = r
        d = mylar_db._effective_date(rdate, idate)
        if d is not None and d > today:
            continue
        if mode == "wanted" and status != "Wanted":
            continue
        year = int(d[:4]) if d else None
        res.append(dict(issue_id=iid, comic_id=cid, series=name, number=str(num),
                        year=year, status=status, annual=annual))
    return res


def _volume(c, comic_id):
    r = c.execute("select volume from series where comic_id = ?", (comic_id,)).fetchone()
    return r[0] if r else None
