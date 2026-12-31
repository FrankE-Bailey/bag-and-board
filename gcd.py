"""Cover names from the Grand Comics Database (comics.org, CC BY-SA 4.0): what an issue's variant covers are called, so
the ones in the library can be named and the ones that aren't can be listed.

Its site refuses programs, so this reads a copy of its whole database that the person downloaded from there (SQLite, 7 GB).
The file is only read, and only the series in the catalogue: their variants' names are kept in the app's own database,
after which the copy is needed again only for series added later. It is read through its indexes, a few rows at a time:
reading its tables whole takes many minutes."""
import collections
import json
import logging
import os
import re
import sqlite3
import threading
import time
import urllib.parse

import matcher
import store

log = logging.getLogger(__name__)

SETTING = "gcd_dump"
ENGLISH = 25  # stddata_language's id
BATCH = 50  # series saved at a time: a save each is slow on a hard disk
IDLE = 1800  # seconds between looks for series added since
CREDIT = "Names from the Grand Comics Database (comics.org), CC BY-SA 4.0"
# the same cover sold with another price or barcode: nothing to collect
SAME_COVER = re.compile(r"^(?:british|canadian|australian|u\.?k\.?|newsstand|direct(?: edition| sales)?|whitman|mark jewelers?.*|"
                        r".*\bprice variant|.*\bcover price)$", re.I)


class GcdError(Exception):
    """Why the copy can't be read, said for the page."""


def check(path):
    """The path if it's a copy of the database, else GcdError."""
    if not isinstance(path, str) or not os.path.isabs(path) or not os.path.isfile(path):
        raise GcdError("There's no file at that path")
    try:
        c = _open(path)
        try:
            c.execute("select id, name, year_began, issue_count, publisher_id, language_id, deleted from gcd_series limit 1").fetchone()
            c.execute("select id, series_id, number, variant_of_id, variant_name, deleted from gcd_issue limit 1").fetchone()
            c.execute("select id, name from gcd_publisher limit 1").fetchone()
        finally:
            c.close()
    except sqlite3.Error:
        raise GcdError("That file isn't the Grand Comics Database's SQLite copy") from None
    return path


def _open(path):
    p = urllib.parse.quote(os.path.abspath(path).replace("\\", "/"), safe="/:")
    return sqlite3.connect("file:%s%s?mode=ro&immutable=1" % ("" if p.startswith("/") else "/", p), uri=True)


def _words(s) -> set:
    return set(re.findall(r"[a-z0-9]+", (s or "").lower())) - {"comics", "publishing", "entertainment", "press", "books", "the"}


