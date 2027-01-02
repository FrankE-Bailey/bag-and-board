"""Parse comic filenames and score them against a wanted issue. Pure functions."""
import re
from dataclasses import dataclass, field, replace

EXTENSIONS = ("cbr", "cbz", "cb7", "pdf")  # names read as comics
# Big enough that a digital release beats a far better-seeded scan (sources add at most +20),
# and an Empire digital beats another group's digital with many more sources.
DIGITAL_BONUS = 30
EMPIRE_BONUS = 25
TRADE_PENALTY = 150  # a collected edition must rank below any single issue, whatever its tags
TRADE_MARKER_BONUS = 15  # for a trade series: "Vol. 05" says trade, a bare "005" could be a single issue
TRADE_BARE_YEAR_TOLERANCE = 1  # so a bare number must be dated with the trade, not with the issues before it
_TRADE = re.compile(r"\b(?:tpb|volume|omnibus|collection|trade)\b|\bvol\.", re.I)
_VOLSUFFIX = re.compile(r"\s+(v|vol|volume)\s*\d+$")
# A file dated further than this from the issue's cover date is the same number in another run of the
# series (Batman 026 (2014) is Batman (2011) #26, not Batman (1940) #26), however good its tags.
YEAR_TOLERANCE = 2
TOME_LEAD = 15  # "Namibia T04 - Episode 4 [2013]" is dated by the French album, which comes out years before the English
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
    other: str | None = None  # the series' other reading, where "Episode" or "Ep." stands before the number
    tome: bool = False  # the number is given twice, the French way: "T04 - Episode 4"


def _volume(series: str):
    m = re.search(r"(?:^|\s)(?:v|vol|volume)\s*(\d+)$", series.strip(" -#"), re.I)
    return int(m.group(1)) if m and int(m.group(1)) < 100 else None


_INVERTED = re.compile(r"^(.+?),\s+(the|a|an)\s+(.+?)\s*$", re.I)
_TRAILING_ARTICLE = re.compile(r"^(.+?),\s+(the|a|an)\s*$", re.I)  # "Walking Dead, The"
_PART = re.compile(r"\s*:\s*|\s+-\s+")


def uninvert(name: str) -> str:
    """A library-style "Gwenpool, The Unbelievable" read as "The Unbelievable Gwenpool", and "Walking Dead, The" as
    "The Walking Dead" (also ", A" and ", An").
    Only the part before the first ":" or " - " is turned round; "Batman, Inc." stays as it is."""
    m = _PART.search(name)
    head, rest = (name[:m.start()], name[m.start():]) if m else (name, "")
    inv = _INVERTED.match(head)
    end = _TRAILING_ARTICLE.match(head)
    if end:
        head = "%s %s" % (end.group(2), end.group(1))
    elif inv:
        head = "%s %s %s" % (inv.group(2), inv.group(3), inv.group(1))
    return head + rest


def normalise_series(name: str, turn: bool = True) -> str:
    s = (uninvert(name) if turn else name).lower().replace("&", " and ")
    s = re.sub(r"[^a-z0-9]+", " ", s).strip()
    s = re.sub(r"^the\s+", "", s)
    s = _VOLSUFFIX.sub("", s)
    return re.sub(r"\s+", " ", s).strip()


# Marvel's event issues, numbered beside the plain ones: "10AI" (Age of Ultron), "14AU", "1NOW", "1INH"... Only these
# letters: after a number anything else is a word ("2nd printing", "3D", "100pgs")
_EVENT = "AI|AU|NOW|INH|MU|LR|HU|BEY"
_LETTERED = re.compile(r"(\d+)(%s)" % _EVENT, re.I)


def normalise_issue(num: str) -> str:
    s = num.strip().lstrip("#").strip()
    if s in ("½", "1/2"):
        return "0.5"
    m = re.fullmatch(r"(-?)(\d+)(?:\.(\w+))?", s)
    if not m:
        m = _LETTERED.fullmatch(s)
        return "%d%s" % (int(m.group(1)), m.group(2).lower()) if m else s.lower()
    sign, whole, frac = m.groups()
    whole = str(int(whole))
    if frac is None:
        return sign + whole
    if frac.isdigit():
        frac = frac.rstrip("0")
        return sign + whole + ("." + frac if frac else "")
    return sign + whole + "." + frac.lower()


