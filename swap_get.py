"""Get what a Replace is waiting for: the trade that would hold the single issues, or the single issues a trade is made of.

Each is marked Wanted and searched for at once, the best copy downloading by itself. One whose series isn't in the
catalogue is found on ComicVine and added first, with only what's needed wanted. When it isn't plain which ComicVine
series it is, nothing is added and the person is asked. Nothing is replaced here: swap.Swapper.ready says when that can be."""
import datetime
import os
import threading
import time

import comicvine
import gcd
import matcher
import store
import trades
from catalogue import COLLECTED, CatalogueError
from swap import SwapRefused

OPTIONS = 10  # ComicVine series offered when it isn't plain which one it is


def _near(a, b, by=1) -> bool:
    a, b = trades._year(a), trades._year(b)
    return a is None or b is None or abs(a - b) <= by


def _format(v):
    return trades.guess_format(v.get("name"), v.get("deck"), v.get("issues"))


def _only(fit, year):
    """The only one, or the only one from that very year."""
    if len(fit) > 1:
        fit = [v for v in fit if year and trades._year(v["start_year"]) == int(year)]
    return fit[0] if len(fit) == 1 else None


def pick_trade(book: dict, volumes: list):
    """The ComicVine series that is this book: one-book series of its full name from its year, or else the run of trades of
    its name that reaches its number. None when there isn't exactly one."""
    n = matcher.normalise_series
    whole = {n("%s %s" % (book["name"], book["title"])), n(book["title"])} if book["title"] else set()
    one = [v for v in volumes if n(v["name"] or "") in whole and v["issues"] == 1 and _near(v["start_year"], book["year"])]
    if not one:
        num = int(book["number"]) if str(book["number"]).isdigit() else 1
        one = [v for v in volumes if n(v["name"] or "") == n(book["name"]) and _format(v) in COLLECTED and v["issues"] >= num
               and (trades._year(v["start_year"]) or 0) <= (book["year"] or 9999) + 1
               and (v["issues"] > 1 or _near(v["start_year"], book["year"]))]
    return _only(one, book["year"])


def pick_series(name, year, volumes: list):
    """The ComicVine series of single issues of this name and year; None when there isn't exactly one."""
    n = matcher.normalise_series
    fit = [v for v in volumes if n(v["name"] or "") == n(name) and _format(v) not in COLLECTED and _near(v["start_year"], year)]
    return _only(fit, year)


