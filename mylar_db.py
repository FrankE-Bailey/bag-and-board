"""Read-only access to Mylar's database: series with missing issues."""
import os
import re
import sqlite3

EXCLUDED = ("Archived", "Ignored")
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}$")


class MylarDbError(Exception):
    pass


def _connect(db_path: str):
    try:
        return sqlite3.connect("file:%s?mode=ro" % db_path.replace("\\", "/"), uri=True, timeout=30)
    except sqlite3.Error as e:
        raise MylarDbError(str(e)) from e


def _valid(d) -> bool:
    return bool(d) and bool(_DATE.match(d)) and d != "0000-00-00"


def _effective_date(release, issue):
    if _valid(release):
        return release
    return issue if _valid(issue) else None


def _rows(c, comic_id, annuals_on):
    """All candidate (not-have) issues, as dicts, issues first then annuals."""
    # Wanted means Mylar doesn't have it, even if an old file name is left on the row
    where = "(Location is null or Location = '' or Status = 'Wanted') and Status not in (?, ?)"
    args = list(EXCLUDED)
    if comic_id is not None:
        where += " and ComicID = ?"
        args.append(comic_id)
    cols = "IssueID, ComicID, ComicName, Issue_Number, Int_IssueNumber, Status, IssueDate, ReleaseDate"
    out = [(r, False) for r in c.execute("select %s from issues where %s order by Int_IssueNumber" % (cols, where), args)]
    if annuals_on:
        acols = [x[1] for x in c.execute("pragma table_info(annuals)")]
        aw = where + (" and (Deleted is null or Deleted = 0 or Deleted = '')" if "Deleted" in acols else "")
        # Mylar keeps the parent series in ComicName and the annual's own title ("JLA Annual") in ReleaseComicName
        name = ("coalesce(nullif(ReleaseComicName, ''), ComicName || ' Annual')" if "ReleaseComicName" in acols
                else "ComicName || ' Annual'")
        acols_sql = cols.replace("ComicName", name, 1)
        out += [(r, True) for r in c.execute("select %s from annuals where %s order by Int_IssueNumber" % (acols_sql, aw), args)]
    return out


def _missing(c, comic_id, mode, annuals_on, today):
    res = []
    for r, annual in _rows(c, comic_id, annuals_on):
        iid, cid, name, num, _, status, idate, rdate = r
        d = _effective_date(rdate, idate)
        if d is not None and d > today:
            continue
        if mode == "wanted" and status != "Wanted":
            continue
        year = int(d[:4]) if d else None
        res.append(dict(issue_id=str(iid), comic_id=str(cid), series=name, number=str(num),
                        year=year, status=status, annual=annual))
    return res


def list_series(db_path: str, mode: str, annuals_on: bool, today: str) -> list:
    c = _connect(db_path)
    try:
        allm = _missing(c, None, "all", annuals_on, today)
        counts = {}
        for i in allm:
            m = counts.setdefault(i["comic_id"], [0, 0])
            m[0] += 1
            m[1] += i["status"] == "Wanted"
        out = []
        for cid, name, year, pub, have, total in c.execute(
                "select ComicID, ComicName, ComicYear, ComicPublisher, Have, Total from comics"):
            missing, wanted = counts.get(str(cid), (0, 0))
            if (wanted if mode == "wanted" else missing) > 0:
                out.append(dict(comic_id=str(cid), name=name, year=year, publisher=pub,
                                have=have, total=total, missing=missing, wanted=wanted))
        return out
    except sqlite3.Error as e:
        raise MylarDbError(str(e)) from e
    finally:
        c.close()


def _volume(c, comic_id):
    """Which run of its name a series is: Mylar's "v2"/"v3"... when it has one; 1 when no older series of the same
    name is in Mylar (a first run has no version recorded); otherwise unknown (None)."""
    if "ComicVersion" not in [x[1] for x in c.execute("pragma table_info(comics)")]:
        ver = None
        row = c.execute("select ComicName, ComicYear from comics where ComicID = ?", (comic_id,)).fetchone()
    else:
        row = c.execute("select ComicName, ComicYear, ComicVersion from comics where ComicID = ?", (comic_id,)).fetchone()
        ver = row[2] if row else None
    if row is None:
        return None
    m = re.fullmatch(r"\s*v(\d+)\s*", ver or "", re.I)
    if m:
        return int(m.group(1))
    name, year = row[0], row[1]
    older = c.execute("select count(*) from comics where ComicName = ? and ComicID != ? and ComicYear < ?",
                      (name, comic_id, year)).fetchone()[0]
    return None if older else 1


