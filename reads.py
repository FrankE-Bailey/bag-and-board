"""The reading history: every time an issue was read, with its dates, for the diary and a year in comics.

`reading` (reader.ReadState) says where an issue was left and is written over each time; here each read has a row of its
own that a later read, Reset reading or removing the series leaves alone. One begins with the first page opened and is
finished at the last page, or when the issue is marked read by hand (by = "hand": counted apart, since nobody knows when it
was really read). The series and number are kept with it, for when they're gone from the catalogue."""
import datetime
import time

import store

SAME = 6 * 3600  # opened again this soon after finishing it: looking back, not reading it again
SLIP = 86400  # marked read by hand and taken back this soon: a wrong click
TOP = 8
_KEY = "comic_id = ? and issue_id = ? and annual = ?"


def _last(c, key):
    return c.execute("select id, finished from reads where " + _KEY + " order by id desc limit 1", key).fetchone()


def _add(c, key, started, finished, pages, by):
    c.execute("insert into reads (comic_id, issue_id, annual, started, finished, pages, by, series, number) values (?, ?, ?, ?, ?, ?, ?, "
              "(select name from series where comic_id = ?), (select number from issues where " + _KEY + "))",
              key + (started, finished, pages, by, key[0]) + key)


def turned(c, key, pages, done, now):
    """A page was opened in the reader; done: the last one."""
    last = _last(c, key)
    if last is not None and last[1] is None:
        if done:
            c.execute("update reads set finished = ?, pages = ? where id = ?", (now, pages, last[0]))
    elif last is None or not 0 <= now - last[1] < SAME:
        _add(c, key, now, now if done else None, pages, "reader")


def marked(c, key, now):
    """Marked read by hand, when it wasn't read."""
    last = _last(c, key)
    if last is not None and last[1] is None:
        c.execute("update reads set finished = ?, by = 'hand' where id = ?", (now, last[0]))
    else:
        _add(c, key, None, now, None, "hand")


def forgotten(c, comic_id, now, issue=None):
    """Its reading was reset: what was part-way is dropped, and so is a mark made by hand just before."""
    c.execute("delete from reads where comic_id = ? " + ("and issue_id = ? and annual = ? " if issue else "") +
              "and (finished is null or (by = 'hand' and finished > ?))", (comic_id, *(issue or ()), now - SLIP))


def times(c, comic_id) -> dict:
    """(issue id, annual) -> how often it was read to the end."""
    return {(r[0], r[1]): r[2] for r in c.execute("select issue_id, annual, count(*) from reads where comic_id = ? and "
                                                  "finished is not null group by issue_id, annual", (str(comic_id),))}


def _span(year):
    return datetime.datetime(year, 1, 1).timestamp(), datetime.datetime(year + 1, 1, 1).timestamp()


class History:
    def __init__(self, db_path: str, clock=time.time):
        self.db_path, self.clock = db_path, clock

    def _q(self, sql, args=(), write=False):
        c = store.open_db(self.db_path)
        try:
            if write:
                with c:
                    return c.execute(sql, args)
            return c.execute(sql, args).fetchall()
        finally:
            c.close()

    def remove(self, rid: int) -> bool:
        return self._q("delete from reads where id = ? and finished is not null", (rid,), write=True).rowcount > 0

    def _years(self) -> list:
        out = {}
        for at, by in self._q("select finished, by from reads where finished is not null"):
            y = out.setdefault(datetime.datetime.fromtimestamp(at).year, {"reads": 0, "hand": 0})
            y["hand" if by == "hand" else "reads"] += 1
        return [dict(year=y, **out[y]) for y in sorted(out, reverse=True)]

    def year(self, year=None) -> dict:
        """One year's reads, newest first, and the year in numbers; the latest year with any when none is given."""
        years = self._years()
        year = year or (years[0]["year"] if years else datetime.datetime.fromtimestamp(self.clock()).year)
        start, end = _span(year)
        rows = self._q(
            "select r.id, r.comic_id, r.issue_id, r.annual, r.started, r.finished, r.pages, r.by, coalesce(s.name, r.series), s.year, "
            "coalesce(i.number, r.number), s.comic_id is not null, (select count(*) from reads e where e.comic_id = r.comic_id "
            "and e.issue_id = r.issue_id and e.annual = r.annual and e.finished is not null and (e.finished, e.id) <= (r.finished, r.id)) "
            "from reads r left join series s on s.comic_id = r.comic_id left join issues i on i.comic_id = r.comic_id and "
            "i.issue_id = r.issue_id and i.annual = r.annual where r.finished >= ? and r.finished < ? order by r.finished desc, r.id desc",
            (start, end))
        names = ("id", "comic_id", "issue_id", "annual", "started", "finished", "pages", "by", "series", "series_year", "number", "here", "time")
        reads = [dict(zip(names, r), annual=bool(r[3]), here=bool(r[11])) for r in rows]
        real = [r for r in reads if r["by"] != "hand"]
        months, series = [0] * 12, {}
        for r in real:
            months[datetime.datetime.fromtimestamp(r["finished"]).month - 1] += 1
            s = series.setdefault(r["comic_id"], dict(comic_id=r["comic_id"], name=r["series"], year=r["series_year"], here=r["here"], reads=0))
            s["reads"] += 1
        people = self._q(
            "select p.entity_id, e.name, count(*) from (select distinct r.id, c.entity_id from reads r join cv_issue_credit c on "
            "c.issue_id = r.issue_id and c.kind = 'person' and c.role in ('writer', 'artist', 'penciler') where r.by <> 'hand' and "
            "r.finished >= ? and r.finished < ?) p join cv_entity e on e.kind = 'person' and e.entity_id = p.entity_id "
            "group by p.entity_id order by count(*) desc, e.name limit ?", (start, end, TOP))
        return dict(year=year, years=years, reads=reads, months=months,
                    totals=dict(reads=len(real), pages=sum(r["pages"] or 0 for r in real), series=len(series),
                                again=sum(r["time"] > 1 for r in real), hand=len(reads) - len(real)),
                    top_series=sorted(series.values(), key=lambda s: (-s["reads"], s["name"] or ""))[:TOP],
                    top_people=[dict(id=i, name=n, reads=k) for i, n, k in people])