class Getter:
    def __init__(self, cat, cv, editor, runner, swapper, roots, feed=None, today=None, annuals_on=True, clock=time.time):
        self.cat, self.cv, self.editor, self.runner, self.swapper, self.roots = cat, cv, editor, runner, swapper, roots
        self.feed, self.annuals_on, self.clock = feed, annuals_on, clock
        self.today = today or (lambda: datetime.date.today().isoformat())
        self._lock = threading.Lock()  # two presses never add a series twice

    def get(self, cid, book: int, picked=None) -> dict:
        """book: a book of swap.Swapper's plan or collected.Books.of. picked: {key of a `choose` entry: ComicVine series}.
        {searching: [{comic_id, name, numbers, job}], added: [names], choose: [{key, name, year, numbers, options}], problems}."""
        with self._lock:
            r = self.swapper._q("select format from series where comic_id = ?", (cid,))
            if not r:
                raise KeyError(cid)
            out = dict(searching=[], added=[], choose=[], problems=[])
            fmt = r[0][0]
            (self._book if fmt not in trades.COLLECTED + ("oneshot",) else self._issues)(cid, book, picked or {}, out)
            return out

    # --- the trade for single issues
    def _book(self, cid, book, picked, out):
        b = next((b for b in self.swapper.books.of(cid)["books"] if b["id"] == book), None)
        if b is None:
            raise SwapRefused("Something has changed since; look at the list again")
        if b["have"]:
            raise SwapRefused("You have that one already")
        got = b["listed"]
        if got is None:
            name = b["name"] if not b["title"] or matcher.normalise_series(b["title"]).startswith(matcher.normalise_series(b["name"])) else "%s %s" % (b["name"], b["title"])
            ask = b["title"] if b["title"] and name == b["name"] else name
            v = self._volume("book", ask, b["year"], [b["number"]] if b["number"] else [], picked, out, lambda vs: pick_trade(b, vs), trade=True)
            if v is None:
                return
            rows = self._add(v, _format(v) if _format(v) in COLLECTED else "trade", out)
            fit = [i for i, n in rows if b["number"] and gcd._number(n) == gcd._number(b["number"])] or ([rows[0][0]] if len(rows) == 1 else [])
            if not fit:
                out["problems"].append("%s has no #%s on ComicVine" % (v["name"], b["number"]))
                return
            got = dict(comic_id=v["volume_id"], issue_id=fit[0])
        self._watch(cid, book, got)
        self._search(got["comic_id"], [(got["issue_id"], 0)], out)

    # --- the single issues of a trade
    def _issues(self, cid, book, picked, out):
        o = self.swapper.books.originals(book, cid)
        if book not in {i for ids in self.swapper.books.own(cid).values() for i in ids} or not o:
            raise SwapRefused("Something has changed since; look at the list again")
        self._watch(cid, book)
        here, away = {}, {}
        for x in o["issues"]:
            if any(os.path.isfile(p) for p in x["paths"]):
                continue
            if x["comic_id"]:
                if not picked:  # an answer about one that was unsure: the rest went the first time
                    here.setdefault(x["comic_id"], []).append((x["issue_id"], 1 if x["annual"] else 0))
            elif not picked or str(x["series"]) in picked:
                away.setdefault(x["series"], []).append(x)
        for sid, xs in away.items():
            numbers = [x["number"] for x in xs]
            v = self._volume(str(sid), xs[0]["name"], xs[0]["year"], numbers, picked, out, lambda vs, x=xs[0]: pick_series(x["name"], x["year"], vs))
            if v is None:
                continue
            rows = {gcd._number(n): i for i, n in self._add(v, None, out)}
            self._link(v["volume_id"], sid)
            lost = [n for n in numbers if gcd._number(n) not in rows]
            if lost:
                out["problems"].append("%s has no #%s on ComicVine" % (v["name"], ", #".join(lost)))
            if len(lost) < len(numbers):
                here.setdefault(v["volume_id"], []).extend((rows[gcd._number(n)], 0) for n in numbers if n not in lost)
        for c2, keys in here.items():
            self._search(c2, keys, out)

    # --- ComicVine
    def _volume(self, key, name, year, numbers, picked, out, pick, trade=False):
        """The ComicVine series for one thing that isn't in the catalogue, or None after saying what to choose from."""
        try:
            if key in picked:
                return self.cv.volume(str(picked[key]), priority="user")
            found = self.cv.search_volumes(name)
        except comicvine.ComicVineError as e:
            return self._stop(out, str(e))
        except comicvine.ComicVineBusy as e:
            return self._stop(out, str(e))
        v = pick(found)
        if v is None:
            found = sorted(found, key=lambda v: (_format(v) in COLLECTED) != trade)[:OPTIONS]
            out["choose"].append(dict(key=key, name=name, year=year, numbers=numbers, options=found))
        return v

    @staticmethod
    def _stop(out, why):
        if out["added"]:  # some of it is done: say so with the rest
            out["problems"].append(why)
            return None
        raise SwapRefused(why)

    def _add(self, v, fmt, out) -> list:
        """The series' (issue_id, number), once it's in the catalogue."""
        vid = v["volume_id"]
        if vid not in self.cat.comics_info():
            try:
                trades.add_from_cv(self.cv, self.cat, self.roots(), vid, fmt, self.feed, issue_status="Skipped")
            except trades.AddError as e:
                raise SwapRefused(str(e))
            out["added"].append(v["name"])
        return self.swapper._q("select issue_id, number from issues where comic_id = ? and annual = 0 and deleted = 0", (vid,))

    # --- what's kept
    def _write(self, sql, args):
        c = store.open_db(self.cat.path)
        try:
            with c:
                c.execute(sql, args)
        finally:
            c.close()

    def _watch(self, cid, book, got=None):
        self._write("insert or replace into swaps (comic_id, book, got_comic, got_issue, at) values (?, ?, ?, ?, ?)",
                    (cid, book, got and got["comic_id"], got and got["issue_id"], self.clock()))

    def _link(self, cid, sid):
        """This ComicVine series is that one of the database's. No copy is named, so gcd.CoverNames still reads its covers."""
        self._write("insert or replace into gcd_series (comic_id, gcd_id, dump, at) values (?, ?, '', ?)", (cid, sid, self.clock()))

    # --- searching
    def _search(self, cid, keys, out):
        self.editor.set_issues(cid, keys, "Wanted")
        want = {(i, bool(a)) for i, a in keys}
        go = [i for i in self.cat.search_issues(cid, [i for i, _ in keys], self.annuals_on, self.today()) if (i["issue_id"], bool(i["annual"])) in want]
        numbers = dict(((i, bool(a)), n) for i, a, n in self.swapper._q("select issue_id, annual, number from issues where comic_id = ?", (cid,)))
        name = self.swapper._q("select name from series where comic_id = ?", (cid,))[0][0]
        rest = want - {(i["issue_id"], bool(i["annual"])) for i in go}
        if rest:
            out["problems"].append("%s #%s isn't out yet, or can't be searched for" % (name, ", #".join(sorted(str(numbers.get(k, "?")) for k in rest))))
        if go:
            job = self.runner.submit(cid, name, go, auto=True, aside=True)
            out["searching"].append(dict(comic_id=cid, name=name, numbers=[str(i["number"]) for i in go], job=job))