_ISSUE_TOKEN = re.compile(r"(?:(?<=\s)|^)(#?-?\d+(?:\.\w+)?|½|#?\d+(?:%s))(?=\s|$)" % _EVENT, re.I)


_EPISODE = re.compile(r"(\s*[,:\u2013\u2014]\s*|\s+-\s*|\s+)(?:episode|ep)$", re.I)


_TOME = re.compile(r"[\s,:\u2013\u2014-]+T(\d{1,3})$", re.I)


def _episode(series: str):
    """(the series, its other reading or None) for the text before an issue number: in "Return to Aldebaran - Episode
    02" the word belongs to the number. Without a dash or comma ("The Lost Episode 2") it could be the name's own."""
    m = _EPISODE.search(series)
    if not m or not m.start():
        return series, None
    bare = series[:m.start()]
    return (bare, series) if m.group(1).strip() else (series, bare)


def parse_filename(filename: str):
    base, dot, ext = filename.rpartition(".")
    if not dot or ext.lower() not in EXTENSIONS:
        return None
    base = re.sub(r"([(\[][^()\[\]]*)$", r"\1)", base.replace("_", " "))  # "(Shadowcat-Empire.cbz": a bracket left open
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
        cands.append((m.group(1), before, m.end()))
    # "Batman.001.2016" / "Screw 003 - 200611": a bare trailing year, or YYYYMM(DD) date, after an issue number
    # is the release date, not the issue
    if len(cands) >= 2:
        m = re.fullmatch(r"(19[3-9]\d|20[0-3]\d)(?:(?:0[1-9]|1[0-2])(?:[0-3]\d)?)?", cands[-1][0])
        if m and (year is None or len(cands[-1][0]) > 4):
            text = cands.pop()[1]
            year = year or int(m.group(1))
    issue, series = (normalise_issue(cands[-1][0]), cands[-1][1]) if cands else (None, text)
    series, other, tome = series.strip(" -#"), None, False
    if cands and not text[cands[-1][2]:].strip(" -"):  # "Star Wars - Episode 1 - The Phantom Menace" is a title, not Star Wars #1
        series, other = _episode(series)
        t = _TOME.search(min(series, other, key=len)) if other else None
        if t and normalise_issue(t.group(1)) == issue:
            series, other, tome = t.string[:t.start()], None, True
    volume = _volume(series)
    if volume is None and other:
        volume = _volume(other)
    return Parsed(series=series, issue=issue, year=year, ext=ext.lower(), tags=tags, raw=filename,
                  volume=volume, other=other, tome=tome)


def score(parsed, want_series: str, want_issue: str, want_year, sources: int, free_slots: int, want_volume=None,
          volumes=False):
    """volumes: the series' issues are volumes (manga, months apart), so "Frieren - Beyond Journey's End v13" is #13."""
    if parsed is not None and parsed.issue is None and volumes and parsed.volume is not None:
        parsed = replace(parsed, issue=str(parsed.volume), volume=None)
    if parsed is None or parsed.issue is None:
        return None
    # both spellings: "Gwenpool, The Unbelievable" is "The Unbelievable Gwenpool", but "Sabrina, the Teenage
    # Witch" is also plain "Sabrina the Teenage Witch"
    if not ({normalise_series(n, turn) for n in (parsed.series, parsed.other) if n for turn in (True, False)}
            & {normalise_series(want_series), normalise_series(want_series, False)}):
        return None
    if parsed.issue != normalise_issue(want_issue):
        return None
    if parsed.volume is not None and want_volume is not None and parsed.volume != want_volume:
        # "Superman v2 206" is another run of Superman, unless its year says otherwise: sharers number some runs
        # across a wider family ("Sensational She-Hulk V2" follows The Savage She-Hulk)
        dated = parsed.year is not None and want_year is not None and abs(parsed.year - want_year) <= YEAR_TOLERANCE
        if not dated:
            return None
    off = None
    if parsed.year is not None and want_year is not None:
        off = abs(parsed.year - want_year)
        if off > YEAR_TOLERANCE and not (parsed.tome and 0 < want_year - parsed.year <= TOME_LEAD):
            return None
    pts = _points(parsed.tags, off, sources, free_slots)
    if is_trade(parsed.raw):
        pts -= TRADE_PENALTY
    return pts


