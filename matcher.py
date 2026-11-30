"""Parse comic filenames and score them against a wanted issue. Pure functions."""
import re
from dataclasses import dataclass, field

EXTENSIONS = ("cbr", "cbz", "cb7", "pdf")
_TRADE = re.compile(r"\b(?:tpb|volume|omnibus|collection|trade)\b|\bvol\.", re.I)
_VOLSUFFIX = re.compile(r"\s+(v|vol|volume)\s*\d+$")


@dataclass
class Parsed:
    series: str
    issue: str | None
    year: int | None
    ext: str
    tags: list = field(default_factory=list)
    raw: str = ""


def normalise_series(name: str) -> str:
    s = name.lower().replace("&", " and ")
    s = re.sub(r"[^a-z0-9]+", " ", s).strip()
    s = re.sub(r"^the\s+", "", s)
    s = _VOLSUFFIX.sub("", s)
    return re.sub(r"\s+", " ", s).strip()


def normalise_issue(num: str) -> str:
    s = num.strip().lstrip("#").strip()
    if s in ("½", "1/2"):
        return "0.5"
    m = re.fullmatch(r"(-?)(\d+)(?:\.(\w+))?", s)
    if not m:
        return s.lower()
    sign, whole, frac = m.groups()
    whole = str(int(whole))
    if frac is None:
        return sign + whole
    if frac.isdigit():
        frac = frac.rstrip("0")
        return sign + whole + ("." + frac if frac else "")
    return sign + whole + "." + frac.lower()


_ISSUE_TOKEN = re.compile(r"(?:(?<=\s)|^)(#?-?\d+(?:\.\w+)?|½)(?=\s|$)")


def parse_filename(filename: str):
    base, dot, ext = filename.rpartition(".")
    if not dot or ext.lower() not in EXTENSIONS:
        return None
    base = base.replace("_", " ")
    base = re.sub(r"(\d)\.((?:19[3-9]|20[0-3])\d)(?!\d)", r"\1 \2", base)  # "001.2016" is issue + year
    base = re.sub(r"(?<!\d)\.|\.(?!\d)", " ", base)  # dots as separators, but keep "1.5"
    year, tags = None, []
    for g in re.findall(r"[\(\[]([^\)\]]*)[\)\]]", base):
        g = g.strip()
        if re.fullmatch(r"(19[3-9]\d|20[0-3]\d)", g) and year is None:
            year = int(g)
        elif re.fullmatch(r"\d+", g):
            continue  # "(6)" count suffix
        elif g:
            tags.append(g)
    text = re.sub(r"[\(\[][^\)\]]*[\)\]]", " ", base)
    text = re.sub(r"\s+of\s+\d+", " ", text, flags=re.I)
    text = re.sub(r"\s+", " ", text).strip()
    cands = []
    for m in _ISSUE_TOKEN.finditer(text):
        before = text[: m.start()].rstrip()
        if re.search(r"(?:^|\s)(v|vol\.?|volume)$", before, re.I):
            continue
        cands.append((m.group(1), before))
    # "Batman.001.2016" — a bare trailing year after an issue number is the year, not the issue
    if year is None and len(cands) >= 2 and re.fullmatch(r"19[3-9]\d|20[0-3]\d", cands[-1][0]):
        year = int(cands.pop()[0])
    issue, series = (normalise_issue(cands[-1][0]), cands[-1][1]) if cands else (None, text)
    return Parsed(series=series.strip(" -#"), issue=issue, year=year, ext=ext.lower(), tags=tags, raw=filename)


def score(parsed, want_series: str, want_issue: str, want_year, sources: int, free_slots: int):
    if parsed is None or parsed.issue is None:
        return None
    if normalise_series(parsed.series) != normalise_series(want_series):
        return None
    if parsed.issue != normalise_issue(want_issue):
        return None
    pts = 0
    if parsed.year is not None and want_year is not None:
        pts += 20 if abs(parsed.year - want_year) <= 1 else -30
    other = False
    for t in parsed.tags:
        tl = t.lower()
        if tl == "c2c" or tl == "digital":
            pts += 5
        else:
            other = True
    if other:
        pts += 5
    pts += min(2 * max(sources, 0), 20)
    if free_slots > 0:
        pts += 10
    if _TRADE.search(parsed.raw):
        pts -= 50
    return pts


def query_name(series: str) -> str:
    s = re.sub(r"[^\w\s]+", " ", series)
    s = re.sub(r"^\s*the\s+", "", s, flags=re.I)
    return re.sub(r"\s+", " ", s).strip()
