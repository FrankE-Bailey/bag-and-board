"""Which books collect which issues, from the person's copy of the Grand Comics Database (gcd.py): the trade on the shelf
that already holds a missing issue, and the ones that would fill the gaps.

The database links each story to where it was printed again. An issue counts as inside a book when nearly all the pages of
its comics are there: a book that only reprints the cover, or one story of two, doesn't collect it. Read a series at a
time and kept in the app's own database, so the pages never touch the copy. It only says so: nothing is marked as had."""
import collections
import logging
import os
import re
import sqlite3

import gcd
import store

log = logging.getLogger(__name__)

WHOLE = 0.9  # the share of an issue's comic pages a book must hold
THICK = 80   # pages: a book, not an issue
SCRAP = 1   # pages: a pin-up or a gag, not a story to miss
COMIC = 19   # gcd_story_type's id for a comic story
FORMATS = ("trade", "gn", "hc", "oneshot")  # one file, one book
_DULL = {"the", "a", "an", "and", "of", "tpb", "hc", "sc", "hardcover", "paperback", "softcover"}


def key(*names) -> str:
    """The words of a book's name, whatever their order: "Gwenpool, The Unbelievable: Head of M.O.D.O.K."."""
    s = re.sub(r"[.'’]", "", " ".join(n or "" for n in names).lower())
    return " ".join(sorted(set(re.findall(r"[^\W_]+", s)) - _DULL))


def _bare(number) -> str:
    """A book's number: "[3]" is one the book itself doesn't print, "[nn]" is none at all."""
    n = str(number or "").strip().strip("[]")
    return "" if n.lower() in ("nn", "") else n


def _int(v):
    m = re.search(r"\d{4}", str(v or ""))
    return int(m.group()) if m else None


def _order(n):
    m = re.match(r"\d+(?:\.\d+)?", str(n or ""))
    return (0, float(m.group()), str(n)) if m else (1, 0.0, str(n or ""))