def _points(tags, off, sources: int, free_slots: int) -> int:
    """The points every match earns: a close year, digital, Empire, tags, sources and free slots."""
    pts = 20 if off is not None and off <= 1 else 0
    # Frank prefers digital releases, and among those the Empire group ("digital-Empire", "Son of Ultron-Empire")
    tags = [t.lower() for t in tags]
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
    return pts


# --- trades, one-shots and graphic novels ------------------------------------------------------------------------

_MARKER = re.compile(r"(?:^|\s)(?:vol(?:ume)?\.?|v|tpb|book)\s*(\d{1,3})(?=\s|$|[^\w.])", re.I)
_FORMAT_WORDS = re.compile(r"\b(?:tpb|hc|gn|ogn|omnibus|deluxe edition|collection)\b", re.I)
_TRAILING_NUMBER = re.compile(r"(?:^|\s)#?(\d{1,4}(?:\.\d+)?)\s*$")


@dataclass
class TradeParsed:
    head: str          # the name before the volume marker (or before a trailing number)
    tail: str          # the name after the marker: a one-book trade's subtitle
    number: str | None
    marked: bool       # "Vol. 05", "v05", "TPB 5", "Book 5": says trade, where a bare "005" could be an issue
    year: int | None
    tags: list
    raw: str


def parse_trade(filename: str):
    """A file name read as a collected edition (or one-shot): None unless it's a comic file."""
    p = parse_filename(filename)
    if p is None:
        return None
    base = filename.rpartition(".")[0].replace("_", " ")
    base = re.sub(r"(\d)\.((?:19[3-9]|20[0-3])\d)(?!\d)", r"\1 \2", base)  # dotted names, as parse_filename
    base = re.sub(r"(?<!\d)\.|\.(?!\d)", " ", base)
    text = re.sub(r"[\(\[][^\)\]]*[\)\]]", " ", base)
    text = re.sub(r"\s+of\s+\d+", " ", text, flags=re.I)
    text = re.sub(r"\s+", " ", text).strip()
    year = p.year
    end = re.search(r"\s((?:19[3-9]|20[0-3])\d)$", text)
    # a bare year at the end after another number ("The.Walking.Dead.Vol.05.2006") is the date, not a number
    if end and (int(end.group(1)) == year or (year is None and re.search(r"\d", text[:end.start()]))):
        year, text = int(end.group(1)), text[:end.start()]
    m = _MARKER.search(text)
    if m and re.fullmatch(r"\s*#?\d{1,4}(?:\.\d+)?\s*", text[m.end():]):
        # "The New Mutants v1 005": a run volume, then the issue number
        head, tail, number, marked = text[:m.start()], "", text[m.end():].strip(" #"), False
    elif m:
        head, tail, number, marked = text[:m.start()], text[m.end():], m.group(1), True
    else:
        t = _TRAILING_NUMBER.search(text)
        head, tail, number, marked = (text[:t.start()], "", t.group(1), False) if t else (text, "", None, False)
    clean = lambda x: re.sub(r"\s+", " ", _FORMAT_WORDS.sub(" ", x)).strip(" -#")  # noqa: E731
    return TradeParsed(head=clean(head), tail=clean(tail), number=normalise_issue(number) if number else None,
                       marked=marked, year=year, tags=p.tags, raw=filename)


def _key(text: str) -> str:
    """A name compared part by part ("Parent: Subtitle", "Parent - Subtitle"), each part normalised."""
    return " ".join(x for x in (normalise_series(part) for part in _PART.split(text)) if x)


# Foreign-language editions: Novaro's Mexican Batman is not DC's Batman, whatever its number. Publishers count only
# inside a bracket tag ("Batman (Novaro) 0135"), so a title that merely contains the word isn't caught.
_FOREIGN_PUBLISHERS = (("editorial novaro", "Novaro", "Spanish"), ("novaro", "Novaro", "Spanish"), ("televisa", "Televisa", "Spanish"),
                       ("ecc ediciones", "ECC", "Spanish"), ("zinco", "Zinco", "Spanish"), ("ebal", "Ebal", "Portuguese"),
                       ("editora abril", "Abril", "Portuguese"), ("editorial vid", "Vid", "Spanish"),
                       ("planeta deagostini", "Planeta", "Spanish"), ("planeta de agostini", "Planeta", "Spanish"),
                       ("urban comics", "Urban Comics", "French"), ("splitter", "Splitter", "German"), ("cross cult", "Cross Cult", "German"),
                       ("ehapa", "Ehapa", "German"), ("norma editorial", "Norma", "Spanish"))
