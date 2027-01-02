"""OPDS 1.2: the library as a catalogue tablet apps (Chunky, Panels, KyBook...) can browse, download from and stream
pages from (the Page Streaming Extension). Navigation: recently added, series A-Z, publishers, franchises, hero
families, reading lists; each issue is an entry with its best copy to download, its cover, and a page-stream link.
Open on the home network, like the app itself."""
import datetime
import re
import time
import unicodedata
import urllib.parse
from xml.sax.saxutils import escape, quoteattr

import franchises
import store

PER_PAGE = 50
COUNT_BUDGET = 8.0  # seconds a feed may spend counting pages it hasn't seen; the rest go without page streaming
SEARCH = "application/opensearchdescription+xml"
NAV = "application/atom+xml;profile=opds-catalog;kind=navigation"
ACQ = "application/atom+xml;profile=opds-catalog;kind=acquisition"
TYPES = {"cbz": "application/vnd.comicbook+zip", "zip": "application/vnd.comicbook+zip",
         "cbr": "application/vnd.comicbook-rar", "rar": "application/vnd.comicbook-rar",
         "pdf": "application/pdf"}
ROOT = [("continue", "Continue reading", "Where you left off, and what comes next"),
        ("pile", "Read next", "The pile you made"),
        ("recent", "Recently added", "The newest files in the library"),
        ("unread", "Unread", "What you haven't finished, by series"),
        ("series", "Series A–Z", "Every series you have files for"),
        ("publishers", "Publishers", "Series by publisher"),
        ("franchises", "Franchises", "Star Trek, Star Wars and the like, whoever published them"),
        ("heroes", "Hero families", "Batman, X-Men and the like"),
        ("lists", "Reading lists", "Your lists and kept story arcs")]


def _natural(s):
    return [(0, int(t), "") if t.isdigit() else (1, 0, t) for t in re.split(r"(\d+)", str(s or "").lower()) if t]


def _fold(s):
    return "".join(c for c in unicodedata.normalize("NFD", str(s or "").lower()) if not unicodedata.combining(c))


def _rank(f):
    """The copy to offer: digital, then the tallest, then the largest (as the series page picks it)."""
    return (f["kind"] == "digital", f["height"] or 0, f["size"] or 0)


