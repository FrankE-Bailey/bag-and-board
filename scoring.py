"""Point rules: how the best of the matching results is picked.

The matcher's hard rules decide which results are the wanted issue at all; these only rank the ones that are.
A rule is {label, type, value, score}. The pick is the result with the highest total, ties going to the larger
file and then to the match score. A rule whose score is "exclude" gives no points: a result it meets is never the pick,
though a person can still download it."""
import re

TYPES = ("contains", "words", "regex", "size", "outside", "source")
EXCLUDE = "exclude"
SOURCES = {"dc": "DC", "easynews": "Easynews", "usenet": "Usenet", "getcomics": "GetComics", "torrents": "Torrents",
           "soulseek": "Soulseek"}
MAX_RULES = 50
MAX_SCORE = 100
_MB = 1 << 20
_RANGE = re.compile(r"^\s*(\d+(?:\.\d+)?)?\s*-\s*(\d+(?:\.\d+)?)?\s*$")

DEFAULT_RULES = [
    {"label": "digital", "type": "contains", "value": "digital", "score": 10},
    {"label": "Empire", "type": "regex", "value": r"\bempire\b", "score": 5},
    {"label": "hybrid", "type": "contains", "value": "hybrid", "score": -10},
    {"label": "DC", "type": "source", "value": "dc", "score": 2},
]


def _range(value):
    """(low, high) in bytes from "min-max" MB, either end blank; None if it isn't one."""
    m = _RANGE.match(value)
    if not m or (m.group(1) is None and m.group(2) is None):
        return None
    lo = float(m.group(1)) * _MB if m.group(1) else None
    hi = float(m.group(2)) * _MB if m.group(2) else None
    if lo is not None and hi is not None and lo > hi:
        return None
    return lo, hi


def validate(rules) -> list:
    """The rules cleaned (trimmed, type and source in lower case), or ValueError naming the first bad one."""
    if not isinstance(rules, list):
        raise ValueError("rules must be a list")
    if len(rules) > MAX_RULES:
        raise ValueError("at most %d rules" % MAX_RULES)
    out = []
    for n, r in enumerate(rules, 1):
        if not isinstance(r, dict):
            raise ValueError("rule %d isn't a rule" % n)
        label = str(r.get("label") or "").strip()
        name = label or "rule %d" % n
        if not label:
            raise ValueError("rule %d needs a label" % n)
        kind = str(r.get("type") or "").strip().lower()
        value = str(r.get("value") if r.get("value") is not None else "").strip()
        score = r.get("score")
        if kind not in TYPES:
            raise ValueError("%s: type must be one of %s" % (name, ", ".join(TYPES)))
        if not value:
            raise ValueError("%s: needs a value" % name)
        if kind == "regex":
            try:
                re.compile(value)
            except re.error as e:
                raise ValueError("%s: not a valid regular expression (%s)" % (name, e)) from None
        if kind == "words":
            value = ", ".join(_words(value))
            if not value:
                raise ValueError("%s: needs a value" % name)
        if kind in ("size", "outside") and _range(value) is None:
            raise ValueError("%s: size must be a range in MB like 20-200, 20- or -5" % name)
        if kind == "source":
            value = value.lower()
            if value not in SOURCES:
                raise ValueError("%s: source must be one of %s" % (name, ", ".join(SOURCES)))
        if score != EXCLUDE and (isinstance(score, bool) or not isinstance(score, int) or abs(score) > MAX_SCORE):
            raise ValueError("%s: score must be a whole number from -%d to %d" % (name, MAX_SCORE, MAX_SCORE))
        out.append({"label": label, "type": kind, "value": value, "score": score})
    return out


def _words(value) -> list:
    return [w for w in (" ".join(x.split()) for x in value.split(",")) if w]


def _has_word(name, word):
    """word stands by itself in name, in any case; spaces, dots and underscores between words are the same."""
    pat = r"[\s._]+".join(re.escape(w) for w in word.split())
    return re.search(r"(?<![^\W_])%s(?![^\W_])" % pat, name, re.I) is not None


def _matches(rule, name, size, source):
    kind, value = rule["type"], rule["value"]
    if kind == "contains":
        return value.lower() in name.lower()
    if kind == "regex":
        try:
            return re.search(value, name, re.I) is not None
        except re.error:
            return False
    if kind == "words":
        return any(_has_word(name, w) for w in _words(value))
    if kind in ("size", "outside"):
        r = _range(value)
        if r is None or not size:
            return False
        lo, hi = r
        return ((lo is None or size >= lo) and (hi is None or size <= hi)) == (kind == "size")
    if kind == "source":
        return value.lower() == source
    return False


def evaluate(rules, name: str, size: int, source: str):
    """(total, why) for one result: why lists the matching rules in order, e.g. ["+10 digital", "+2 DC"]."""
    total, why = 0, []
    for r in rules:
        if r["score"] != EXCLUDE and _matches(r, name or "", size or 0, source):
            label = SOURCES.get(r["value"].lower(), r["label"]) if r["type"] == "source" and \
                r["label"].lower() == r["value"].lower() else r["label"]
            total += r["score"]
            why.append("%+d %s" % (r["score"], label))
    return total, why


def excluded(rules, name: str, size: int, source: str, whole: bool = True):
    """The label of the first exclude rule a result meets, or None. whole: the file is one issue; a pack, a bundle or a
    variant cover isn't, so its size says nothing."""
    for r in rules:
        if r["score"] == EXCLUDE and (whole or r["type"] not in ("size", "outside")) \
                and _matches(r, name or "", size or 0, source):
            return r["label"]
    return None