LANGUAGES = ("English", "Danish", "Dutch", "French", "German", "Italian", "Japanese", "Polish", "Portuguese", "Russian", "Spanish", "Swedish")
# Short codes that are also words, initials or shorthand (it, de, se, no) are left out: a missed one is a nuisance, an English
# comic refused is worse.
_TAGS = {t: lang for lang, tags in dict(
    English="english eng", Danish="danish dansk", Dutch="dutch nederlands nl nld", French="french français francais fr fre fra vf",
    German="german deutsch ger deu", Italian="italian italiano ita", Japanese="japanese jpn", Polish="polish polski pol",
    Portuguese="portuguese português portugues por pt-br ptbr", Russian="russian rus",
    Spanish="spanish español espanol castellano es esp spa", Swedish="swedish svenska swe").items() for t in tags.split()}


def _told(name: str):
    """(what a file's name says of its language: a publisher or the language, the language), or (None, None)."""
    raw = name or ""
    if re.search(r"_es_", raw, re.I) or re.search(r"\ben espa[ñn]ol\b", raw.replace("_", " "), re.I):
        return "Spanish", "Spanish"
    for tag in re.findall(r"[\(\[]([^\)\]]*)[\)\]]", raw):
        t = " ".join(tag.lower().split())
        for marker, label, lang in _FOREIGN_PUBLISHERS:
            if re.search(r"(?:^|\s)%s(?:\s|$)" % re.escape(marker), t):
                return label, lang
        for word in (t, *(w for w in t.split() if len(w) > 3)):
            if word in _TAGS:
                return _TAGS[word], _TAGS[word]
    return None, None


def language_of(name: str):
    """The language a file's name says it is in, by itself or by its publisher; None when it says nothing."""
    return _told(name)[1]


def foreign_edition(name: str):
    """The publisher or language that marks a name as a foreign-language edition ("Novaro", "Spanish"), or None."""
    label, lang = _told(name)
    return None if lang == "English" else label


def _other_language(name: str, issue: dict) -> bool:
    """A release in a language that isn't wanted for this issue (languages.py) is never it."""
    import languages
    return languages.refused(name, issue.get("language")) and not foreign_edition(issue.get("series") or "")


_LETTERS = r"[a-h](?:\s*(?:,|&|\+|and)\s*[a-h])*"
_ONE_STORY = re.compile(r"(?:(?:%s|[1-9](?:st|nd|rd|th)?|first|second|third|fourth|fifth|lead|main|back-?\s?up|single|one)[\s-]*)?"
                        r"stor(?:y|ies)(?:\s+only)?" % _LETTERS, re.I)


def one_story(name: str):
    """The bracketed tag that marks a release as one story out of an issue ("B Story", "A story only"), or None. The
    whole tag must say so: "(Love Stories)" and "(A Story About Snow)" are names."""
    for tag in re.findall(r"[\(\[]([^\)\]]*)[\)\]]", (name or "").replace("_", " ")):
        t = tag.strip()
        if _ONE_STORY.fullmatch(t) and t.lower() not in ("story", "stories"):
            return t
    return None


def series_names(issue: dict) -> list:
    """The names an issue's series goes by: its own, then the other names given to it."""
    return [issue["series"], *(issue.get("aliases") or ())]


def _years_off(year, years):
    return min(abs(year - y) for y in years)


def rival(name: str, issue: dict) -> bool:
    """True when the name's year fits the same number of another series called the same better than this issue:
    "Harley Quinn 022 (2016)" is #22 of the 2013 series, not of the 2016 one, whose #22 came out in 2017.
    issue["rivals"]: the years of those other issues, and issue["years"] this one's (catalogue._with_shape)."""
    if not issue.get("rivals") or not issue.get("years"):
        return False
    p = parse_filename(name)
    return p is not None and p.year is not None and _years_off(p.year, issue["rivals"]) < _years_off(p.year, issue["years"])