class Shelf:
    """What the feeds and the reader need from the index: each issue's best copy, with a label."""

    def __init__(self, db_path: str, count_pages=None):
        self.db_path, self.count_pages = db_path, count_pages

    def _kept_q(self, sql):
        """A question about the whole library, its answer remembered until the database changes."""
        return store.remembered(self.db_path, ("shelf", sql), lambda: self._q(sql))

    def _q(self, sql, args=()):
        c = store.open_db(self.db_path)
        try:
            return c.execute(sql, args).fetchall()
        finally:
            c.close()

    _COLS = ("key", "path", "size", "mtime", "height", "kind", "comic_id", "issue_id", "annual", "added", "number",
             "int_number", "series", "year", "publisher")
    _SELECT = ("select f.key, f.path, f.size, f.mtime, f.height, f.kind, f.comic_id, f.issue_id, f.annual, "
               "coalesce(a.at, f.seen_at) as added, "
               "i.number, i.int_number, s.name, s.year, s.publisher from files f "
               "join issues i on i.comic_id = f.comic_id and i.issue_id = f.issue_id and i.annual = f.annual "
               "join series s on s.comic_id = f.comic_id "
               "left join added a on a.comic_id = f.comic_id and a.issue_id = f.issue_id and a.annual = f.annual "
               "where f.variant is null")

    def _best(self, rows) -> list:
        best = {}
        for r in rows:
            f = dict(zip(self._COLS, r))
            k = (f["comic_id"], f["issue_id"], f["annual"])
            if k not in best or _rank(f) > _rank(best[k]):
                best[k] = f
        for f in best.values():
            f["label"] = "%s%s #%s" % (f["series"], " Annual" if f["annual"] else "", f["number"])
        return list(best.values())

    def series_issues(self, comic_id) -> list:
        out = self._best(self._q(self._SELECT + " and f.comic_id = ?", (str(comic_id),)))
        return sorted(out, key=lambda f: (f["annual"], f["int_number"] if f["int_number"] is not None else 1e12,
                                          _natural(f["number"])))

    def book(self, key):
        """A matched file with its issue's label, or None."""
        rows = self._q(self._SELECT + " and f.key = ?", (key,))
        return self._best(rows)[0] if rows else None

    def issue_copy(self, comic_id, issue_id, annual):
        """An issue's best copy, or None when the library has no file of it; for an issue held only in a bundle,
        the bundle file under that issue's id and label (open it with the issue to read just that one)."""
        args = (str(comic_id), str(issue_id), 1 if annual else 0)
        got = self._best(self._q(self._SELECT + " and f.comic_id = ? and f.issue_id = ? and f.annual = ?", args))
        if got:
            return got[0]
        r = self._q("select b.key, i.number, s.name from bundles b join files f on f.key = b.key and f.variant is null "
                    "join issues i on i.comic_id = b.comic_id and i.issue_id = b.issue_id and i.annual = b.annual "
                    "join series s on s.comic_id = b.comic_id where b.comic_id = ? and b.issue_id = ? and b.annual = ?",
                    args)
        if not r:
            return None
        f = self.book(r[0][0])
        return dict(f, issue_id=str(issue_id), annual=args[2], number=r[0][1],
                    label="%s%s #%s" % (r[0][2], " Annual" if annual else "", r[0][1]))

    def bundle_issues(self, key) -> list:
        """The issues a bundle file holds (its own and those it was marked as covering), in issue order, each
        {issue_id, annual, number, label}; [] when the file isn't a bundle."""
        rows = self._q("select i.issue_id, i.annual, i.number, i.int_number, s.name from bundles b "
                       "join issues i on i.comic_id = b.comic_id and i.issue_id = b.issue_id and i.annual = b.annual "
                       "join series s on s.comic_id = b.comic_id where b.key = ? "
                       "union select i.issue_id, i.annual, i.number, i.int_number, s.name from files f "
                       "join issues i on i.comic_id = f.comic_id and i.issue_id = f.issue_id and i.annual = f.annual "
                       "join series s on s.comic_id = f.comic_id "
                       "where f.key = ? and exists (select 1 from bundles b where b.key = f.key)", (key, key))
        rows.sort(key=lambda r: (r[1], r[3] if r[3] is not None else 1e12, _natural(r[2])))
        return [{"issue_id": r[0], "annual": bool(r[1]), "number": r[2],
                 "label": "%s%s #%s" % (r[4], " Annual" if r[1] else "", r[2])} for r in rows]

    def after_bundle(self, key):
        """The series' next issue with a file that the bundle doesn't hold, or None."""
        b = self.book(key)
        if b is None:
            return None
        inside = {(h["issue_id"], h["annual"]) for h in self.bundle_issues(key)}
        items = self.series_issues(b["comic_id"])
        at = next((k for k, f in enumerate(items) if f["key"] == key
                   or (f["issue_id"], bool(f["annual"])) == (b["issue_id"], bool(b["annual"]))), None)
        return next((f for f in items[at + 1:] if (f["issue_id"], bool(f["annual"])) not in inside), None) \
            if at is not None else None

    def next_read(self, f):
        """What to read after issue copy f (issue_copy's): the next issue in its bundle, else in the series."""
        held = self.bundle_issues(f["key"])
        if not held:
            return self.next_in_series(f["key"])
        at = next((k for k, h in enumerate(held) if (h["issue_id"], h["annual"]) == (f["issue_id"], bool(f["annual"]))), None)
        if at is not None and at + 1 < len(held):
            return self.issue_copy(f["comic_id"], held[at + 1]["issue_id"], held[at + 1]["annual"])
        return self.after_bundle(f["key"])

    def next_in_series(self, key):
        """The next issue of the same series (issues, then annuals) that has a file, from any copy of this one."""
        rows = self._q("select comic_id, issue_id, annual from files where key = ?", (key,))
        if not rows or rows[0][0] is None:
            return None
        cid, iid, annual = rows[0]
        items = self.series_issues(cid)
        at = next((n for n, f in enumerate(items) if (f["issue_id"], f["annual"]) == (iid, annual)), None)
        return items[at + 1] if at is not None and at + 1 < len(items) else None

    def recent(self, limit: int = 200) -> list:
        def work():
            rows = self._q(self._SELECT + " order by added desc limit ?", (limit * 3,))
            return sorted(self._best(rows), key=lambda f: -(f["added"] or 0))[:limit]
        return [dict(f) for f in store.remembered(self.db_path, ("recent", limit), work)]

    def series_with_files(self) -> list:
        return [{"comic_id": r[0], "name": r[1], "year": r[2], "publisher": r[3], "count": r[4]} for r in self._kept_q(
            "select s.comic_id, s.name, s.year, s.publisher, count(distinct f.issue_id || ':' || f.annual) "
            "from series s join files f on f.comic_id = s.comic_id where f.variant is null "
            "group by s.comic_id order by lower(s.name), s.year")]

    _DONE = "exists (select 1 from reading r where r.comic_id = f.comic_id and r.issue_id = f.issue_id and r.annual = f.annual and r.finished = 1)"

    def series_unread(self) -> list:
        """series_with_files, only those with issues not finished, count: how many."""
        return [{"comic_id": r[0], "name": r[1], "year": r[2], "publisher": r[3], "count": r[4]} for r in self._kept_q(
            "select s.comic_id, s.name, s.year, s.publisher, count(distinct f.issue_id || ':' || f.annual) "
            "from series s join files f on f.comic_id = s.comic_id where f.variant is null and not " + self._DONE +
            " group by s.comic_id order by lower(s.name), s.year")]

    def unread_issues(self, comic_id) -> list:
        done = {(r[0], r[1]) for r in self._q("select issue_id, annual from reading where comic_id = ? and finished = 1", (str(comic_id),))}
        return [f for f in self.series_issues(comic_id) if (f["issue_id"], f["annual"]) not in done]

    def places(self) -> dict:
        """(comic, issue, annual) -> (page from 0, when) of what's begun and not finished."""
        return {(r[0], r[1], r[2]): (r[3], r[4]) for r in self._q("select comic_id, issue_id, annual, page, updated from reading where finished = 0")}

    def search(self, words) -> tuple:
        """(series with every word in the name, or as the year; issues of that number when the last word is one)."""
        words = _fold(words).split()[:12]
        if not words:
            return [], []
        rows = self.series_with_files()
        fit = lambda ws: [r for r in rows if all(w in _fold(r["name"]) or w == str(r["year"]) for w in ws)]  # noqa: E731
        issues, m = [], re.fullmatch(r"#?0*([0-9][0-9.]*)", words[-1])
        if m and len(words) > 1:
            ids = [r["comic_id"] for r in fit(words[:-1])][:500]
            got = self._best(self._q(self._SELECT + " and i.number = ? and f.comic_id in (%s)" % ",".join("?" * len(ids)), [m.group(1)] + ids)) if ids else []
            issues = [dict(f, label="%s%s%s #%s" % (f["series"], " (%s)" % f["year"] if f["year"] else "", " Annual" if f["annual"] else "", f["number"]))
                      for f in sorted(got, key=lambda f: (ids.index(f["comic_id"]), f["annual"]))]
        return fit(words), issues

    def franchise_folders(self) -> dict:
        """Franchises with series that have files: id -> {id, name, kind, series}, its series A to Z."""
        c = store.open_db(self.db_path)
        try:
            grouped = franchises.by_series(c)
        finally:
            c.close()
        out = {}
        for r in self.series_with_files():
            for f in grouped.get(r["comic_id"], []):
                out.setdefault(f["id"], dict(f, series=[]))["series"].append(r)
        return out

    def keys_issues(self, issue_ids) -> list:
        """Best copies for catalogue issue ids (a reading list's), in the order given; issues without a file are
        left out."""
        ids = [str(i) for i in issue_ids]
        if not ids:
            return []
        got = {f["issue_id"]: f for f in self._best(self._q(
            self._SELECT + " and f.issue_id in (%s)" % ",".join("?" * len(ids)), ids)) if not f["annual"]}
        return [got[i] for i in ids if i in got]

    def to_read(self, items) -> list:
        """A reading list's items, each one the library has with its best copy's key (a bundle's, for an issue held only in one)
        and where the reader left it (reading, or None)."""
        have = [i for i in items if i["group"] == "have"]
        if not have:
            return items
        ids = [i["issue_id"] for i in have]
        marks = ",".join("?" * len(ids))
        keys = {(f["comic_id"], f["issue_id"], bool(f["annual"])): f["key"]
                for f in self._best(self._q(self._SELECT + " and f.issue_id in (%s)" % marks, ids))}
        left = {(r[0], r[1], bool(r[2])): {"page": r[3], "pages": r[4], "finished": bool(r[5])} for r in self._q(
            "select comic_id, issue_id, annual, page, pages, finished from reading where issue_id in (%s)" % marks, ids)}
        for i in have:
            k = (i["comic_id"], i["issue_id"], bool(i["annual"]))
            i["key"] = keys.get(k) or (self.issue_copy(*k) or {}).get("key")
            i["reading"] = left.get(k)
        return items

    def page_count(self, f, count: bool = True):
        """The file's page count from the cache, or (count) counted now and kept; None if it isn't known."""
        r = self._q("select pages from page_counts where key = ? and size = ? and mtime = ?",
                    (f["key"], f["size"] or 0, f["mtime"] or 0))
        if r:
            return r[0][0]
        if self.count_pages is None or not count:
            return None
        try:
            n = self.count_pages(f["path"])
        except Exception:  # noqa: BLE001 - a file that can't be read is still offered for download
            return None
        c = store.open_db(self.db_path)
        try:
            with c:
                c.execute("insert or replace into page_counts (key, size, mtime, pages) values (?, ?, ?, ?)",
                          (f["key"], f["size"] or 0, f["mtime"] or 0, n))
        finally:
            c.close()
        return n


