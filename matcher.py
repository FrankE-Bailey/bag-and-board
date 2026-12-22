"""Parse comic filenames and score them against a wanted issue. Pure functions."""
import re
from dataclasses import dataclass, field

EXTENSIONS = ("cbr", "cbz", "cb7", "pdf")
# Big enough that a digital release beats a far better-seeded scan (sources add at most +20),
# and an Empire digital beats another group's digital with many more sources.
DIGITAL_BONUS = 30
EMPIRE_BONUS = 25
TRADE_PENALTY = 150  # a collected edition must rank below any single issue, whatever its tags
_TRADE = re.compile(r"\b(?:tpb|volume|omnibus|collection|trade)\b|\bvol\.", re.I)
_VOLSUFFIX = re.compile(r"\s+(v|vol|volume)\s*\d+$")
# A file dated further than this from the issue's cover date is the same number in another run of the
# series (Batman 026 (2014) is Batman (2011) #26, not Batman (1940) #26), however good its tags.
YEAR_TOLERANCE = 2
_MONTH = (r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t(?:ember)?)?"
          r"|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?\s+")


@dataclass
class Parsed:
    series: str
    issue: str | None
    year: int | None
    ext: str
    tags: list = field(default_factory=list)
    raw: str = ""
    volume: int | None = None  # "Superman v2 206" -> 2; "Superman V1939 206" names a start year, not a volume


def _volume(series: str):
    m = re.search(r"(?:^|\s)(?:v|vol|volume)\s*(\d+)$", series.strip(" -#"), re.I)
    return int(m.group(1)) if m and int(m.group(1)) < 100 else None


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
        # "(2002)", "(2002-02)", "(2002.02.15)", "(February 2002)": all the release date
        d = re.fullmatch(r"(?:%s)?(19[3-9]\d|20[0-3]\d)(?:[-.](?:0?[1-9]|1[0-2])(?:[-.][0-3]?\d)?)?" % _MONTH, g, re.I)
        if d and year is None:
            year = int(d.group(1))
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
    # "Batman.001.2016" / "Screw 003 - 200611": a bare trailing year, or YYYYMM(DD) date, after an issue number
    # is the release date, not the issue
    if len(cands) >= 2:
        m = re.fullmatch(r"(19[3-9]\d|20[0-3]\d)(?:(?:0[1-9]|1[0-2])(?:[0-3]\d)?)?", cands[-1][0])
        if m and (year is None or len(cands[-1][0]) > 4):
            cands.pop()
            year = year or int(m.group(1))
    issue, series = (normalise_issue(cands[-1][0]), cands[-1][1]) if cands else (None, text)
    return Parsed(series=series.strip(" -#"), issue=issue, year=year, ext=ext.lower(), tags=tags, raw=filename,
                  volume=_volume(series))


def score(parsed, want_series: str, want_issue: str, want_year, sources: int, free_slots: int, want_volume=None):
    if parsed is None or parsed.issue is None:
        return None
    if normalise_series(parsed.series) != normalise_series(want_series):
        return None
    if parsed.issue != normalise_issue(want_issue):
        return None
    if parsed.volume is not None and want_volume is not None and parsed.volume != want_volume:
        # "Superman v2 206" is another run of Superman, unless its year says otherwise: sharers number some runs
        # across a wider family ("Sensational She-Hulk V2" follows The Savage She-Hulk)
        dated = parsed.year is not None and want_year is not None and abs(parsed.year - want_year) <= YEAR_TOLERANCE
        if not dated:
            return None
    pts = 0
    if parsed.year is not None and want_year is not None:
        off = abs(parsed.year - want_year)
        if off > YEAR_TOLERANCE:
            return None
        pts += 20 if off <= 1 else 0
    # Frank prefers digital releases, and among those the Empire group ("digital-Empire", "Son of Ultron-Empire")
    tags = [t.lower() for t in parsed.tags]
    if _digital(tags):
        pts += DIGITAL_BONUS
    if _empire(tags):
        pts += EMPIRE_BONUS
    if "c2c" in tags:
        pts += 5
    if any(t not in ("c2c", "digital") for t in tags):
        pts += 5  # a scanner/group tag at all
    pts += min(2 * max(sources, 0), 20)
    if free_slots > 0:
        pts += 10
    if is_trade(parsed.raw):
        pts -= TRADE_PENALTY
    return pts


def _digital(tags) -> bool:
    return any("digital" in t for t in tags)


def _empire(tags) -> bool:
    return any(re.search(r"\bempire\b", t) for t in tags)


def is_digital(name: str) -> bool:
    """A digital release by its name: tagged "digital", and not a "hybrid" (digital pages mixed with scans)."""
    p = parse_filename(name)
    tags = [t.lower() for t in (p.tags if p else [])]
    return _digital(tags) and not any("hybrid" in t for t in tags)


def is_trade(name: str) -> bool:
    return bool(_TRADE.search(name))


def pick_points(parsed, weights: dict) -> int:
    """The auto-download "pick" score's per-file part: points for a digital release and for Empire.
    ("largest file" is relative to the other results, so the search job adds it.)"""
    tags = [t.lower() for t in parsed.tags]
    return (weights.get("digital", 0) if _digital(tags) else 0) + (weights.get("empire", 0) if _empire(tags) else 0)


def query_name(series: str) -> str:
    s = re.sub(r"[^\w\s]+", " ", series)
    s = re.sub(r"^\s*the\s+", "", s, flags=re.I)
    return re.sub(r"\s+", " ", s).strip()
