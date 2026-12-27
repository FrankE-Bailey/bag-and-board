"""Connecting covers: variant covers that join edge to edge into one picture.

This side reads the clues in their names and groups the covers worth comparing, across series. The page joins them
(static/js/connecting.js): the browser can read any cover, so the app needs no image package for it."""
import re
from collections import Counter

import matcher
import variants

WORDS = re.compile(r"\b(?:inter)?connect(?:ing|ed)\b|\binterlocking\b|\bpuzzle\s+(?:piece|variant)\b|\btriptych\b", re.I)
_JOINED = re.compile(r"\bjoin(?:ed)?\b|\bposter\b|\bconnecting\s+complete\b|\bvariants?\s+connected\b", re.I)
_STYLES = (("virgin", re.compile(r"\bvirgin\b", re.I)), ("sketch", re.compile(r"\bsketch\b", re.I)),
           ("b&w", re.compile(r"\bb\s*&\s*w\b|\bblack\s*(?:&|and)\s*white\b", re.I)), ("foil", re.compile(r"\bfoil\b", re.I)))
_PARTS = re.compile(r"\b(\d{1,2})[\s-]*(?:part|piece)s?\b", re.I)
_PLACE = re.compile(r"\bpart\s+([a-z]|\d{1,2})\b|\b(left|middle|right)\b", re.I)
_COVER_LETTER = re.compile(r"\b(?:variant|cover)s?\s+[a-z]\b", re.I)  # "Cover B" is which cover of the issue it is
_NOISE = re.compile(r"\b1-in-\d+\b|\bvariants?\b|\bcovers?\b|\bonly\b|\bpuzzle\b|\bpiece\b|\bart\b|\bwraparound\b|"
                    r"\b\d+(?:st|nd|rd|th)\s+print(?:ing)?\b", re.I)
# words after an artist's name that aren't it: "Jason Howard EU Anniversary", "Clayton Crain ComicXposure"
_NOT_NAMES = {"unknown", "elite", "comics", "comix", "exclusive", "online", "anniversary", "webstore", "store", "eu", "nycc", "sdcc", "jr", "legacy",
              "comicxposure", "x-men", "avengers", "movie", "battle", "special", "party", "color", "retailer"}
YEARS = 2  # an artist's covers further apart than this are another picture


def clues(label):
    """What a variant's label says about its place in a picture, or None when it isn't a connecting cover."""
    text = label or ""
    if not WORDS.search(text):
        return None
    joined = bool(_JOINED.search(text))
    parts, place = _PARTS.search(text), _PLACE.search(text)
    style = " ".join(n for n, rx in _STYLES if rx.search(text)) or "regular"
    rest = text
    for rx in [_JOINED, _PARTS, _PLACE, _COVER_LETTER, WORDS, _NOISE] + [rx for _, rx in _STYLES]:
        rest = rx.sub(" ", rest)
    artist = [w for w in (w.strip("'\".,-’").lower() for w in re.split(r"[\s,]+|&", rest)) if len(re.findall(r"[^\W\d_]", w)) > 1]
    return {"artist": [w for w in artist if w != "and"], "style": style, "joined": joined,
            "parts": int(parts.group(1)) if parts else 3 if re.search(r"\btriptych\b", text, re.I) else None,
            "place": (place.group(1) or place.group(2)).lower() if place else None}


def wording(row) -> str:
    """The words that make a file a connecting cover, from its name where it has them: "(Ross Connecting) (cover only)",
    "013 Arthur Adams B&W Connecting Variant (2017)". The app's own label can be just "cover only", or cut short at an "&"."""
    stem = re.split(r"[\\/]", row.get("path") or "")[-1].rpartition(".")[0]
    for g in re.findall(r"\(([^()]*)\)", stem):
        if WORDS.search(g):
            return g.strip()
    m = re.match(r"[^()]*?\s#?\d{1,4}\s+([^()]*)", stem)
    return m.group(1).strip() if m and WORDS.search(m.group(1)) else row.get("label") or ""


