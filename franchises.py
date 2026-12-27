"""Franchises (Star Trek, Star Wars) and hero families (Batman, X-Men): which series belong to which.

The shipped list, franchises.json, says how each is recognised from a series' title, publisher and start year. The
functions that take a connection work inside the caller's transaction, as the catalogue's own do."""
import json
import os
import re
import unicodedata
import uuid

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


def sort_name(name: str) -> str:
    """Where a franchise goes in a list by name: The Flash under F."""
    return _the(norm(name))


def same_name(name: str) -> str:
    """What two spellings of one franchise's name share: Spiderman and Spider-Man, Flash and The Flash. A name with
    letters norm would drop (another script) is compared as it is."""
    plain = unicodedata.normalize("NFKD", name)
    if any(ch.isalpha() and not ch.isascii() for ch in plain):
        return name.casefold()
    return _the(norm(name)).replace(" ", "") or name.casefold()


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

    def with_choices(self, switched: dict, own: list) -> "Rules":
        """These rules with entries switched on or off by hand (id to bool), and entries made by hand beside them."""
        out = Rules(own)
        out.entries = [dict(e, on=switched.get(e["id"], e["on"])) for e in self.entries] + out.entries
        return out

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
            rules = Rules(json.load(f)["franchises"])
        if not rules.entries:
            raise ValueError("the list is empty")
        return rules
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
        raise FranchiseError("%s: %s" % (os.path.basename(path), e)) from e


# ---------- the tables ----------

def sync(c, rules: Rules) -> None:
    """Bring the franchises in line with the list, then sort every series. One the list no longer has goes, unless
    it has corrections made by hand or was itself edited; franchises made by hand are never touched. Only differences
    are written."""
    listed = {e["id"]: (e["name"], e["kind"], int(e["on"])) for e in rules.entries}
    here = {r[0]: r[1:] for r in c.execute("select id, name, kind, enabled from franchises where source = 'starter'")}
    c.executemany("insert into franchises (id, name, kind, enabled, source) values (?, ?, ?, ?, 'starter') "
                  "on conflict(id) do update set name = excluded.name, kind = excluded.kind, enabled = excluded.enabled",
                  [(i,) + v for i, v in listed.items() if here.get(i) != v])
    for i in here.keys() - listed.keys():
        c.execute("delete from franchise_series where franchise_id = ? and how = 'auto'", (i,))
        c.execute("delete from franchises where id = ? and edits = '{}' and not exists "
                  "(select 1 from franchise_series where franchise_id = franchises.id)", (i,))
    sort_series(c, rules, [r[0] for r in c.execute("select comic_id from series")])


def _with_hand(c, rules: Rules) -> Rules:
    """The shipped rules with what was set by hand: franchises switched on or off, and the title words of own ones."""
    switched, own = {}, []
    for i, name, kind, source, sw, words in c.execute("select id, name, kind, source, switched, words from franchises "
                                                      "where switched is not null or source = 'own'"):
        if source == "own":
            own.append(dict(id=i, name=name, kind=kind, on=sw != 0, words=json.loads(words)))
        else:
            switched[i] = bool(sw)
    return rules.with_choices(switched, own)


def sort_series(c, rules, comic_ids) -> None:
    """Rewrite these series' automatic rows. Hand rows are left alone, and stop an automatic one for the same pair.
    Without rules (the shipped list couldn't be read) only franchises made by hand are sorted."""
    sorts = None if rules else {r[0] for r in c.execute("select id from franchises where source = 'own'")}
    rules = _with_hand(c, rules or Rules([]))
    wanted_ids = set(comic_ids)
    series = [r for r in c.execute("select comic_id, name, publisher, year from series") if r[0] in wanted_ids]
    rows = {}
    for cid, fid, how in c.execute("select comic_id, franchise_id, how from franchise_series"):
        rows.setdefault(cid, {})[fid] = how
    add, drop = [], []
    for cid, name, publisher, year in series:
        have, want = rows.get(cid, {}), rules.match(name, publisher, year)
        add += [(fid, cid) for fid in want if fid not in have]
        drop += [(fid, cid) for fid, how in have.items() if how == "auto" and fid not in want
                 and (sorts is None or fid in sorts)]
    c.executemany("insert into franchise_series (franchise_id, comic_id, how) values (?, ?, 'auto')", add)
    c.executemany("delete from franchise_series where franchise_id = ? and comic_id = ?", drop)