def years_off(name: str, issue: dict) -> int:
    """How many years a file's name is dated from the issue; 1 when either has no year, as nothing speaks for it."""
    p = parse_filename(name) or parse_trade(name)
    years = issue.get("years") or ([issue["year"]] if issue.get("year") else [])
    return _years_off(p.year, years) if p is not None and p.year is not None and years else 1


def judge(name: str, issue: dict, sources: int, free_slots: int):
    """_judge by the series' name, or by the first of its other names the file matches. A file dated nearer the same
    issue of another series by the same name in the catalogue is that series', never this one's."""
    if rival(name, issue):
        return None, None
    for n in series_names(issue):
        got = _judge(name, dict(issue, series=n), sources, free_slots)
        if got[0] is not None:
            return got
    return None, None


def _judge(name: str, issue: dict, sources: int, free_slots: int):
    """(score or None, trade volume or None) for a file name against a wanted issue, read the way the issue's
    series format needs: single issues as score() reads them; trades, graphic novels, hardcovers and one-shots by
    their volume marker and name. The trade volume is a one-book trade's own number ("Vol. 05 - Lost In The Plot")."""
    if _other_language(name, issue):
        return None, None
    if one_story(name):
        return None, None  # one story from an issue is never the issue
    fmt = issue.get("format") or "issues"
    started, want_year = series_year(name), issue.get("year")
    if started is not None and want_year is not None and started > want_year + (1 if fmt == "issues" else 0):
        return None, None  # "Star Trek (2026) 003": a series begun after the issue isn't its series
    if fmt == "issues":
        pts = score(parse_filename(name), issue["series"], issue["number"], issue.get("year"), sources, free_slots,
                    issue.get("volume"), bool(issue.get("volumes")))
        if pts is None and one_issue_book(issue):
            # a one-issue volume is usually a collected book, released under its book name ("Supergirl v09 -
            # Bizarrogirl"): read it as one, and still name it as the #1 it is in the catalogue
            pts = _judge(name, dict(issue, format="trade"), sources, free_slots)[0]
        return pts, None
    p = parse_trade(name)
    if p is None:
        return None, None
    want_year = issue.get("year")
    off = abs(p.year - want_year) if p.year is not None and want_year is not None else None
    if off is not None and off > YEAR_TOLERANCE:
        return None, None
    whole = _key(p.head + (" - " + p.tail if p.tail else ""))
    want = issue["series"]
    if fmt == "oneshot":
        if whole != _key(want) or p.number not in (None, "1"):
            return None, None
        return _points(p.tags, off, sources, free_slots), None
    if int(issue.get("count") or 2) > 1:  # a numbered run of trades: the number is the volume
        if _key(p.head) != _key(want) or p.number != normalise_issue(str(issue["number"])):
            return None, None
        if not p.marked and (off is None or off > TRADE_BARE_YEAR_TOLERANCE):
            return None, None
        return _points(p.tags, off, sources, free_slots) + (TRADE_MARKER_BONUS if p.marked else 0), None
    # one book: "Parent: Subtitle", whatever volume number the release marks it with. A bare number is an issue
    # of the miniseries it collects ("Batman - Damned 001"), never the book; a book with no subtitle is Vol. 1.
    if p.number is not None and not p.marked:
        return None, None
    parts = _PART.split(want, maxsplit=1)
    if len(parts) < 2 and p.number not in (None, "1"):
        return None, None
    vol = int(p.number) if p.marked and p.number and p.number.isdigit() else None
    if whole == _key(want):
        return _points(p.tags, off, sources, free_slots), vol
    if len(parts) == 2 and not p.tail and off is not None and _key(p.head) == _key(parts[1]) and p.number in (None, "1"):
        return _points(p.tags, off, sources, free_slots), vol  # the subtitle alone, dated with the trade
    return None, None


_SERIES_YEAR = re.compile(r"\(((?:19[3-9]|20[0-3])\d)\)\s*#?\d")


