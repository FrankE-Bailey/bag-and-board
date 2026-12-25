"""Import: turn library folders that no series explains into series, by guessing each one's ComicVine volume.

Pure guessing and scoring first (guess, score, preview, confidence), then Importer: a background worker that guesses
every new unmatched folder after each library pass, imports the sure ones by itself, and imports, undoes and copies
in ("Import from...") on request. Nothing here opens a comic file for writing: a series added is catalogue rows,
and Import from... copies files byte for byte.
"""
import collections
import hashlib
import os
import re

import matcher
import trades
from library_index import SeriesIndex, _as_comic, _parse, is_comic, match_in_series
from unmatched import _norm, folder_identity

_SCENE = re.compile(r"\[[^\]]*\]|\((?:digital|webrip|c2c|f|ctc|\d{4}|[^)]*-empire|[^)]*scans?)\)", re.I)
_VOL = re.compile(r"\b(?:vol(?:ume)?\.?\s*\d+|v\d{1,4})\s*$", re.I)
_COLLECTED = ("trade", "gn", "hc")

SURE_SCORE, SURE_LEAD, SURE_SHARE, LIKELY_SCORE = 80, 15, 0.8, 60


def clean_name(name: str) -> str:
    """A folder's name as a series name: scene tags, "(2016)", "V2016" and "Vol 2" taken off."""
    s = _SCENE.sub(" ", name or "")
    s = _VOL.sub(" ", s.strip())
    return re.sub(r"\s+", " ", s).strip(" -_.")


def fingerprint(files: list) -> str:
    """What a folder holds, as far as a guess cares: its files' names and sizes, in any order."""
    items = sorted("%s|%s" % (os.path.basename(f["path"]).lower(), f.get("size")) for f in files)
    return hashlib.sha1("\n".join(items).encode("utf-8")).hexdigest()


def guess(folder: str, files: list) -> dict:
    """What a folder probably is: {"name", "year", "highest", "count", "collected", "above"}.

    name: the series name most files carry, when at least half agree; else the folder's own name, cleaned.
    year: the earliest year in the file names, else the folder's. above: the folder names over it, lowercased, for
    matching a publisher."""
    own, folder_year, _ = folder_identity(folder)
    raw, years, numbers, trade_marks = collections.Counter(), [], [], 0
    for f in files:
        base = os.path.basename(f["path"])
        p = _parse(base)
        if p and p.series:
            raw[p.series.strip()] += 1
        if p and p.year:
            years.append(int(p.year))
        if p and p.issue:
            try:
                numbers.append(int(float(p.issue)))
            except ValueError:
                pass
        t = matcher.parse_trade(_as_comic(base))
        if t and t.marked:
            trade_marks += 1
    by_norm = collections.Counter()
    for name, n in raw.items():
        by_norm[_norm(name)] += n
    name = clean_name(own)
    if by_norm:
        top, n = by_norm.most_common(1)[0]
        if files and n * 2 >= len(files):
            name = max((r for r in raw if _norm(r) == top), key=lambda r: raw[r])
    parts = [p for p in re.split(r"[\\/]+", folder) if p and not re.fullmatch(r"[A-Za-z]:", p)]
    year = str(min(years)) if years else folder_year
    return {"name": name, "year": year, "highest": max(numbers) if numbers else 0, "count": len(files),
            "collected": bool(files) and trade_marks * 2 > len(files), "above": {p.lower() for p in parts[:-1]}}


def _year_gap(a, b):
    try:
        return abs(int(a) - int(b))
    except (TypeError, ValueError):
        return None


def score(vol: dict, g: dict) -> int:
    """How well a ComicVine volume fits a folder's guess: name 40, start year 35 (30 within a year), enough issues 15,
    publisher among the folders above 10, collected-or-not agreeing 5."""
    s = 0
    if _norm(vol.get("name") or "") == _norm(g["name"]):
        s += 40
    gap = _year_gap(vol.get("start_year"), g.get("year"))
    if gap == 0:
        s += 35
    elif gap == 1:
        s += 30
    if (vol.get("issues") or 0) >= (g.get("highest") or 0):
        s += 15
    pub = (vol.get("publisher") or "").strip().lower()
    if pub and any(pub == a or pub in a or a in pub for a in g.get("above") or () if len(a) > 2):
        s += 10
    fmt = trades.guess_format(vol.get("name"), vol.get("deck"), vol.get("issues"))
    if (fmt in _COLLECTED) == bool(g.get("collected")):
        s += 5
    return s


def preview(vol: dict, issues: list, files: list) -> int:
    """How many of the folder's files match one of the volume's issues, as the library index would match them."""
    cid = "cv:%s" % vol["volume_id"]
    fmt = trades.guess_format(vol.get("name"), vol.get("deck"), vol.get("issues") or len(issues))
    rows = [(cid, i["issue_id"], 0, i.get("number"), i.get("cover_date"), i.get("store_date"), None) for i in issues]
    idx = SeriesIndex.build([(cid, vol.get("name"), None, fmt)], rows, {})
    return sum(1 for f in files if is_comic(os.path.basename(f["path"]))
               and match_in_series(os.path.basename(f["path"]), cid, idx)[1] is not None)


def confidence(ranked: list, count: int) -> str:
    """sure, likely or unsure, from the candidates' (score, files matched), best first, and the folder's file count:
    sure is a score of 80 or more, 15 ahead of the next, matching 80 % of the files."""
    if not ranked:
        return "unsure"
    top, matched = ranked[0]
    lead = top - ranked[1][0] if len(ranked) > 1 else top
    if top >= SURE_SCORE and lead >= SURE_LEAD and count and matched >= SURE_SHARE * count:
        return "sure"
    return "likely" if top >= LIKELY_SCORE else "unsure"