# ---------- the feeds ----------

def _now():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _link(rel, href, typ, extra=""):
    return "<link rel=%s href=%s type=%s%s/>" % (quoteattr(rel), quoteattr(href), quoteattr(typ), extra)


def _feed(fid, title, self_href, kind, entries, links=()):
    head = ['<?xml version="1.0" encoding="UTF-8"?>',
            '<feed xmlns="http://www.w3.org/2005/Atom" xmlns:opds="http://opds-spec.org/2010/catalog" '
            'xmlns:pse="http://vaemendis.net/opds-pse/ns">',
            "<id>urn:bagandboard:%s</id>" % escape(fid), "<title>%s</title>" % escape(title),
            "<updated>%s</updated>" % _now(), "<author><name>Bag &amp; Board</name></author>",
            _link("self", self_href, kind), _link("start", "/opds", NAV), *links]
    return ("\n".join(head + entries + ["</feed>"])).encode("utf-8")


def _nav_entry(eid, title, href, content=None, kind=NAV):
    return ("<entry><title>%s</title><id>urn:bagandboard:%s</id><updated>%s</updated>%s%s</entry>"
            % (escape(title), escape(eid), _now(), "<content type=\"text\">%s</content>" % escape(content)
               if content else "", _link("subsection", href, kind)))