def series_volume(db_path: str, comic_id: str):
    c = _connect(db_path)
    try:
        return _volume(c, comic_id)
    except sqlite3.Error as e:
        raise MylarDbError(str(e)) from e
    finally:
        c.close()


def missing_issues(db_path: str, comic_id: str, mode: str, annuals_on: bool, today: str) -> list:
    c = _connect(db_path)
    try:
        out = _missing(c, comic_id, mode, annuals_on, today)
        vol = _volume(c, comic_id)
        for i in out:
            i["volume"] = None if i["annual"] else vol  # an annual's run is numbered on its own
        return out
    except sqlite3.Error as e:
        raise MylarDbError(str(e)) from e
    finally:
        c.close()


def downloaded_issues(db_path: str, comic_id, annuals_on: bool) -> list:
    """Issues Mylar has a file for, with the file's full path (None when Mylar has no folder for the series).
    Given a comic_id, only that series, with its volume as in missing_issues."""
    c = _connect(db_path)
    try:
        folders = {str(cid): loc for cid, loc in c.execute("select ComicID, ComicLocation from comics")}
        where = "Location is not null and Location != '' and Status in ('Downloaded', 'Archived')"
        args = []
        if comic_id is not None:
            where += " and ComicID = ?"
            args.append(comic_id)
        cols = "IssueID, ComicID, ComicName, Issue_Number, IssueDate, ReleaseDate, Status, Location"
        rows = [(r, False) for r in c.execute("select %s from issues where %s order by ComicID, Int_IssueNumber"
                                              % (cols, where), args)]
        if annuals_on:
            acols = [x[1] for x in c.execute("pragma table_info(annuals)")]
            aw = where + (" and (Deleted is null or Deleted = 0 or Deleted = '')" if "Deleted" in acols else "")
            name = ("coalesce(nullif(ReleaseComicName, ''), ComicName || ' Annual')" if "ReleaseComicName" in acols
                    else "ComicName || ' Annual'")
            rows += [(r, True) for r in c.execute("select %s from annuals where %s order by ComicID, Int_IssueNumber"
                                                  % (cols.replace("ComicName", name, 1), aw), args)]
        vol = _volume(c, comic_id) if comic_id is not None else None
        out = []
        for (iid, cid, name, num, idate, rdate, status, loc), annual in rows:
            d = _effective_date(rdate, idate)
            folder = folders.get(str(cid))
            i = dict(issue_id=str(iid), comic_id=str(cid), series=name, number=str(num),
                     year=int(d[:4]) if d else None, status=status, annual=annual,
                     path=os.path.join(folder, loc) if folder else None)
            if comic_id is not None:
                i["volume"] = None if annual else vol
            out.append(i)
        return out
    except sqlite3.Error as e:
        raise MylarDbError(str(e)) from e
    finally:
        c.close()


def comics_info(db_path: str) -> dict:
    c = _connect(db_path)
    try:
        return {str(cid): dict(comic_id=str(cid), name=name, year=year, publisher=pub, have=have, total=total)
                for cid, name, year, pub, have, total in
                c.execute("select ComicID, ComicName, ComicYear, ComicPublisher, Have, Total from comics")}
    except sqlite3.Error as e:
        raise MylarDbError(str(e)) from e
    finally:
        c.close()


def comic_for_issue(db_path: str, issue_id: str):
    c = _connect(db_path)
    try:
        for table in ("issues", "annuals"):
            r = c.execute("select ComicID from %s where IssueID = ?" % table, (issue_id,)).fetchone()
            if r:
                return str(r[0])
        return None
    except sqlite3.Error as e:
        raise MylarDbError(str(e)) from e
    finally:
        c.close()


def comic_location(db_path: str, comic_id: str):
    """The series folder Mylar files into, or None."""
    c = _connect(db_path)
    try:
        r = c.execute("select ComicLocation from comics where ComicID = ?", (comic_id,)).fetchone()
        return str(r[0]) if r and r[0] else None
    except sqlite3.Error as e:
        raise MylarDbError(str(e)) from e
    finally:
        c.close()


def issue_status(db_path: str, issue_id: str):
    """Mylar's status for an issue or annual (Wanted, Downloaded, ...), or None."""
    c = _connect(db_path)
    try:
        for table in ("issues", "annuals"):
            r = c.execute("select Status from %s where IssueID = ?" % table, (issue_id,)).fetchone()
            if r:
                return r[0]
        return None
    except sqlite3.Error as e:
        raise MylarDbError(str(e)) from e
    finally:
        c.close()
