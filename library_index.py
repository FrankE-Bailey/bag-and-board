"""The library index: every comic file under the library roots, matched to its issue and described.

Files are matched (in order) by a manual assignment, by the filename Mylar recorded for an issue of the
folder's series, then by the folder's series plus the issue number in the name. Nothing here touches the files.
"""
import os
import re
from dataclasses import dataclass, field

import matcher
import variants
from library import is_scan

COMIC_EXT = (".cbr", ".cbz", ".cb7", ".pdf", ".zip", ".rar")
_PARSE_EXT = {".zip": ".cbz", ".rar": ".cbr"}  # the matcher only knows comic extensions
_ANNUAL = re.compile(r"\bannual\b", re.I)
_NOT_GROUP = {"digital", "c2c", "noads", "webrip", "hybrid", "hd", "f", "fixed", "cover only"}


def _key(path: str) -> str:
    return os.path.normcase(os.path.normpath(path))


def is_comic(name: str) -> bool:
    return name.lower().endswith(COMIC_EXT)


def _year(*dates):
    out = []
    for d in dates:
        if d and len(d) >= 4 and d[:4].isdigit() and d[:4] != "0000":
            out.append(int(d[:4]))
    return out


def _in_variants_folder(path: str) -> bool:
    return os.path.basename(os.path.dirname(path)).lower() == variants.VARIANT_FOLDER


def _as_comic(name: str) -> str:
    stem, ext = os.path.splitext(name)
    return stem + _PARSE_EXT.get(ext.lower(), ext)


def _parse(name: str):
    return matcher.parse_filename(_as_comic(name))


@dataclass
class SeriesIndex:
    by_folder: dict = field(default_factory=dict)      # _key(series folder) -> comic_id
    by_mylar_name: dict = field(default_factory=dict)  # (comic_id, filename.lower()) -> (issue_id, annual)
    by_number: dict = field(default_factory=dict)      # (comic_id, annual, number) -> [(issue_id, [years])]
    annual_series: set = field(default_factory=set)    # series whose own name says Annual
    assignments: dict = field(default_factory=dict)    # _key(path) -> (comic_id, issue_id, annual)

    @classmethod
    def build(cls, rows_series, rows_issues, assignments):
        idx = cls(assignments=dict(assignments))
        for cid, name, location in rows_series:
            if location:
                idx.by_folder[_key(location)] = cid
            if name and _ANNUAL.search(name):
                idx.annual_series.add(cid)
        for cid, iid, annual, number, issue_date, release_date, location in rows_issues:
            annual = 1 if annual else 0
            if location:
                idx.by_mylar_name[(cid, os.path.basename(location.replace("\\", "/")).lower())] = (iid, annual)
            if number is not None and str(number).strip():
                k = (cid, annual, matcher.normalise_issue(str(number)))
                idx.by_number.setdefault(k, []).append((iid, _year(issue_date, release_date)))
        return idx


def match_file(path: str, idx: SeriesIndex):
    """(comic_id, issue_id, annual, how, reason): how is 'assigned', 'mylar' or 'number'; reason says why not."""
    a = idx.assignments.get(_key(path))
    if a:
        return a[0], a[1], 1 if a[2] else 0, "assigned", None
    folder = os.path.dirname(path)
    if _in_variants_folder(path):
        folder = os.path.dirname(folder)
    cid = idx.by_folder.get(_key(folder))
    if cid is None:
        return None, None, None, None, "folder isn't a series"
    name = os.path.basename(path)
    hit = idx.by_mylar_name.get((cid, name.lower()))
    if hit:
        return cid, hit[0], hit[1], "mylar", None
    p = _parse(name)
    if not p or p.issue is None:
        return None, None, None, None, "no issue number in the name"
    annual = 1 if _ANNUAL.search(name) and cid not in idx.annual_series else 0
    what = ("annual #%s" if annual else "#%s") % p.issue
    cands = idx.by_number.get((cid, annual, p.issue), [])
    if not cands:
        return None, None, None, None, "no %s in this series" % what
    if len(cands) > 1:
        if p.year is None:
            return None, None, None, None, "%s matches %d issues" % (what, len(cands))
        dist = sorted((min((abs(y - p.year) for y in years), default=10 ** 6), iid) for iid, years in cands)
        if dist[0][0] == dist[1][0]:
            return None, None, None, None, "%s matches %d issues" % (what, len(cands))
        return cid, dist[0][1], annual, "number", None
    return cid, cands[0][0], annual, "number", None


def _group(tags):
    for t in reversed(tags):
        low = t.lower()
        if low.startswith("digital-"):
            return t[len("digital-"):] or None
        if low not in _NOT_GROUP:
            return t
    return None


def describe(path: str, size, height) -> dict:
    """tags, release group, kind ('digital' | 'scan' | 'unknown') and variant label (None: not a variant)."""
    name = os.path.basename(path)
    p = _parse(name)
    tags = list(p.tags) if p else []
    if matcher.is_digital(_as_comic(name)) or (height and not is_scan(height)):
        kind = "digital"
    elif height and is_scan(height):
        kind = "scan"
    else:
        kind = "unknown"
    variant = None
    if _in_variants_folder(path) or variants.is_variant(name, size):
        variant = variants.label(name) or "variant"
    return dict(tags=tags, grp=_group(tags), kind=kind, variant=variant)