def root_feed() -> bytes:
    return _feed("root", "Bag & Board", "/opds", NAV,
                 [_nav_entry(k, t, "/opds/" + k, c, ACQ if k in ("continue", "pile", "recent") else NAV) for k, t, c in ROOT],
                 [_link("search", "/opds/search.xml", SEARCH)])


def _letter(name):
    c = (name or "#").strip()[:1].upper()
    return c if c.isalpha() else "#"


def series_feed(shelf, letter) -> bytes:
    """No letter: the letters that have series. A letter: its series."""
    rows = shelf.series_with_files()
    if not letter:
        counts = {}
        for r in rows:
            counts[_letter(r["name"])] = counts.get(_letter(r["name"]), 0) + 1
        return _feed("series", "Series A–Z", "/opds/series", NAV,
                     [_nav_entry("letter:" + k, "%s (%d)" % (k, n), "/opds/series?letter=" + urllib.parse.quote(k))
                      for k, n in sorted(counts.items())])
    mine = [r for r in rows if _letter(r["name"]) == letter]
    return _feed("series:" + letter, "Series: " + letter, "/opds/series?letter=" + urllib.parse.quote(letter), NAV,
                 [_series_entry(r) for r in mine])


def unread_feed(shelf, letter) -> bytes:
    """No letter: the letters with series that have something unread. A letter: those series."""
    rows = shelf.series_unread()
    if not letter:
        counts = {}
        for r in rows:
            counts[_letter(r["name"])] = counts.get(_letter(r["name"]), 0) + 1
        return _feed("unread", "Unread", "/opds/unread", NAV,
                     [_nav_entry("unread:" + k, "%s (%d)" % (k, n), "/opds/unread?letter=" + urllib.parse.quote(k)) for k, n in sorted(counts.items())])
    return _feed("unread:" + letter, "Unread: " + letter, "/opds/unread?letter=" + urllib.parse.quote(letter), NAV,
                 [_nav_entry("unread:series:" + r["comic_id"], "%s (%s)" % (r["name"], r["year"]) if r["year"] else r["name"],
                             "/opds/unread/" + urllib.parse.quote(r["comic_id"]), "%d unread" % r["count"], ACQ) for r in rows if _letter(r["name"]) == letter])