def forget_series(c, comic_ids) -> None:
    """Series taken out of the catalogue: their automatic rows go, and what was set by hand waits for their return."""
    c.executemany("delete from franchise_series where comic_id = ? and how = 'auto'", [(i,) for i in comic_ids])


def by_series(c) -> dict:
    """comic_id -> the franchises it is in, each {id, name, kind}, by name, without those switched off by hand."""
    out = {}
    for cid, i, name, kind in c.execute("select s.comic_id, f.id, coalesce(f.given_name, f.name), f.kind "
                                        "from franchise_series s join franchises f on f.id = s.franchise_id "
                                        "where s.how <> 'removed' and f.switched is not 0"):
        out.setdefault(cid, []).append(dict(id=i, name=name, kind=kind))
    for fs in out.values():
        fs.sort(key=lambda f: sort_name(f["name"]))
    return out


def listing(c) -> list:
    """Every franchise, by name. count: how many series in the catalogue are in it; on: series join it by themselves;
    hidden: switched off by hand, so it shows only in its own list; own: made by hand, so it can have title words."""
    out = [dict(id=i, name=given or name, kind=kind, count=n, on=bool(enabled if sw is None else sw), hidden=sw == 0,
                own=source == "own", words=json.loads(words), shipped_name=name)
           for i, name, given, kind, source, enabled, sw, words, n in c.execute(
        "select f.id, f.name, f.given_name, f.kind, f.source, f.enabled, f.switched, f.words, count(s.comic_id) "
        "from franchises f left join franchise_series fs on fs.franchise_id = f.id and fs.how <> 'removed' "
        "left join series s on s.comic_id = fs.comic_id group by f.id")]
    return sorted(out, key=lambda f: sort_name(f["name"]))


# ---------- corrections by hand ----------

def _row(c, franchise_id, comic_id) -> tuple:
    """(how, edit) as stored, (None, None) without a row."""
    return c.execute("select how, edit from franchise_series where franchise_id = ? and comic_id = ?",
                     (franchise_id, comic_id)).fetchone() or (None, None)


def _set_row(c, franchise_id, comic_id, how, edit) -> None:
    if how is None:
        c.execute("delete from franchise_series where franchise_id = ? and comic_id = ?", (franchise_id, comic_id))
    else:
        c.execute("insert into franchise_series (franchise_id, comic_id, how, edit) values (?, ?, ?, ?) "
                  "on conflict(franchise_id, comic_id) do update set how = excluded.how, edit = excluded.edit",
                  (franchise_id, comic_id, how, edit))


def correct(c, comic_id: str, label: str, add: list, remove: list, create) -> list:
    """Put a series in franchises (by id, or a new one: create is {name, kind}) and take it out of others. A new name
    that exists already means that one. Returns the changes, as the journal keeps them; a new franchise comes first,
    since undo runs newest first."""
    names, hidden = {}, set()
    for i, name, sw in c.execute("select id, coalesce(given_name, name), switched from franchises"):
        names[i] = name
        if sw == 0:
            hidden.add(i)
    for i in add + remove:
        if i not in names:
            raise FranchiseError("There's no franchise %s" % i)
    changes, add = [], list(add)
    if create:
        found = _named(c, create["name"])
        if found is None:
            found = "own-" + uuid.uuid4().hex[:12]
            names[found] = create["name"]
            c.execute("insert into franchises (id, name, kind, source) values (?, ?, ?, 'own')",
                      (found, create["name"], create["kind"]))
            changes.append(dict(kind="franchise_new", franchise_id=found, name=create["name"], label=label))
        add.append(found)
    for i in add:
        if i in hidden:
            raise FranchiseError("%s is switched off. Switch it on from its page in Explore first" % names[i])
    if set(add) & set(remove):
        raise FranchiseError("A franchise can't be both added and removed")
    for how, ids in (("added", add), ("removed", remove)):
        for i in dict.fromkeys(ids):
            old, old_edit = _row(c, i, comic_id)
            if (old in ("auto", "added")) == (how == "added"):  # in it already, or not in it anyway
                continue
            edit = uuid.uuid4().hex[:12]
            _set_row(c, i, comic_id, how, edit)
            changes.append(dict(kind="franchise", comic_id=comic_id, franchise_id=i, name=names[i], label=label,
                                old=old, new=how, old_edit=old_edit, edit=edit))
    return changes