def series_year(name: str):
    """The year a file name says its series began, from "<series> (<year>) <number>" ("Star Trek (2026) 003
    (2026)"); None when it names none."""
    m = _SERIES_YEAR.search(name or "")
    return int(m.group(1)) if m else None


def one_issue_book(issue: dict) -> bool:
    """A single-issue series' only issue, #1: often a collected book ComicVine lists as a one-issue volume."""
    return ((issue.get("format") or "issues") == "issues" and int(issue.get("count") or 2) == 1
            and not issue.get("annual") and normalise_issue(str(issue["number"])) == "1")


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


@dataclass
class PackParsed:
    series: str
    first: int
    last: int
    year: int | None
    tags: list


_PACK_RANGE = re.compile(r"(?:^|\s)#?(\d{1,4})\s*-\s*#?(\d{1,4})$")
PACK_MAX = 200  # a wider "range" is a year span or a typo, not a pack


def as_comic(name: str) -> str:
    """A name as the matcher reads it: a .zip (a GetComics pack or a plain comic) is read as a .cbz, and so is a
    name with no comic extension at all (a Usenet release title)."""
    if name.lower().endswith(".zip"):
        return name[:-4] + ".cbz"
    return name if name.rpartition(".")[2].lower() in EXTENSIONS else name + ".cbz"


def parse_pack(name: str):
    """A file name or post title read as a pack of issues ("Batman - Dark Detective 001-006 (2005) (digital).zip",
    "Batman – Dark Detective #1 – 6 (2005)"), or None."""
    base = name.replace("–", "-").replace("—", "-")
    ext = base.rpartition(".")[2].lower()
    if ext in EXTENSIONS + ("zip",) and "." in base:
        base = base.rpartition(".")[0]
    base = base.replace("_", " ")
    year, tags = None, []
    for g in re.findall(r"[\(\[]([^\)\]]*)[\)\]]", base):
        g = g.strip()
        d = re.fullmatch(r"(?:%s)?(19[3-9]\d|20[0-3]\d)(?:[-.](?:0?[1-9]|1[0-2])(?:[-.][0-3]?\d)?)?" % _MONTH, g, re.I)
        if d and year is None:
            year = int(d.group(1))
        elif g:
            tags.append(g)
    text = re.sub(r"\s+", " ", re.sub(r"[\(\[][^\)\]]*[\)\]]", " ", base)).strip()
    m = _PACK_RANGE.search(text)
    if not m:
        return None
    first, last = int(m.group(1)), int(m.group(2))
    if not first < last or last - first >= PACK_MAX:
        return None
    series = re.sub(r"\s+", " ", text[:m.start()]).strip(" -#")
    if not series:
        return None
    return PackParsed(series=series, first=first, last=last, year=year, tags=tags)


def pack_covers(name: str, issue: dict):
    """A match score when the pack named `name` holds the wanted single issue, else None."""
    if (issue.get("format") or "issues") != "issues":
        return None
    p = parse_pack(name)
    if p is None or one_story(name) or _other_language(name, issue) or not re.fullmatch(r"\d+", str(issue.get("number") or "")):
        return None
    if not ({normalise_series(p.series), normalise_series(p.series, False)}
            & {normalise_series(n, turn) for n in series_names(issue) for turn in (True, False)}):
        return None
    if not p.first <= int(issue["number"]) <= p.last:
        return None
    want_year = issue.get("year")
    off = None
    if p.year is not None and want_year is not None:
        span = (p.last - p.first) // 12 + 1
        if not p.year - YEAR_TOLERANCE <= want_year <= p.year + span + YEAR_TOLERANCE:
            return None
        off = 0 if want_year >= p.year else p.year - want_year
    return _points([t.lower() for t in p.tags], off, 0, 0)


def bundle_covers(name: str, issue: dict):
    """(match score, (first, last)) when the comic file named `name` is a bundle, one book of several issues
    ("Saga 001-004 (2012).cbz"), holding the wanted single issue; else (None, None). A name with no comic extension
    (a Usenet title) could be several files, so it's never read as one."""
    if issue.get("annual") or name.rpartition(".")[2].lower() not in EXTENSIONS or is_trade(name):
        return None, None
    pts = pack_covers(name, issue)
    if pts is None:
        return None, None
    p = parse_pack(name)
    return pts, (p.first, p.last)