class Books:
    def __init__(self, db_path, cat):
        self.db_path, self.cat = db_path, cat

    # --- reading the copy
    def run_once(self) -> int:
        """Read the series that are new, or have more issues, since they were last read: how many."""
        path = self.cat.settings_get(gcd.SETTING, "") or ""
        if not path or not os.path.isfile(path):
            return 0
        st = os.stat(path)
        c = store.open_db(self.db_path)
        try:
            todo = []
            for cid, sid, n, was in c.execute(
                    "select g.comic_id, g.gcd_id, (select count(*) from issues i where i.comic_id = g.comic_id), d.mark "
                    "from gcd_series g left join gcd_inside_done d on d.comic_id = g.comic_id where g.gcd_id is not null").fetchall():
                mark = "%d:%d:%d:%d" % (st.st_size, int(st.st_mtime), sid, n)
                if mark != was:
                    todo.append((cid, sid, mark))
            if not todo:
                return 0
            g, known = gcd._open(path), {}
            try:
                for i in range(0, len(todo), gcd.BATCH):
                    ready = [(cid, mark, self._read(g, c, cid, sid, known)) for cid, sid, mark in todo[i:i + gcd.BATCH]]
                    with c:
                        for cid, mark, rows in ready:
                            if c.execute("select 1 from series where comic_id = ?", (cid,)).fetchone() is None:
                                continue  # taken out meanwhile
                            c.execute("delete from gcd_inside where comic_id = ?", (cid,))
                            c.executemany("insert or ignore into gcd_inside (comic_id, issue_id, book) values (?, ?, ?)",
                                          [(cid, iid, b) for iid, b in rows])
                            c.executemany("insert or replace into gcd_books (id, series_id, name, number, title, pages, year, key) values "
                                          "(?, ?, ?, ?, ?, ?, ?, ?)", [known[b] for b in {b for _, b in rows}])
                            c.execute("insert or replace into gcd_inside_done (comic_id, mark) values (?, ?)", (cid, mark))
            finally:
                g.close()
            return len(todo)
        except sqlite3.Error as e:
            log.warning("GCD copy: which books collect what couldn't be read: %s", e)
            return 0
        finally:
            c.close()

    def _read(self, g, c, cid, sid, known) -> list:
        """[(issue_id, book)] of one series. known: the books met so far, id -> its row, or None for what isn't an English book."""
        ids = {gcd._number(n): i for i, n in g.execute(
            "select id, number from gcd_issue where series_id = ? and +deleted = 0 and +variant_of_id is null order by id desc", (sid,))}
        out = []
        for iid, number in c.execute("select issue_id, number from issues where comic_id = ? and annual = 0 and deleted = 0", (cid,)).fetchall():
            gid = ids.get(gcd._number(number))
            if gid is None:
                continue
            pages = {i: float(n or 0) for i, n in g.execute(
                "select id, page_count from gcd_story where issue_id = ? and +deleted = 0 and +type_id = ?", (gid, COMIC))}
            if not pages:
                continue
            into = collections.defaultdict(set)
            for story, book in g.execute("select origin_id, target_issue_id from gcd_reprint where origin_issue_id = ?", (gid,)):
                if story in pages:
                    into[book].add(story)
            full = sum(pages.values())
            for book, stories in into.items():
                share = sum(pages[s] for s in stories) / full if full else len(stories) / len(pages)
                if share >= WHOLE and self._book(g, book, known) and known[book][1] != sid:
                    out.append((iid, book))
        return out

    @staticmethod
    def _book(g, i, known) -> bool:
        if i not in known:
            r = g.execute("select i.series_id, s.name, i.number, i.title, i.page_count, i.key_date, s.language_id, i.deleted, i.variant_of_id, "
                          "s.year_began from gcd_issue i join gcd_series s on s.id = i.series_id where i.id = ?", (i,)).fetchone()
            known[i] = None
            if r and r[6] == gcd.ENGLISH and not r[7] and r[8] is None:
                number, title = _bare(r[2]), (r[3] or "").strip()
                # "Saga" alone could be any of its nine volumes, so it has no name of its own to be found by
                own = key(r[1], title) if title or not number else ""
                known[i] = (i, r[0], r[1], number, title, int(float(r[4] or 0)) or None, _int(r[5]) or r[9], own)
        return known[i] is not None

    # --- what the pages ask for
    def of(self, comic_id) -> dict:
        """{books: every book that holds a whole issue of the series, with the issues and the file here that is it (or None);
        collects: for a collected edition, the issues inside it, by series}."""
        c = store.open_db(self.db_path)
        try:
            rows = c.execute("select b.id, b.series_id, b.name, b.number, b.title, b.pages, b.year, b.key, n.issue_id from gcd_inside n "
                             "join gcd_books b on b.id = n.book where n.comic_id = ? order by b.id", (comic_id,)).fetchall()
            books = {}
            for r in rows:
                b = books.setdefault(r[0], dict(id=r[0], name=r[2], number=r[3], title=r[4], pages=r[5], year=r[6], issues=[], have=None, listed=None,
                                                _in=r[1], _key=r[7]))
                b["issues"].append(r[8])
            if books:
                self._held(c, books, comic_id)
            for b in books.values():
                del b["_in"], b["_key"]
            return dict(books=list(books.values()), collects=self._collects(c, comic_id), credit="Grand Comics Database")
        finally:
            c.close()

    @staticmethod
    def _held(c, books, comic_id):
        """Fill in `have` (or `listed`, the same without a file): what the person said it is, the database's own number for it, or
        else its name and year."""
        me = key(*c.execute("select name from series where comic_id = ?", (comic_id,)).fetchone())
        def file(cid, iid):
            r = c.execute("select key from files where comic_id = ? and issue_id = ? and annual = 0 and variant is null "
                          "union all select b.key from bundles b join files f on f.key = b.key and f.variant is null "
                          "where b.comic_id = ? and b.issue_id = ? and b.annual = 0 limit 1", (cid, iid) * 2).fetchone()
            return r and r[0]
        ours = {}
        for sid in {b["_in"] for b in books.values()}:
            for r in c.execute("select i.comic_id, i.issue_id, s.name, i.number, s.format from gcd_series g join series s on s.comic_id = g.comic_id "
                               "join issues i on i.comic_id = g.comic_id where g.gcd_id = ? and i.annual = 0 and i.deleted = 0", (sid,)):
                ours[sid, gcd._number(r[3])] = r
        named = collections.defaultdict(list)
        for r in _single(c):
            named[key(r[2])].append(r)
        said = {b: r for b, *r in c.execute("select w.book, i.comic_id, i.issue_id, s.name, i.number, s.format from swaps w join issues i on "
                                            "i.comic_id = w.got_comic and i.issue_id = w.got_issue and i.annual = 0 join series s on s.comic_id = i.comic_id")}
        for b in books.values():
            got = [said.get(b["id"])] + [ours.get((b["_in"], gcd._number(b["number"])))] if b["number"] else []
            got += [r for r in (named.get(b["_key"], ()) if b["_key"] else ()) if _near(r[5], b["year"]) and not _itself(c, r, b["_key"], me)]
            for r in got:
                k = r and file(r[0], r[1])
                if k:
                    b["have"] = dict(comic_id=r[0], issue_id=r[1], key=k, name=r[2], number=r[3], format=r[4])
                    break
            else:
                r = next((r for r in got if r and (r[4] or "issues") in FORMATS), None)
                b["listed"] = r and dict(comic_id=r[0], issue_id=r[1], name=r[2], number=r[3], format=r[4])

    def own(self, comic_id) -> dict:
        """For a collected edition: its own issue_id -> the database's numbers for that book."""
        c = store.open_db(self.db_path)
        try:
            return self._own(c, comic_id)[0]
        finally:
            c.close()

    def originals(self, book, comic_id=None) -> dict:
        """Where the comics in a book come from, whether or not those series are here: {issues: [{name, year, number, comic_id,
        issue_id (None when it isn't in the catalogue), paths: its files}], known: how many of its pages those account for,
        pages: how many it has, own: pages of comics that aren't from any issue}. Asks the copy; {} without one.
        Every issue with a story in it counts, whole or not: this is for doing without the book."""
        path = self.cat.settings_get(gcd.SETTING, "") or ""
        if not path or not os.path.isfile(path):
            return {}
        g, c = gcd._open(path), store.open_db(self.db_path)
        try:
            r = g.execute("select page_count from gcd_issue where id = ?", (book,)).fetchone()
            if r is None:
                return {}
            links = g.execute("select r.origin_id, r.target_id, o.issue_id, o.page_count from gcd_reprint r join gcd_story o on o.id = r.origin_id "
                              "where r.target_issue_id = ? and +o.type_id = ? and +o.deleted = 0", (book, COMIC)).fetchall()
            stories = {o: (issue, float(n or 0)) for o, _, issue, n in links}
            linked = {t for t, in g.execute("select target_id from gcd_reprint where target_issue_id = ?", (book,)) if t}
            own = sum(float(n or 0) for i, n in g.execute("select id, page_count from gcd_story where issue_id = ? and +deleted = 0 and +type_id = ?",
                                                          (book, COMIC)) if i not in linked and float(n or 0) > SCRAP)
            out, seen = [], set()
            for issue in {i for i, n in stories.values() if n > SCRAP or not n}:
                x = self._original(g, c, issue, comic_id, seen)
                if x:
                    out.append(x)
            return dict(issues=sorted(out, key=lambda x: (x["name"], x["year"] or 0, _order(x["number"]))), own=int(own),
                        known=int(sum(n for _, n in stories.values())), pages=int(float(r[0] or 0)))
        finally:
            g.close()
            c.close()

    @staticmethod
    def _original(g, c, issue, comic_id, seen):
        r = g.execute("select i.series_id, i.number, s.name, s.year_began, i.variant_of_id from gcd_issue i join gcd_series s on "
                      "s.id = i.series_id where i.id = ?", (issue,)).fetchone()
        if r is None or (r[4] or issue) in seen:
            return None
        seen.add(r[4] or issue)
        number, name = gcd._number(r[1]), r[2]
        here = [x for x in c.execute("select i.comic_id, i.issue_id, i.number, i.annual from gcd_series g join issues i on i.comic_id = g.comic_id "
                                     "where g.gcd_id = ? and i.annual = 0 and i.deleted = 0", (r[0],)) if gcd._number(x[2]) == number]
        if not here and "annual" in name.lower():  # kept with its series here, a series of its own there
            bare = key(re.sub("(?i)annual", "", name))
            here = [x[:4] for x in c.execute("select i.comic_id, i.issue_id, i.number, i.annual, s.name from issues i join series s on "
                                             "s.comic_id = i.comic_id where i.annual = 1 and i.deleted = 0")
                    if gcd._number(x[2]) == number and key(x[4]) == bare]
        here = [x for x in here if x[0] != comic_id]
        paths = [p for x in here for p, in c.execute(
            "select path from files where comic_id = ? and issue_id = ? and annual = ? and variant is null union select f.path from bundles b "
            "join files f on f.key = b.key and f.variant is null where b.comic_id = ? and b.issue_id = ? and b.annual = ?", (x[0], x[1], x[3]) * 2)]
        return dict(name=name, year=r[3], number=str(r[1]), series=r[0], paths=paths, comic_id=here[0][0] if here else None, issue_id=here[0][1] if here else None,
                    annual=bool(here and here[0][3]))

    @staticmethod
    def _own(c, comic_id):
        """({its own issue_id: [book ids]}, its row of _single when it was found by name)."""
        me = c.execute("select s.format, g.gcd_id from series s left join gcd_series g on g.comic_id = s.comic_id where s.comic_id = ?", (comic_id,)).fetchone()
        if me is None or me[0] not in FORMATS:
            return {}, None
        out = collections.defaultdict(list)
        if me[1] is not None:
            nums = {gcd._number(n): i for i, n in c.execute("select issue_id, number from issues where comic_id = ? and annual = 0 and deleted = 0", (comic_id,))}
            for i, n in c.execute("select id, number from gcd_books where series_id = ? order by id", (me[1],)):
                iid = nums.get(gcd._number(n)) if n else next(iter(nums.values())) if len(nums) == 1 else None  # no number: the series' only one
                if iid is not None:
                    out[iid].append(i)
        if out:
            return dict(out), None
        for r in _single(c, comic_id):
            ids = [i for i, y in c.execute("select id, year from gcd_books where key = ? and key <> '' order by id", (key(r[2]),)) if _near(r[5], y)]
            return ({r[1]: ids} if ids else {}), r
        return {}, None

    @staticmethod
    def _collects(c, comic_id) -> list:
        own, mine = Books._own(c, comic_id)
        ids = {i for books in own.values() for i in books}
        out = {}
        for i in ids:
            for cid, name, year, iid, number, had in c.execute(
                    "select s.comic_id, s.name, s.year, i.issue_id, i.number, exists (select 1 from files f where f.comic_id = i.comic_id "
                    "and f.issue_id = i.issue_id and f.annual = 0 and f.variant is null) from gcd_inside n join series s on s.comic_id = n.comic_id "
                    "join issues i on i.comic_id = n.comic_id and i.issue_id = n.issue_id and i.annual = 0 where n.book = ?", (i,)):
                if cid != comic_id and not (mine and _itself(c, mine, key(mine[2]), key(name))):
                    out.setdefault(cid, (name, year, {}))[2][iid] = (number, had)
        return [dict(comic_id=cid, name=name, year=year, numbers=sorted((n for n, _ in got.values()), key=_order), have=sum(h for _, h in got.values()))
                for cid, (name, year, got) in sorted(out.items(), key=lambda x: (-len(x[1][2]), x[1][0] or ""))]


def _single(c, comic_id=None):
    """The catalogue's one-book series: (comic_id, issue_id, name, number, format, year)."""
    return c.execute("select s.comic_id, min(i.issue_id), s.name, i.number, s.format, s.year from series s join issues i on i.comic_id = s.comic_id "
                     "and i.annual = 0 and i.deleted = 0 where s.format in (%s) %s group by s.comic_id having count(*) = 1"
                     % (",".join("?" * len(FORMATS)), "and s.comic_id = ?" if comic_id else ""),
                     FORMATS + ((comic_id,) if comic_id else ())).fetchall()


def _itself(c, r, book, series) -> bool:
    """A one-shot with the very name of the series is likely that series' own first issue, not the book of it: unless
    its file is as thick as a book. r: its row of _single."""
    if r[4] != "oneshot" or book != series:
        return False
    n = c.execute("select max(p.pages) from files f join page_counts p on p.key = f.key where f.comic_id = ? and f.issue_id = ? "
                  "and f.variant is null", (r[0], r[1])).fetchone()[0]
    return (n or 0) < THICK


def _near(a, b) -> bool:
    a, b = _int(a), _int(b)
    return a is not None and b is not None and abs(a - b) <= 1