def _surnames(words) -> set:
    """The likely surname: the last word that isn't a shop or an event."""
    names = [w for w in words if w not in _NOT_NAMES]
    return {names[-1]} if names else set()


def _from_corner(pieces) -> list:
    """The pieces moved so the picture starts at column 0 and row 0, in reading order."""
    left, top = min(p["col"] for p in pieces), min(p["row"] for p in pieces)
    return sorted((dict(p, col=p["col"] - left, row=p["row"] - top) for p in pieces), key=lambda p: (p["row"], p["col"]))


def _related(a, b) -> bool:
    if a["style"] != b["style"]:
        return False
    if not a["artist"] or not b["artist"]:
        return not a["artist"] and not b["artist"] and a["row"]["comic_id"] == b["row"]["comic_id"]
    return bool(_surnames(a["artist"]) & set(b["artist"]) or _surnames(b["artist"]) & set(a["artist"]))


def _by_years(group) -> list:
    """A group cut where more than YEARS go by between one cover and the next; undated ones stay with the first."""
    dated = sorted((c for c in group if c["row"].get("year")), key=lambda c: c["row"]["year"])
    out = [[c for c in group if not c["row"].get("year")]]
    for c in dated:
        if out[-1] and out[-1][-1]["row"].get("year") and c["row"]["year"] - out[-1][-1]["row"]["year"] > YEARS:
            out.append([])
        out[-1].append(c)
    return [g for g in out if g]


def _number(n):
    try:
        return 0, float(n), ""
    except (TypeError, ValueError):
        return 1, 0.0, str(n or "")


def ident(row) -> tuple:
    """A cover by its issue and label: the same after its file is renamed or moved."""
    return str(row["comic_id"]), str(row["issue_id"]), 1 if row.get("annual") else 0, wording(row).lower()


def sets(rows, alone=False) -> list:
    """The connecting covers among the library's variants, in sets worth comparing. A cover by itself is left out,
    unless somebody already joined it; with alone, it is listed too, after the others."""
    best = {}
    for r in rows:
        c = clues(wording(r))
        if c and (ident(r) not in best or (r.get("size") or 0) > (best[ident(r)]["row"].get("size") or 0)):
            best[ident(r)] = dict(c, row=r)
    groups = [[c] for c in best.values() if c["joined"]]
    loose = [c for c in best.values() if not c["joined"]]
    while loose:
        group, todo = [], [loose.pop()]
        while todo:
            c = todo.pop()
            group.append(c)
            near = [o for o in loose if _related(c, o)]
            loose = [o for o in loose if not any(o is n for n in near)]
            todo += near
        groups += [g for g in _by_years(group) if len(g) > 1 or alone]
    out = []
    for g in groups:
        g.sort(key=lambda c: ((c["row"].get("series") or "").lower(), c["row"].get("year") or 0, _number(c["row"].get("number")), ident(c["row"])))
        named = min((c["artist"] for c in g if c["artist"]), key=len, default=[])
        out.append({"key": ":".join(map(str, ident(g[0]["row"]))), "artist": " ".join(w.title() for w in named),
                    "parts": max((c["parts"] for c in g if c["parts"]), default=None),
                    "covers": [dict(c["row"], label=wording(c["row"]), place=c["place"], joined=c["joined"]) for c in g]})
    return sorted(out, key=lambda s: (len(s["covers"]) == 1 and not s["covers"][0]["joined"], s["artist"].lower(), (s["covers"][0].get("series") or "").lower(), s["key"]))


_KIND = re.compile(r"connect|interlock|puzzle|triptych", re.I)
_SAID = {"connect": "connecting", "interlock": "interlocking"}


def patterns(covers) -> list:
    """What to search for to find a set's other covers, wherever they are: the artist's surname and the word their
    names use, the commonest first. With no artist named, the series and the word."""
    told = [clues(wording(c)) for c in covers]
    names = Counter(n for t in told if t for n in _surnames(t["artist"]))
    who = min(names, key=lambda n: (-names[n], n)) if names else matcher.query_name(covers[0].get("series") or "")
    words = Counter(_KIND.search(WORDS.search(wording(c)).group(0)).group(0).lower() for c in covers)
    return ["%s %s" % (who, _SAID.get(w, w)) for w, _ in words.most_common(3)]