def search_description() -> bytes:
    return ('<?xml version="1.0" encoding="UTF-8"?><OpenSearchDescription xmlns="http://a9.com/-/spec/opensearch/1.1/">'
            "<ShortName>Bag &amp; Board</ShortName><Description>A series, or a series and an issue number</Description>"
            "<InputEncoding>UTF-8</InputEncoding><OutputEncoding>UTF-8</OutputEncoding>"
            '<Url type="%s" template="/opds/search?q={searchTerms}"/></OpenSearchDescription>' % ACQ).encode("utf-8")


def search_feed(shelf, words) -> bytes:
    series, issues = shelf.search(words)
    deadline, places = time.monotonic() + COUNT_BUDGET, shelf.places()
    return _feed("search", "Search: " + words.strip(), "/opds/search?q=" + urllib.parse.quote(words), ACQ,
                 [_issue_entry(shelf, f, deadline, places) for f in issues[:PER_PAGE]] + [_series_entry(r) for r in series[:200]])


def _series_entry(r):
    title = "%s (%s)" % (r["name"], r["year"]) if r["year"] else r["name"]
    return _nav_entry("series:" + r["comic_id"], title, "/opds/series/" + urllib.parse.quote(r["comic_id"]),
                      "%d issue%s" % (r["count"], "" if r["count"] == 1 else "s"), ACQ)


def publishers_feed(shelf) -> bytes:
    counts = {}
    for r in shelf.series_with_files():
        p = r["publisher"] or "Unknown publisher"
        counts[p] = counts.get(p, 0) + 1
    return _feed("publishers", "Publishers", "/opds/publishers", NAV,
                 [_nav_entry("publisher:" + p, "%s (%d)" % (p, n), "/opds/publisher?name=" + urllib.parse.quote(p))
                  for p, n in sorted(counts.items(), key=lambda x: x[0].lower())])


def publisher_feed(shelf, name) -> bytes:
    mine = [r for r in shelf.series_with_files() if (r["publisher"] or "Unknown publisher") == name]
    return _feed("publisher:" + name, name, "/opds/publisher?name=" + urllib.parse.quote(name), NAV,
                 [_series_entry(r) for r in mine])


