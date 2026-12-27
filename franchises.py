"""Franchises (Star Trek, Star Wars) and hero families (Batman, X-Men): which series belong to which.

The shipped list, franchises.json, says how each is recognised from a series' title, publisher and start year. The
functions that take a connection work inside the caller's transaction, as the catalogue's own do."""
import json
import os
import re
import unicodedata

PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "franchises.json")
KINDS = ("franchise", "hero")


class FranchiseError(Exception):
    pass


def norm(s) -> str:
    """A title as the rules compare it: lower case, no accents, & as "and", no apostrophes or dots, single spaces."""
    s = unicodedata.normalize("NFKD", (s or "").replace("Æ", "Ae").replace("³", " 3"))
    s = "".join(ch for ch in s if not unicodedata.combining(ch)).lower().replace("&", " and ")
    return re.sub(r"[^a-z0-9]+", " ", re.sub(r"['’`´.]", "", s)).strip()


def _the(s: str) -> str:
    return s[4:] if s.startswith("the ") else s


def _publisher_fits(publisher: str, wanted: list) -> bool:
    return not wanted or any(w in publisher for w in wanted)


class Rules:
    """The list's entries, ready to match: phrases are normalised, and titles in starts and exact lose a leading The."""

    def __init__(self, entries: list):
        self.entries = [self._entry(e) for e in entries]
        if len({e["id"] for e in self.entries}) != len(self.entries):
            raise ValueError("two entries have the same id")

    @staticmethod
    def _entry(e: dict) -> dict:
        if not all(isinstance(e[k], str) and e[k].strip() for k in ("id", "name")) or e["kind"] not in KINDS:
            raise ValueError("an entry needs an id, a name and a kind")
        titled = lambda key: [(_the(norm(t["title"])), [p.lower() for p in t.get("publishers", [])])
                              for t in e.get(key, [])]
        return dict(id=e["id"], name=e["name"], kind=e["kind"], on=e.get("on", True) is True,
                    words=[norm(w) for w in e.get("words", [])], starts=titled("starts"), exact=titled("exact"),
                    never=[norm(w) for w in e.get("never", [])], from_year=int(e.get("from_year", 0)))

    def match(self, title, publisher, year) -> list:
        """The ids of the franchises a series belongs to, by its title alone where that is all there is."""
        name = norm(title)
        if not name:
            return []
        padded, bare = " %s " % name, _the(name)
        pub = (publisher or "").lower().replace(" / ", "/")
        year = int(year) if re.fullmatch(r"[0-9]{1,4}", str(year or "")) else 0
        out = []
        for e in self.entries:
            if not e["on"] or (year and year < e["from_year"]) or any(" %s " % n in padded for n in e["never"]):
                continue
            if (any(" %s " % w in padded for w in e["words"])
                    or any((bare + " ").startswith(t + " ") and _publisher_fits(pub, ps) for t, ps in e["starts"])
                    or any(bare == t and _publisher_fits(pub, ps) for t, ps in e["exact"])):
                out.append(e["id"])
        return out


def load(path: str = PATH) -> Rules:
    try:
        with open(path, encoding="utf-8") as f:
            return Rules(json.load(f)["franchises"])
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
        raise FranchiseError("%s: %s" % (os.path.basename(path), e)) from e


# ---------- the tables ----------

def sync(c, rules: Rules) -> None:
    """Bring the franchises in line with the list, then sort every series. One the list no longer has goes, unless a
    series was added to it by hand; those made by hand are never touched. Only differences are written."""
    listed = {e["id"]: (e["name"], e["kind"], int(e["on"])) for e in rules.entries}
    here = {r[0]: r[1:] for r in c.execute("select id, name, kind, enabled from franchises where source = 'starter'")}
    c.executemany("insert into franchises (id, name, kind, enabled, source) values (?, ?, ?, ?, 'starter') "
                  "on conflict(id) do update set name = excluded.name, kind = excluded.kind, enabled = excluded.enabled",
                  [(i,) + v for i, v in listed.items() if here.get(i) != v])
    for i in here.keys() - listed.keys():
        c.execute("delete from franchise_series where franchise_id = ? and how <> 'added'", (i,))
        c.execute("delete from franchises where id = ? and not exists "
                  "(select 1 from franchise_series where franchise_id = franchises.id)", (i,))
    sort_series(c, rules, [r[0] for r in c.execute("select comic_id from series")])


def sort_series(c, rules, comic_ids) -> None:
    """Rewrite these series' automatic rows. Hand rows are left alone, and stop an automatic one for the same pair."""
    if rules is None:
        return
    wanted_ids = set(comic_ids)
    series = [r for r in c.execute("select comic_id, name, publisher, year from series") if r[0] in wanted_ids]
    rows = {}
    for cid, fid, how in c.execute("select comic_id, franchise_id, how from franchise_series"):
        rows.setdefault(cid, {})[fid] = how
    add, drop = [], []
    for cid, name, publisher, year in series:
        have, want = rows.get(cid, {}), rules.match(name, publisher, year)
        add += [(fid, cid) for fid in want if fid not in have]
        drop += [(fid, cid) for fid, how in have.items() if how == "auto" and fid not in want]
    c.executemany("insert into franchise_series (franchise_id, comic_id, how) values (?, ?, 'auto')", add)
    c.executemany("delete from franchise_series where franchise_id = ? and comic_id = ?", drop)


def forget_series(c, comic_ids) -> None:
    """Series taken out of the catalogue: their automatic rows go, and what was set by hand waits for their return."""
    c.executemany("delete from franchise_series where comic_id = ? and how = 'auto'", [(i,) for i in comic_ids])


def by_series(c) -> dict:
    """comic_id -> the franchises it is in, each {id, name, kind}, by name."""
    out = {}
    for cid, i, name, kind in c.execute("select s.comic_id, f.id, f.name, f.kind from franchise_series s "
                                        "join franchises f on f.id = s.franchise_id where s.how <> 'removed'"):
        out.setdefault(cid, []).append(dict(id=i, name=name, kind=kind))
    for fs in out.values():
        fs.sort(key=lambda f: _the(norm(f["name"])))
    return out
