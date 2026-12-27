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