def best(mine: dict, rows: list):
    """The database's series that is ours, or None. mine: {year, publisher, total}; rows: (id, year, issues, publisher), all
    of our series' name. The nearest year, then the nearest number of issues: a collection often shares its series' name."""
    if not mine["year"]:
        return None
    total, ranked = mine["total"] or 0, []
    for r in rows:
        off = abs((r[1] or 0) - mine["year"])
        if off > 1:
            continue
        same = bool(_words(mine["publisher"]) & _words(r[3]))
        gap = abs((r[2] or 0) - total) if total else 0
        if not same and gap > max(2, total // 2):  # another publisher's comic of the same name
            continue
        ranked.append(((not same, gap > max(2, total // 4), off, gap, -(r[2] or 0)), r[0]))
    return min(ranked)[1] if ranked else None


# --- telling whether a cover in the library is one of the database's
_DULL = {"variant", "variants", "cover", "covers", "by", "the", "and", "of", "a", "an", "with", "in", "for", "edition", "ri", "re",
         "retailer", "incentive", "exclusive", "only", "art", "artist", "comic", "comics", "vc", "extra", "print", "printing", "ptg"}
_ORDINAL = {"second": 2, "third": 3, "fourth": 4, "fifth": 5, "sixth": 6, "seventh": 7, "eighth": 8, "ninth": 9, "tenth": 10}


def _read(name) -> tuple:
    """(cover letter, printing, ratio, telling words) of a cover's name."""
    s = (name or "").lower().replace("&", " and ").replace("’", "'")
    m = re.search(r"\b(?:cover|cvr)\s+([a-z])\b", s)
    letter = m.group(1) if m else None
    if m:
        s = s[:m.start()] + " " + s[m.end():]
    printing = None
    m = re.search(r"\b(?:(\d+)(?:st|nd|rd|th)|(%s))\s+(?:print|printing|ptg)\b" % "|".join(_ORDINAL), s)
    if m:
        printing = int(m.group(1)) if m.group(1) else _ORDINAL[m.group(2)]
        s = s[:m.start()] + " " + s[m.end():]
    m = re.search(r"\b1\s*(?:-in-|:|/|\s+in\s+)\s*(\d+)\b", s)
    ratio = m.group(1) if m else None
    if m:
        s = s[:m.start()] + " " + s[m.end():]
    words = {w for w in re.findall(r"[^\W_]+", re.sub(r"'s\b", "", s)) if len(w) > 1 and w not in _DULL and not w.isdigit()}
    return letter, printing, ratio, words


def says_nothing(name) -> bool:
    """Whether a cover's name ("Variant Cover") gives nothing to tell it by."""
    return not any(_read(name))


def likeness(a, b) -> float:
    """How sure it is that two names mean the same cover: 0 for not at all."""
    (la, pa, ra, wa), (lb, pb, rb, wb) = _read(a), _read(b)
    if (la and lb and la != lb) or pa != pb or (ra and rb and ra != rb):
        return 0.0
    both = wa & wb
    if wa and wb and not both:
        return 0.0
    share = len(both) / min(len(wa), len(wb)) if both else 0.0
    if both and share < 0.5:
        return 0.0
    out = share + (1.0 if la and la == lb else 0.0) + (0.5 if ra and ra == rb else 0.0)
    if pa and not (wa and wb):
        out += 0.5  # the second printing, with nothing said against it
    return out + len(both) / 100.0


def pair(held: list, known: list) -> dict:
    """{index in held: index in known}: each name used once, the surest first. A tie says nothing, so it is left out."""
    scores = sorted(((likeness(h, k), n, m) for n, h in enumerate(held) for m, k in enumerate(known)), reverse=True)
    out, used = {}, set()
    for s, n, m in scores:
        if s <= 0 or n in out or m in used:
            continue
        if any(s2 == s and n2 == n and m2 != m and m2 not in used for s2, n2, m2 in scores):
            continue
        out[n] = m
        used.add(m)
    return out


def mark(path: str) -> str:
    """Which copy this is: gcd_series' dump. "" when it isn't there."""
    try:
        st = os.stat(path)
    except (OSError, ValueError):
        return ""
    return "%d:%d" % (st.st_size, int(st.st_mtime))


def _number(n) -> str:
    s = str(n if n is not None else "").strip().lower()
    return s.lstrip("0") or "0" if s.isdigit() else s


class CoverNames:
    def __init__(self, db_path, cat, feed=None, wall=time.time, sleep=time.sleep):
        self.db_path, self.cat, self.feed, self.wall, self.sleep = db_path, cat, feed, wall, sleep
        self.state = {"running": False, "done": 0, "total": 0, "error": None}
        self.wake = threading.Event()
        self.after = None  # what else reads the copy, once the series are matched to it
        self.lock = threading.Lock()

    def _q(self, sql, args=()):
        c = store.open_db(self.db_path)
        try:
            return c.execute(sql, args).fetchall()
        finally:
            c.close()

    # --- what the pages ask for
    def path(self) -> str:
        return self.cat.settings_get(SETTING, "") or ""

    def status(self) -> dict:
        [(looked, matched)] = self._q("select count(*), count(gcd_id) from gcd_series")
        [(names,)] = self._q("select count(*) from gcd_covers")
        p = self.path()
        return dict(self.state, path=p, there=bool(p) and os.path.isfile(p), looked=looked, matched=matched, names=names, credit=CREDIT)

    def names(self, comic_id, number) -> list:
        """What the database calls an issue's variant covers, in its order."""
        return [n for n, in self._q("select name from gcd_covers where comic_id = ? and number = ? order by id",
                                    (comic_id, _number(number)))]

    def covers(self, comic_id, number, held) -> dict:
        """held: [(key, label)] of the issue's variants in the library -> {named: {key: name}, missing: [names], unnamed: how many
        of the held ones have a name that says too little to tell}."""
        known = self.names(comic_id, number)
        got = pair([label for _, label in held], known)
        dumb = sum(1 for n, (_, label) in enumerate(held) if n not in got and not any(_read(label)))
        return {"named": {held[n][0]: known[m] for n, m in got.items()},
                "missing": [k for m, k in enumerate(known) if m not in got.values()],
                "unnamed": dumb, "known": len(known), "credit": CREDIT}

    # --- reading the copy
    def run_once(self) -> int:
        """Read the names for every series not read from this copy yet: how many series were looked for."""
        path = self.path()
        if not path or not self.lock.acquire(blocking=False):
            return 0
        try:
            if not os.path.isfile(path):  # moved or unplugged: what was read stays
                return 0
            now = mark(path)
            todo = self._q("select s.comic_id, s.name, s.year, s.publisher, s.total, s.alt_names from series s left join gcd_series g "
                           "on g.comic_id = s.comic_id and g.dump = ? where g.comic_id is null", (now,))
            if not todo:
                return 0
            self.state.update(running=True, done=0, total=len(todo), error=None)
            check(path)
            g = _open(path)
            try:
                self._read_all(g, todo, now)
            finally:
                g.close()
            return len(todo)
        except (GcdError, sqlite3.Error, OSError) as e:
            self.state["error"] = str(e) if isinstance(e, GcdError) else "The copy couldn't be read (%s)" % type(e).__name__
            log.warning("GCD copy: %s", e)
            return 0
        finally:
            self.state["running"] = False
            self.lock.release()

    def _read_all(self, g, todo, mark):
        want = {}
        for cid, name, _, _, _, alts in todo:
            for n in [name] + (json.loads(alts) if alts else []):
                want.setdefault(matcher.normalise_series(n or ""), set()).add(cid)
        want.pop("", None)
        cands = collections.defaultdict(list)
        for i, name in g.execute("select id, name from gcd_series"):  # the name index alone answers this
            for cid in want.get(matcher.normalise_series(name or ""), ()):
                cands[cid].append(i)
        # every variant's id: which of a series' issues are variants, without reading the issues
        variants = {i for i, in g.execute("select id from gcd_issue where deleted = 0 and variant_of_id is not null")}
        ready = []
        for n, (cid, name, year, publisher, total, _) in enumerate(todo):
            y = re.search(r"\d{4}", str(year or ""))
            rows = []
            for i in cands.get(cid, ()):
                r = g.execute("select s.id, s.year_began, s.issue_count, p.name, s.language_id, s.deleted from gcd_series s "
                              "left join gcd_publisher p on p.id = s.publisher_id where s.id = ?", (i,)).fetchone()
                if r and r[4] == ENGLISH and not r[5]:
                    rows.append(r[:4])
            sid = best({"year": int(y.group()) if y else None, "publisher": publisher, "total": total}, rows)
            found = []
            if sid is not None:
                ids = sorted(i for i, in g.execute("select id from gcd_issue where series_id = ?", (sid,)) if i in variants)
                for i in ids:
                    number, vname = g.execute("select number, variant_name from gcd_issue where id = ?", (i,)).fetchone()
                    vname = re.sub(r"\s+", " ", vname or "").strip()
                    if vname and not SAME_COVER.match(vname):
                        found.append((i, cid, _number(number), vname))
            ready.append((cid, sid, found))
            if len(ready) == BATCH or n + 1 == len(todo):
                self._keep(ready, mark)
                ready = []
                self.state["done"] = n + 1

    def _keep(self, ready, mark):
        c = store.open_db(self.db_path)
        try:
            with c:
                for cid, sid, found in ready:
                    if c.execute("select 1 from series where comic_id = ?", (cid,)).fetchone() is None:
                        continue  # taken out meanwhile
                    c.execute("insert or replace into gcd_series (comic_id, gcd_id, dump, at) values (?, coalesce(?, (select gcd_id from gcd_series "
                              "where comic_id = ? and dump = '')), ?, ?)", (cid, sid, cid, mark, self.wall()))  # '': swap_get knew which it was
                    c.execute("delete from gcd_covers where comic_id = ?", (cid,))
                    c.executemany("insert or replace into gcd_covers (id, comic_id, number, name) values (?, ?, ?, ?)", found)
        finally:
            c.close()

    def start(self):
        threading.Thread(target=self._loop, daemon=True, name="gcd-names").start()

    def _loop(self):
        self.sleep(30)
        while True:
            try:
                n = self.run_once()
                if n > 5 and self.feed is not None:
                    s = self.status()
                    self.feed.add("catalogue", "Grand Comics Database: %d cover names for %d series" % (s["names"], s["matched"]))
                if self.after is not None:
                    self.after()
            except Exception:  # noqa: BLE001 - never stop the thread
                log.exception("reading cover names failed")
            self.wake.wait(IDLE)
            self.wake.clear()
