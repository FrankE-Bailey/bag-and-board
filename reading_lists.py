"""Reading lists: hand-made ordered lists of catalogue issues, kept story arcs, and lists that follow a franchise.

A hand list holds ComicVine issue ids in the order Frank puts them. A kept arc is a list with an arc_id: its issues
are the arc's own (cvdb.arc_view), in ComicVine's reading order, so it isn't edited by hand. Nor is
one with a franchise_id: it is every issue of the franchise's series by cover date, worked out each time, so new issues
and new series are on it at once. Each item is sorted
against the catalogue the way Explore sorts an arc (have, wanted, skipped, not in catalogue)."""
import json
import re
import time
import zlib

import matcher
import smart as smart_mod
import store

_ID = re.compile(r"[0-9]{1,12}")
_ISSUE = re.compile(r"[0-9A-Za-z_-]{1,40}")  # catalogue issue ids are ComicVine's, checked against the catalogue
ARC_REFRESH = 30 * 86400  # a kept arc is fetched again once its copy is this old
NAME_MAX = 100
_LIST = "select list_id, name, arc_id, created_at, franchise_id, source, smart from lists "
_DATE = "nullif(nullif(%s, ''), '0000-00-00')"
# a franchise's issues in reading order: by cover date (or the day it came out), then series and number; undated last
_FRANCHISE = """select issue_id, row_number() over (order by day is null, day, series, annual, int_number, issue_id) as position
    from (select i.issue_id, min(coalesce(%s, %s)) as day, min(lower(s.name)) as series, min(i.annual) as annual,
                 min(i.int_number) as int_number
          from franchises f join franchise_series fs on fs.franchise_id = f.id and fs.how <> 'removed'
          join series s on s.comic_id = fs.comic_id join issues i on i.comic_id = s.comic_id
          where f.id = ? and f.switched is not 0 and not (i.annual = 1 and i.deleted = 1) group by i.issue_id)
    """ % (_DATE % "i.issue_date", _DATE % "i.release_date")


class ListError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


