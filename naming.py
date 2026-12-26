"""The naming template for filed comics, and names and folders Windows can hold. Pure functions.

A template is text with {field}s, e.g. the default "{series} {number} ({year}) {tags}", which gives today's library
names ("Flashpoint - Wonder Woman and the Furies 001 (2011).cbr") and keeps a release's tags when it has some
("Batman 402 (1986) (digital) (Empire).cbz"). The fields are the display fields plus the series."""
import os
import re
import unicodedata

from sources import LABELS

FIELDS = ("series", "number", "year", "cover_date", "tags", "group", "height", "source", "size")
DEFAULT_TEMPLATE = "{series} {number} ({year}) {tags}"
MAX_TEMPLATE = 200
MAX_COMPONENT = 150  # characters in one folder or file name
_FIELD = re.compile(r"\{([^{}]*)\}")
_BAD_CHARS = '\\/:*?"<>|'
_EMPTY_BRACKETS = re.compile(r"\(\s*\)|\[\s*\]")
_RESERVED = {"CON", "PRN", "AUX", "NUL"} | {"COM%d" % i for i in range(1, 10)} | {"LPT%d" % i for i in range(1, 10)}


def validate(template: str) -> str:
    """The trimmed template, or ValueError saying what's wrong with it."""
    if not isinstance(template, str) or not template.strip():
        raise ValueError("The naming template is empty")
    t = template.strip()
    if len(t) > MAX_TEMPLATE:
        raise ValueError("The naming template is longer than %d characters" % MAX_TEMPLATE)
    used = _FIELD.findall(t)
    unknown = [f for f in used if f not in FIELDS]
    if unknown:
        raise ValueError("{%s} isn't a field; the fields are %s" % (unknown[0], ", ".join("{%s}" % f for f in FIELDS)))
    for need in ("series", "number"):
        if need not in used:
            raise ValueError("The naming template needs {%s}" % need)
    rest = _FIELD.sub("", t)
    bad = [c for c in rest if c in _BAD_CHARS + "{}"]
    if bad:
        raise ValueError("A file name can't hold %r" % bad[0])
    return t


def safe_component(text: str) -> str:
    """One folder or file name Windows can hold, made the way Mylar makes them (helpers.filesafe) so new names match
    the library it built: an em dash becomes " - ", accents go to plain letters, : ' " , ? ! and backslash are dropped,
    / and * become "-". Then < > | and control characters go, which Windows can't hold either."""
    s = str(text).replace("\u2014", " - ")
    ascii_ = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode("ascii")
    s = ascii_ if ascii_.strip() else s  # a name with nothing in ASCII keeps its own letters
    s = re.sub(r"[:'\",?!\\]", "", s)
    s = re.sub(r"[/*]", "-", s)
    s = "".join(c for c in s if c not in '<>|' and ord(c) >= 32)
    s = re.sub(r"\s+", " ", s).strip().rstrip(". ")
    if s.split(".")[0].upper() in _RESERVED:
        s = "_" + s
    return s[:MAX_COMPONENT].rstrip(". ")


def _number(n) -> str:
    m = re.fullmatch(r"(-?)(\d+)(.*)", str(n).strip())
    return (m.group(1) + m.group(2).zfill(3) + m.group(3)) if m else str(n).strip()


def _value(field, values) -> str:
    v = values.get(field)
    if v is None or v == "" or v == []:
        return ""
    if field == "number":
        return _number(v)
    if field == "tags":
        return " ".join("(%s)" % safe_component(t) for t in v if safe_component(t))
    if field == "height":
        return "%dpx" % int(v)
    if field == "size":
        return "%.1f MB" % (int(v) / 1048576)
    if field == "cover_date":
        return str(v)[:7]
    if field == "source":
        return LABELS.get(v, str(v))
    return str(v)


def render(template: str, values: dict, ext: str) -> str:
    """The file name the template gives for these values, ending in ext (lowercased)."""
    name = _FIELD.sub(lambda m: _value(m.group(1), values), template)
    while True:
        cleaned = _EMPTY_BRACKETS.sub("", name)
        if cleaned == name:
            break
        name = cleaned
    return safe_component(name) + ext.lower()


def series_folder(root: str, publisher, name: str, start_year) -> str:
    """<root>\\<Publisher>\\<Series>\\V<start year>, as the library lays series out (no V folder without a year)."""
    parts = [root, safe_component(publisher or "Unknown"), safe_component(name)]
    if start_year and str(start_year).strip().isdigit():
        parts.append("V%s" % str(start_year).strip())
    return os.path.join(*parts)


MIN_SERIES = 12  # a series shortened for a long path keeps at least this many characters


def fit(template: str, values: dict, ext: str, folder: str, limit: int, keep=(), suffix: str = "") -> str:
    """The template's name for these values, short enough that folder\\name stays under limit characters.

    A name that is too long first drops its tags and group, all but the tags in keep (a variant's label); then the
    series is cut, never below MIN_SERIES characters. suffix (" (2)") goes before the extension and counts. When no
    name fits, the template's own name comes back and the caller holds the file."""
    room = limit - 1 - len(os.path.join(folder, ""))

    def name(vals):
        return render(template + suffix, vals, ext)

    full = name(values)
    if len(full) <= room:
        return full
    short = dict(values, tags=[t for t in values.get("tags") or [] if t in keep], group=None)
    out = name(short)
    series = str(values.get("series") or "")
    while len(out) > room:
        cut = len(series) - (len(out) - room)
        if cut < MIN_SERIES:
            return full
        series = series[:cut].rstrip(" -.")
        out = name(dict(short, series=series))
    return out