def _named(c, name: str, but=None):
    """The id of the franchise (other than but) that goes by this name, its own or the shipped one, or None."""
    want = same_name(name)
    return next((r[0] for r in c.execute("select id, name, given_name from franchises") if r[0] != but
                 and want in (same_name(r[1]), same_name(r[2] or r[1]))), None)


def _settings(c, franchise_id) -> dict:
    """What is set by hand on a franchise, as stored, with its shipped columns; None when there's no such one."""
    r = c.execute("select name, given_name, switched, words, edits, source, enabled from franchises where id = ?",
                  (franchise_id,)).fetchone()
    return r and dict(zip(("name", "given_name", "switched", "words", "edits", "source", "enabled"),
                          r[:4] + (json.loads(r[4]),) + r[5:]))


def _set_field(c, franchise_id, row, field, value, edit) -> None:
    row["edits"] = {k: v for k, v in dict(row["edits"], **{field: edit}).items() if v}
    c.execute("update franchises set %s = ?, edits = ? where id = ?" % field,
              (value, json.dumps(row["edits"]), franchise_id))


def change(c, franchise_id: str, fields: dict) -> list:
    """Set a franchise's name, on (true or false) or words (title words, for one made by hand). Returns the changes as
    the journal keeps them; the caller sorts every series again."""
    row = _settings(c, franchise_id)
    if row is None:
        raise FranchiseError("There's no franchise %s" % franchise_id)
    shown, new = row["given_name"] or row["name"], {}
    if "name" in fields and fields["name"] != shown:
        if _named(c, fields["name"], but=franchise_id):
            raise FranchiseError("There's already a franchise called %s" % fields["name"])
        new["given_name"] = None if fields["name"] == row["name"] else fields["name"]
    on = bool(row["enabled"] if row["switched"] is None else row["switched"])
    if "on" in fields and (not on if fields["on"] else row["switched"] != 0):  # one shipped off can be hidden as well
        new["switched"] = int(fields["on"])
    if "words" in fields:
        if row["source"] != "own":
            raise FranchiseError("Only a franchise you made yourself can have title words")
        for w in fields["words"]:
            plain = unicodedata.normalize("NFKD", w.replace("Æ", "Ae"))
            if not norm(w) or any(ch.isalpha() and not ch.isascii() for ch in plain):  # norm would drop those
                raise FranchiseError("Title words can only use plain letters or numbers: %s" % w)
        if (words := json.dumps(fields["words"])) != row["words"]:
            new["words"] = words
    changes = []
    for field, value in new.items():
        edit = uuid.uuid4().hex[:12]
        changes.append(dict(kind="franchise_edit", franchise_id=franchise_id, name=shown, field=field, old=row[field],
                            new=value, old_edit=row["edits"].get(field), edit=edit))
        if field == "given_name":
            changes[-1]["new_name"] = fields["name"]  # for the journal's title: new is empty for the shipped name
        _set_field(c, franchise_id, row, field, value, edit)
    return changes


def _revert_change(c, change: dict):
    fid, field, name = change["franchise_id"], change["field"], change["name"]
    row = _settings(c, fid)
    if row is None:
        return "%s is gone" % name
    if row[field] != change["new"] or row["edits"].get(field) != change["edit"]:
        return "%s has changed since; left as it is" % name
    if field == "given_name" and _named(c, change["old"] or row["name"], but=fid):
        return "There's another franchise called %s now; the name is left as it is" % (change["old"] or row["name"])
    _set_field(c, fid, row, field, change["old"], change["old_edit"])
    return None


def revert(c, change: dict):
    """Undo one change that correct or change made; None, or why it was left as it is."""
    if change["kind"] == "franchise_edit":
        return _revert_change(c, change)
    fid = change["franchise_id"]
    if change["kind"] == "franchise_new":
        if c.execute("select 1 from franchise_series where franchise_id = ? and how <> 'removed'", (fid,)).fetchone():
            return "%s is used by another series now; kept" % change["name"]
        if c.execute("select 1 from franchises where id = ? and edits <> '{}'", (fid,)).fetchone():
            return "%s has been edited since; kept" % change["name"]
        c.execute("delete from franchises where id = ?", (fid,))
        return None
    if _row(c, fid, change["comic_id"]) != (change["new"], change["edit"]):  # the same choice made again is a later one
        return "%s on %s has changed since; left as it is" % (change["name"], change["label"])
    _set_row(c, fid, change["comic_id"], change["old"], change["old_edit"])
    return None