def _letter(label):
    m = _COVER_LETTER.search(label or "")
    return m.group(0)[-1].lower() if m else None


def _is_held(label, told, key, held) -> bool:
    """Whether one of the held covers is this piece: same issue, artist and style, and nothing in the names saying they
    are two different covers of that issue (Cover B and Cover C, Left and Right)."""
    for h in held:
        if ident(h)[:3] != key:
            continue
        words = wording(h)
        t = clues(words)
        if words.lower() == label.lower():
            return True
        if t and _related(dict(t, row=h), dict(told, row=h)) and t["place"] == told["place"] \
                and (_letter(words) == _letter(label) or not _letter(words) or not _letter(label)):
            return True
    return False


def place(pairs, covers, held, info, is_trade):
    """Search results sorted out: ([(issue, source, hit)], others). The first are pieces of this set the library lacks,
    each with the issue it belongs to; others are pieces of issues that aren't in the library. covers: the set's;
    held: every variant in the library; info: Catalogue.issue_info(); is_trade(comic_id): a collected series."""
    by_name = {}
    for (cid, iid, annual), i in info.items():
        by_name.setdefault((matcher.normalise_series(i["series"] or ""), matcher.normalise_issue(str(i["number"]))), []).append(
            dict(issue_id=iid, comic_id=cid, annual=bool(annual), series=i["series"], number=str(i["number"]), year=i["year"],
                 status=i.get("status") or "", format="issues"))
    ours = [dict(clues(wording(c)), row=c) for c in covers]
    years = [c["year"] for c in covers if c.get("year")]
    found, others = [], {}
    for src, h in pairs:
        name = matcher.as_comic(h.name)
        if getattr(h, "pack", None) or not variants.is_variant(name, h.size) or matcher.foreign_edition(name):
            continue
        label = wording({"path": name, "label": variants.label(name)})
        told, p = clues(label), matcher.parse_filename(name)
        if not told or told["joined"] or p is None or p.issue is None:
            continue
        if p.year and years and not min(years) - YEARS <= p.year <= max(years) + YEARS:
            continue
        near = [i for i in by_name.get((matcher.normalise_series(p.series), p.issue), [])
                if p.year is None or i["year"] is None or abs(p.year - i["year"]) <= 1]
        if len(near) > 1:
            near = [i for i in near if not is_trade(i["comic_id"])]
        issue = near[0] if len(near) == 1 else None
        row = {"comic_id": issue["comic_id"] if issue else None}
        if not any(_related(o, dict(told, row=row)) for o in ours):
            continue
        if issue is None:
            others.setdefault((matcher.normalise_series(p.series), p.issue), dict(name=h.name, series=p.series, number=p.issue, year=p.year))
        elif not _is_held(label, told, (issue["comic_id"], issue["issue_id"], int(issue["annual"])), held):
            found.append((dict(issue, piece=label.lower()), src, h))
    return found, sorted(others.values(), key=lambda o: (o["series"].lower(), _number(o["number"])))


