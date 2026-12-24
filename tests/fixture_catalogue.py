"""Test helper: fill a test catalogue from a fixture database shaped like the old source's (tests/fakes.py
make_fixture_db). The app itself never reads one; this only saves the tests building catalogue rows by hand.
Upsert only: a row removed from the fixture stays in the catalogue (delete it there yourself)."""
import re
import sqlite3


def _volume(c, comic_id):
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
    older = c.execute("select count(*) from comics where ComicName = ? and ComicID != ? and ComicYear < ?",
                      (row[0], comic_id, row[1])).fetchone()[0]
    return None if older else 1


def _read_mylar(m):
    """The fixture's series and issue rows, shaped for the catalogue's upserts."""
    series = []
    ccols = [x[1] for x in m.execute("pragma table_info(comics)")]
    status = "Status" if "Status" in ccols else "null"
    cover = "nullif(ComicImageURL, '')" if "ComicImageURL" in ccols else "null"
    for cid, name, year, pub, loc, have, total, st, url in m.execute(
            "select ComicID, ComicName, ComicYear, ComicPublisher, ComicLocation, Have, Total, %s, %s from comics"
            % (status, cover)):
        series.append((str(cid), name, year, pub, loc, have, total, _volume(m, cid), st, url))
    cols = "IssueID, ComicID, %s, Issue_Number, Int_IssueNumber, Status, Location, IssueDate, ReleaseDate"
    icover = ("nullif(ImageURL, '')" if "ImageURL" in [x[1] for x in m.execute("pragma table_info(issues)")]
              else "null")
    issues = [(str(r[0]), str(r[1])) + tuple(r[2:-1]) + (0, 0, r[-1])
              for r in m.execute("select %s, %s from issues" % (cols % "ComicName", icover))]
    acols = [x[1] for x in m.execute("pragma table_info(annuals)")]
    if acols:
        # Mylar keeps the parent series in ComicName and the annual's own title ("JLA Annual") in ReleaseComicName
        name = ("coalesce(nullif(ReleaseComicName, ''), ComicName || ' Annual')" if "ReleaseComicName" in acols
                else "ComicName || ' Annual'")
        deleted = ("case when Deleted is null or Deleted = 0 or Deleted = '' then 0 else 1 end"
                   if "Deleted" in acols else "0")
        issues += [(str(r[0]), str(r[1])) + tuple(r[2:-1]) + (1, r[-1], None)
                   for r in m.execute("select %s, %s from annuals" % (cols % name, deleted))]
    return series, issues


def seed(cat, fixture_path: str) -> dict:
    """Upsert the fixture's series and issues into cat (run again after changing the fixture)."""
    m = sqlite3.connect(fixture_path)
    try:
        series, issues = _read_mylar(m)
    finally:
        m.close()
    c = cat._conn()
    try:
        c.execute("begin immediate")
        c.executemany("""
            insert into series (comic_id, name, year, publisher, location, have, total, volume, status, cover_url)
            values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            on conflict(comic_id) do update set name = excluded.name, year = excluded.year,
              publisher = excluded.publisher, location = excluded.location, have = excluded.have,
              total = excluded.total, volume = excluded.volume, status = excluded.status,
              cover_url = coalesce(nullif(series.cover_url, ''), excluded.cover_url)""", series)
        known = {s[0] for s in series}
        issues = [i for i in issues if i[1] in known]
        c.executemany("""
            insert into issues (issue_id, comic_id, series_name, number, int_number, status, location,
                                issue_date, release_date, annual, deleted, cover_url, source)
            values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'mylar')
            on conflict(issue_id, comic_id, annual) do update set series_name = excluded.series_name,
              number = excluded.number, int_number = excluded.int_number, status = excluded.status,
              location = excluded.location, issue_date = excluded.issue_date, release_date = excluded.release_date,
              deleted = excluded.deleted, cover_url = coalesce(nullif(issues.cover_url, ''), excluded.cover_url)""",
                      issues)
        c.execute("commit")
        return {"series": len(series), "issues": len(issues)}
    finally:
        c.close()