class ReadingLists:
    def __init__(self, db_path: str, cvdb, clock=time.time):
        self.db_path, self.cvdb, self.clock = db_path, cvdb, clock

    def _read(self, fn):
        c = store.open_db(self.db_path)
        try:
            return fn(c)
        finally:
            c.close()

    def _write(self, fn):
        c = store.open_db(self.db_path)
        try:
            with c:
                return fn(c)
        finally:
            c.close()

    # ---------- reading ----------

    def _row(self, c, list_id):
        r = c.execute(_LIST + "where list_id = ?", (list_id,)).fetchone()
        if r is None:
            raise ListError(404, "No such reading list")
        return _as_list(r)

    def _items(self, row) -> list:
        if row["arc_id"] or row["franchise_id"] or row["smart"]:  # worked out from the whole library
            key = ("list", row["arc_id"], row["franchise_id"], json.dumps(row["smart"], sort_keys=True))
            return [dict(x) for x in store.remembered(self.db_path, key, lambda: self._worked_out(row))]
        self._look_again(row["list_id"])
        items = self.cvdb.list_members("select issue_id, position from list_items where list_id = ?", (row["list_id"],))
        said = {i: (role, json.loads(known) if known else None) for i, role, known in self._read(lambda c: c.execute(
            "select issue_id, role, known from list_items where list_id = ? and (role is not null or known is not null)", (row["list_id"],)).fetchall())}
        for x in items:
            x["role"], known = said.get(x["issue_id"], (None, None))
            if known and x["group"] == "missing":
                for mine, theirs in (("series", "series"), ("number", "number"), ("cover_date", "date"), ("volume_id", "volume_id"), ("year", "year")):
                    if x.get(mine) is None:
                        x[mine] = known.get(theirs)
        return items

    def _worked_out(self, row) -> list:
        if row["arc_id"]:
            v = self.cvdb.arc_view(row["arc_id"])
            return v["members"] if v else []
        if row["franchise_id"]:
            return self.cvdb.list_members(_FRANCHISE, (row["franchise_id"],))
        return self._pick(row["smart"])

    def view(self, list_id) -> dict:
        """A list and its items. A franchise's list also says whether the franchise is on, off or gone (franchise)."""
        def q(c):
            row = self._row(c, _list_id(list_id))
            if row["franchise_id"]:
                f = c.execute("select switched from franchises where id = ?", (row["franchise_id"],)).fetchone()
                row["franchise"] = "gone" if f is None else "off" if f[0] == 0 else "on"
            return row
        row = self._read(q)
        return {"list": row, "items": self._items(row)}

    def lists(self) -> list:
        """Every list, by name: its size and how many of its issues the library has."""
        rows = self.names()
        for r in rows:
            items = self._items(r)
            r["count"] = len(items)
            r["have"] = sum(1 for i in items if i["group"] == "have")
        return rows

    def names(self) -> list:
        """Every list, by name, with nothing counted: counting reads all their issues, which can take seconds."""
        return self._read(lambda c: [_as_list(r) for r in c.execute(_LIST + "order by lower(name), list_id")])

    def holding(self, issue_id) -> list:
        """The hand lists an issue is on."""
        return self._read(lambda c: [{"list_id": r[0], "name": r[1]} for r in c.execute(
            "select l.list_id, l.name from lists l join list_items i on i.list_id = l.list_id "
            "where i.issue_id = ? order by lower(l.name)", (str(issue_id),))])

    def next_after(self, issue_id) -> list:
        """For each list the issue is on (hand lists, kept arcs and franchises), the next issue after it that the library has:
        the reader's "next in list"."""
        iid = str(issue_id)
        rows = self._read(lambda c: [_as_list(r) for r in c.execute(
            _LIST + "where list_id in (select list_id from list_items where issue_id = ?)"
            " or arc_id in (select arc_id from cv_arc_issue where issue_id = ?)"
            " or franchise_id in (select fs.franchise_id from issues i join franchise_series fs on fs.comic_id = i.comic_id"
            " and fs.how <> 'removed' where i.issue_id = ?) order by lower(name)", (iid, iid, iid))])
        out = []
        for r in rows:
            items = self._items(r)
            at = next((n for n, i in enumerate(items) if i["issue_id"] == iid), None)
            if at is None:
                continue
            nxt = next((i for i in items[at + 1:] if i["group"] == "have"), None)
            if nxt is not None:
                out.append({"list_id": r["list_id"], "name": r["name"], "next": nxt})
        return out

    def stale_arcs(self) -> list:
        """Kept arcs whose ComicVine copy is over a month old (or never fetched): the monthly refresh's work."""
        cut = self.clock() - ARC_REFRESH
        return self._read(lambda c: [r[0] for r in c.execute(
            "select l.arc_id from lists l left join cv_entity e on e.kind = 'arc' and e.entity_id = l.arc_id "
            "where l.arc_id is not null and coalesce(e.fetched_at, 0) < ? order by l.arc_id", (cut,))])

    # ---------- brought in from elsewhere ----------

    def bring_in(self, order: dict) -> dict:
        """Keep a reading order (orders.py) as a list of its own: {list_id, count, here: how many are in the catalogue,
        repeats: issues it had more than once, kept where they came first}."""
        items = self._find(order["items"])
        seen, rows, here = set(), [], 0
        for x, iid in items:
            if iid in seen:
                continue
            seen.add(iid)
            known = {k: x[k] for k in ("series", "number", "year", "date", "volume_id") if x.get(k) is not None}
            rows.append((len(rows), iid, x.get("role"), json.dumps(known)))

        def w(c):
            lid = c.execute("insert into lists (name, created_at, source) values (?, ?, ?)",
                            (_name(order["name"][:NAME_MAX]), self.clock(), json.dumps(order["source"]) if order.get("source") else None)).lastrowid
            c.executemany("insert into list_items (list_id, position, issue_id, role, known) values (%d, ?, ?, ?, ?)" % lid, rows)
            return lid, sum(c.execute("select 1 from issues where issue_id = ? limit 1", (r[1],)).fetchone() is not None for r in rows)
        lid, here = self._write(w)
        return dict(list_id=lid, count=len(rows), here=here, repeats=len(items) - len(rows))

    def _find(self, items) -> list:
        """(item, issue id): its ComicVine number, or else the issue here of that series and number, or a stand-in."""
        lost = [x for x in items if not x["issue_id"]]
        found = self._by_name(lost) if lost else {}
        return [(x, x["issue_id"] or found.get(id(x)) or "x%08x" % zlib.crc32(("%s|%s|%s" % (
            matcher.normalise_series(x["series"]), matcher.normalise_issue(x["number"]), x.get("year"))).encode())) for x in items]

    def _by_name(self, items) -> dict:
        """id(item) -> issue id, for a series here of that name that started that year (or the only one, without a year)."""
        want, out = {}, {}
        for x in items:
            want.setdefault(matcher.normalise_series(x["series"]), []).append(x)

        def q(c):
            here = {}
            for cid, name, year in c.execute("select comic_id, name, year from series"):
                n = matcher.normalise_series(name or "")
                if n in want:
                    here.setdefault(n, []).append((cid, int(year) if str(year or "").isdigit() else None))
            for n, xs in want.items():
                for x in xs:
                    y = x.get("year")
                    fit = [cid for cid, first in here.get(n, ()) if not y or not first or abs(first - y) <= 1]
                    exact = [cid for cid, first in here.get(n, ()) if y and first == y]
                    fit = exact if len(fit) > 1 else fit
                    if len(fit) != 1:
                        continue
                    number = matcher.normalise_issue(x["number"])
                    got = [i for i, num in c.execute("select issue_id, number from issues where comic_id = ? and annual = 0 and deleted = 0", (fit[0],))
                           if matcher.normalise_issue(str(num or "")) == number]
                    if len(got) == 1:
                        out[id(x)] = got[0]
        self._read(q)
        return out

    def _look_again(self, list_id):
        """An issue that wasn't here when the list was brought in may be by now."""
        rows = self._read(lambda c: c.execute("select issue_id, known from list_items where list_id = ? and issue_id like 'x%'", (list_id,)).fetchall())
        items = [dict(json.loads(known), old=iid) for iid, known in rows if known]
        found = self._by_name(items) if items else {}
        if not found:
            return

        def w(c):
            for x in items:
                iid = found.get(id(x))
                if iid:
                    c.execute("update or ignore list_items set issue_id = ? where list_id = ? and issue_id = ?", (iid, list_id, x["old"]))
                    c.execute("delete from list_items where list_id = ? and issue_id = ?", (list_id, x["old"]))
        self._write(w)

    # ---------- changing ----------

    def create(self, name, smart=None) -> int:
        """A list filled by hand, or with smart (smart.py) one that fills itself."""
        name, rules = _name(name), None if smart is None else json.dumps(_rules(smart))
        return self._write(lambda c: c.execute("insert into lists (name, created_at, smart) values (?, ?, ?)",
                                               (name, self.clock(), rules)).lastrowid)

    def set_rules(self, list_id, smart) -> None:
        rules = json.dumps(_rules(smart))

        def w(c):
            if not self._row(c, _list_id(list_id))["smart"]:
                raise ListError(409, "That list is filled by hand")
            c.execute("update lists set smart = ? where list_id = ?", (rules, _list_id(list_id)))
        self._write(w)

    def look(self, smart) -> dict:
        """What rules would pick, before they're kept."""
        items = self._pick(_rules(smart))
        return {"count": len(items), "first": ["%s #%s" % (i["series"], i["number"]) for i in items[:5]]}

    def _pick(self, smart) -> list:
        return self.cvdb.list_members(*self._read(lambda c: smart_mod.source(c, smart)))

    def rename(self, list_id, name) -> None:
        name, lid = _name(name), _list_id(list_id)
        self._write(lambda c: (self._row(c, lid), c.execute("update lists set name = ? where list_id = ?",
                                                             (name, lid))))

    def delete(self, list_id) -> None:
        lid = _list_id(list_id)

        def w(c):
            self._row(c, lid)
            c.execute("delete from list_items where list_id = ?", (lid,))
            c.execute("delete from lists where list_id = ?", (lid,))
        self._write(w)

    def keep_arc(self, arc_id) -> int:
        """Keep a story arc as a reading list (once). It must be known here: open it in Explore first."""
        aid = str(arc_id)
        if not _ID.fullmatch(aid):
            raise ListError(400, "Not a ComicVine id")
        v = self.cvdb.arc_view(aid)
        if v is None:
            raise ListError(404, "That story arc isn't known here yet")
        name = ((v["arc"] or {}).get("name") or "Story arc %s" % aid)[:NAME_MAX]

        def w(c):
            r = c.execute("select list_id from lists where arc_id = ?", (aid,)).fetchone()
            if r:
                return r[0]
            return c.execute("insert into lists (name, arc_id, created_at) values (?, ?, ?)",
                             (name, aid, self.clock())).lastrowid
        return self._write(w)

    def keep_franchise(self, franchise_id) -> int:
        """The list that follows a franchise, made the first time it's asked for."""
        def w(c):
            f = c.execute("select id, coalesce(given_name, name) from franchises where id = ?",
                          (str(franchise_id),)).fetchone()
            if f is None:
                raise ListError(404, "No such franchise")
            r = c.execute("select list_id from lists where franchise_id = ?", (f[0],)).fetchone()
            return r[0] if r else c.execute("insert into lists (name, franchise_id, created_at) values (?, ?, ?)",
                                            (f[1][:NAME_MAX], f[0], self.clock())).lastrowid
        return self._write(w)

    def _hand(self, c, list_id):
        row = self._row(c, list_id)
        if row["arc_id"]:
            raise ListError(400, "A story arc's list follows ComicVine's order and can't be changed by hand")
        if row["franchise_id"]:
            raise ListError(400, "This list follows its franchise and can't be changed by hand")
        if row["smart"]:
            raise ListError(400, "This list fills itself by its rules and can't be changed by hand")
        return row

    def add(self, list_id, issue_ids) -> int:
        """Add catalogue issues at the end, in the order given; one already on the list stays where it is. How
        many were added."""
        lid = _list_id(list_id)
        if not isinstance(issue_ids, list) or not issue_ids:
            raise ListError(400, "Expected a list of issue ids")
        ids = list(dict.fromkeys(str(i) for i in issue_ids))
        if any(not _ISSUE.fullmatch(i) for i in ids):
            raise ListError(400, "Not an issue id")

        def w(c):
            self._hand(c, lid)
            known = {r[0] for r in c.execute("select distinct issue_id from issues where issue_id in (%s)"
                                             % ",".join("?" * len(ids)), ids)}
            if len(known) != len(ids):
                raise ListError(400, "Only issues in the catalogue can go on a list")
            end = c.execute("select coalesce(max(position), -1) from list_items where list_id = ?", (lid,)).fetchone()[0]
            added = 0
            for i in ids:
                cur = c.execute("insert or ignore into list_items (list_id, position, issue_id) values (?, ?, ?)",
                                (lid, end + 1 + added, i))
                added += cur.rowcount
            return added
        return self._write(w)

    def remove(self, list_id, issue_id) -> None:
        lid = _list_id(list_id)

        def w(c):
            self._hand(c, lid)
            if not c.execute("delete from list_items where list_id = ? and issue_id = ?", (lid, str(issue_id))).rowcount:
                raise ListError(400, "That issue isn't on the list")
            _renumber(c, lid, [r[0] for r in c.execute(
                "select issue_id from list_items where list_id = ? order by position", (lid,))])
        self._write(w)

    def move(self, list_id, issue_id, to) -> None:
        """Move an issue to index to (0 is first; past the end is last)."""
        lid, iid = _list_id(list_id), str(issue_id)
        if not isinstance(to, int) or isinstance(to, bool) or to < 0:
            raise ListError(400, "to must be a position from 0")

        def w(c):
            self._hand(c, lid)
            order = [r[0] for r in c.execute("select issue_id from list_items where list_id = ? order by position",
                                             (lid,))]
            if iid not in order:
                raise ListError(400, "That issue isn't on the list")
            order.remove(iid)
            order.insert(min(to, len(order)), iid)
            _renumber(c, lid, order)
        self._write(w)