def franchises_feed(shelf, kind) -> bytes:
    """The folders of one kind: franchise or hero."""
    key, title = ("heroes", "Hero families") if kind == "hero" else ("franchises", "Franchises")
    mine = [f for f in shelf.franchise_folders().values() if f["kind"] == kind]
    return _feed(key, title, "/opds/" + key, NAV,
                 [_nav_entry("franchise:" + f["id"], "%s (%d)" % (f["name"], len(f["series"])),
                             "/opds/franchise?id=" + urllib.parse.quote(f["id"]))
                  for f in sorted(mine, key=lambda f: franchises.sort_name(f["name"]))])


def franchise_feed(shelf, fid):
    """One franchise's series, or None when it has none with files."""
    f = shelf.franchise_folders().get(fid)
    return f and _feed("franchise:" + fid, f["name"], "/opds/franchise?id=" + urllib.parse.quote(fid), NAV,
                       [_series_entry(r) for r in f["series"]])


def lists_feed(lists) -> bytes:
    return _feed("lists", "Reading lists", "/opds/lists", NAV,
                 [_nav_entry("list:%d" % l["list_id"], l["name"], "/opds/list/%d" % l["list_id"],
                             "%d in the library" % l["have"], ACQ) for l in (lists.lists() if lists else [])])


def issues_feed(shelf, title, href, items, page=1) -> bytes:
    """An acquisition feed of issues (best copies), 50 to a page."""
    pages = max(1, (len(items) + PER_PAGE - 1) // PER_PAGE)
    page = min(max(1, page), pages)
    sep = "&" if "?" in href else "?"
    links = []
    if page < pages:
        links.append(_link("next", "%s%spage=%d" % (href, sep, page + 1), ACQ))
    if page > 1:
        links.append(_link("previous", "%s%spage=%d" % (href, sep, page - 1), ACQ))
    deadline = time.monotonic() + COUNT_BUDGET
    places = shelf.places()
    entries = [_issue_entry(shelf, f, deadline, places) for f in items[(page - 1) * PER_PAGE:page * PER_PAGE]]
    return _feed("feed:" + href, title, href if page == 1 else "%s%spage=%d" % (href, sep, page), ACQ, entries, links)


def _place(at) -> str:
    """Where the web reader left off, for the apps that open there: pages count from 1."""
    return "" if not at else ' pse:lastRead="%d" pse:lastReadDate="%s"' % (
        at[0] + 1, datetime.datetime.fromtimestamp(at[1], datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))


def _issue_entry(shelf, f, deadline, places):
    key = urllib.parse.quote(f["key"], safe="")
    ext = f["path"].rpartition(".")[2].lower()
    updated = datetime.datetime.fromtimestamp(f["mtime"] or 0, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    # short, and ending in what they are: OpenComic names the files it saves after the whole address, so the comic's path
    # in it made names too long for Windows, and covers that ended in .cbr and were taken for comics
    at = "%s/%s%s" % (urllib.parse.quote(f["comic_id"], safe=""), urllib.parse.quote(f["issue_id"], safe=""),
                      "a" if f["annual"] else "")
    links = [_link("http://opds-spec.org/acquisition", "/opds/file/%s.%s" % (at, ext), TYPES.get(ext, "application/octet-stream")),
             _link("http://opds-spec.org/image", "/opds/cover/%s.jpg" % at, "image/jpeg"),
             _link("http://opds-spec.org/image/thumbnail", "/opds/thumb/%s.jpg" % at, "image/jpeg")]
    count = shelf.page_count(f, count=time.monotonic() < deadline)  # past the budget: only counts already kept
    if count:
        links.append(_link("http://vaemendis.net/opds-pse/stream", "/opds/page?key=%s&n={pageNumber}" % key,
                           "image/jpeg", ' pse:count="%d"%s' % (count, _place(places.get((f["comic_id"], f["issue_id"], f["annual"]))))))
    return ("<entry><title>%s</title><id>urn:bagandboard:file:%s</id><updated>%s</updated>%s</entry>"
            % (escape(f["label"]), escape(f["key"]), updated, "".join(links)))