class Connecting:
    """The Connecting covers page: the sets in the library, and the pictures put together by hand."""
    MAX_SIDE = 100

    def __init__(self, cat, lib, runner=None):
        self.cat, self.lib, self.runner = cat, lib, runner

    def _info(self) -> dict:
        return {k: i for k, i in self.cat.issue_info().items() if not i.get("deleted")}

    def _is_trade(self, comic_id) -> bool:
        return ((self.cat.series_shape(comic_id) or {}).get("format") or "issues") != "issues"

    def find(self, key) -> str:
        """Search for the pieces a set lacks: the id of a search job, whose results are downloaded as any other's.
        KeyError when there's no such set."""
        s = next((s for s in sets(self._rows(), alone=True) if s["key"] == key), None)
        if s is None or self.runner is None:
            raise KeyError(key)
        # what the library holds is read when the results are in: something may have been filed meanwhile
        sort = lambda pairs: place(pairs, s["covers"], self._rows(), self._info(), self._is_trade)  # noqa: E731
        title = "%s connecting covers" % (s["artist"] or s["covers"][0].get("series") or "")
        return self.runner.submit("connecting:" + key, title.strip(), [], variants=True, pieces=(patterns(s["covers"]), sort))

    def _rows(self) -> list:
        info, series = self.cat.issue_info(), self.cat.comics_info()
        out = []
        for r in self.lib.variants():
            i = info.get((r["comic_id"], r["issue_id"], r["annual"])) or {}
            told = re.search(r"\((\d{4})\)", re.split(r"[\\/]", r["path"])[-1])
            out.append(dict(r, series=(series.get(r["comic_id"]) or {}).get("name") or "",
                            year=i.get("year") or (int(told.group(1)) if told else None)))
        return out

    def page(self) -> dict:
        rows = self._rows()
        here = {}
        for r in sorted(rows, key=lambda r: r.get("size") or 0):  # two files of one cover: the larger
            here[ident(r)] = r
        pictures = []
        for p in self.cat.connecting_list():
            pieces = []
            for x in p["pieces"]:
                r = here.get(ident(x)) or {}
                pieces.append(dict(x, key=r.get("key"), number=r.get("number"), series=r.get("series")))
            pictures.append({"id": p["id"], "pieces": pieces})
        found = sets(rows, alone=True)
        for s in found:
            s["covers"] = [{k: v for k, v in c.items() if k not in ("path", "size")} for c in s["covers"]]
        return {"sets": found, "pictures": pictures}

    def save(self, pieces, replaces=()) -> dict:
        """Keep a picture put together by hand, in place of the ones it replaces. One cover by itself is kept apart: the
        app won't join it to another. ValueError says what's wrong."""
        if not isinstance(pieces, list) or not pieces:
            raise ValueError("A picture needs a cover")
        if not isinstance(replaces, (list, tuple)) or any(type(i) is not int for i in replaces):
            raise ValueError("replaces must be a list of picture ids")
        known = {ident(r) for r in self.lib.variants()}
        old = {p["id"]: p["pieces"] for p in self.cat.connecting_list()}
        known |= {ident(x) for i in replaces for x in old.get(i, [])}  # a gap in the picture being changed can stay
        out, places, seen = [], set(), set()
        for p in pieces:
            if not isinstance(p, dict) or any(not isinstance(p.get(k), str) for k in ("comic_id", "issue_id", "label")):
                raise ValueError("Each piece needs its series, issue and label")
            at = p.get("col"), p.get("row")
            if any(type(v) is not int or not 0 <= v < self.MAX_SIDE for v in at):
                raise ValueError("Each piece needs a place, from 0 to %d" % (self.MAX_SIDE - 1))
            who = ident(p)
            if who not in known:
                raise ValueError("%s isn't in the library" % p["label"])
            if at in places or who in seen:
                raise ValueError("Two pieces are in the same place" if at in places else "A cover is in the picture twice")
            places.add(at)
            seen.add(who)
            out.append(dict(comic_id=who[0], issue_id=who[1], annual=who[2], label=p["label"], col=at[0], row=at[1]))
        out = _from_corner(out)
        drop, change = [i for i in replaces if i in old], {}
        for i, was in old.items():  # a cover is in one saved picture only
            if i not in drop and any(ident(x) in seen for x in was):
                rest = [x for x in was if ident(x) not in seen]
                if len(rest) > 1:
                    change[i] = _from_corner(rest)
                else:
                    drop.append(i)
        return {"id": self.cat.connecting_write(out, drop, change)}

    def forget(self, pid) -> None:
        if type(pid) is not int or not 0 < pid < 1 << 63 or not self.cat.connecting_forget(pid):
            raise KeyError(pid)