def _as_list(r) -> dict:
    d = dict(zip(("list_id", "name", "arc_id", "created_at", "franchise_id", "source", "smart"), r))
    d["smart"] = json.loads(d["smart"]) if d["smart"] else None
    d["source"] = json.loads(d["source"]) if d["source"] else None
    return d


def _renumber(c, lid, order):
    # two steps, so no position is ever held twice mid-way
    c.execute("update list_items set position = -1 - position where list_id = ?", (lid,))
    c.executemany("update list_items set position = ? where list_id = ? and issue_id = ?",
                  [(n, lid, i) for n, i in enumerate(order)])


def _rules(smart) -> dict:
    try:
        return smart_mod.check(smart)
    except smart_mod.RuleError as e:
        raise ListError(400, str(e)) from None


def _name(name) -> str:
    if not isinstance(name, str) or not name.strip():
        raise ListError(400, "Give the list a name")
    name = " ".join(name.split())
    if len(name) > NAME_MAX:
        raise ListError(400, "A list's name is up to %d characters" % NAME_MAX)
    return name


def _list_id(v) -> int:
    try:
        n = int(v)
    except (TypeError, ValueError):
        raise ListError(404, "No such reading list") from None
    if isinstance(v, bool) or n < 1:
        raise ListError(404, "No such reading list")
    return n
