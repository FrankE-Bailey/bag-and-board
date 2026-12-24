"""Plan how to match a whole unmatched library folder to a series: which series, what to do, file-to-issue pairs.

Pure functions over the series index and the catalogue's series; nothing here touches the files or the database.
"""
import collections
import os
import re

import matcher
from library_index import _key, _parse, match_in_series

_VFOLDER = re.compile(r"^v(\d{4})$", re.I)
_PAREN_YEAR = re.compile(r"^(.*?)\s*\((\d{4})\)\s*$")
_RANK = {"high": 0, "medium": 1, "low": 2}
_NOT_A_SERIES = "folder isn't a series"


def folder_identity(folder: str):
    """(name, year, publisher) a folder path implies: ".../Publisher/Name/V2015" or ".../Publisher/Name (2015)"."""
    parts = [p for p in re.split(r"[\\/]+", folder) if p and not re.fullmatch(r"[A-Za-z]:", p)]
    last = parts.pop() if parts else ""
    year = None
    m = _VFOLDER.match(last)
    if m and parts:
        year, last = m.group(1), parts.pop()
    else:
        m = _PAREN_YEAR.match(last)
        if m and m.group(1):
            last, year = m.group(1), m.group(2)
    return last, year, (parts[-1] if parts else None)


def _distance(a, b) -> int:
    try:
        return abs(int(a) - int(b))
    except (TypeError, ValueError):
        return 10 ** 6


def _candidates(norm: str, folder: str, year, publisher, series: dict) -> list:
    """Series named like this, best first: its folder, same year, same publisher, nearest year."""
    found = [c for c, s in series.items() if matcher.normalise_series(s["name"]) == norm]

    def rank(c):
        s = series[c]
        return (_key(s["location"]) != _key(folder) if s.get("location") else True,
                year is None or s.get("year") != year,
                (s.get("publisher") or "").casefold() != (publisher or "").casefold(),
                _distance(s.get("year"), year), c)
    return sorted(found, key=rank)


def _majority_name(files: list):
    names = collections.Counter()
    for f in files:
        p = _parse(os.path.basename(f["path"]))
        if p and p.series:
            names[matcher.normalise_series(p.series)] += 1
    return names.most_common(1)[0][0] if names else None


def _choose(folder, name, year, publisher, files, idx, series, comic_id):
    if comic_id in series:
        return comic_id
    owner = idx.by_folder.get(_key(folder))
    if owner in series:
        return owner
    for norm in (matcher.normalise_series(name), _majority_name(files)):
        found = _candidates(norm, folder, year, publisher, series) if norm else []
        if found:
            return found[0]
    return None


def _pairs(files: list, cid: str, idx) -> list:
    out = []
    for f in files:
        _, iid, annual, _how, reason = match_in_series(os.path.basename(f["path"]), cid, idx)
        if iid is None:
            out.append({"path": f["path"], "size": f["size"], "reason": reason})
            continue
        p = _parse(os.path.basename(f["path"]))
        out.append({"path": f["path"], "size": f["size"], "issue_id": iid, "annual": annual,
                    "number": p.issue if p else None, "conflict": False})
    seen = collections.Counter((x["issue_id"], x["annual"]) for x in out if "issue_id" in x)
    for x in out:
        if "issue_id" in x:
            x["conflict"] = seen[(x["issue_id"], x["annual"])] > 1
    return out


def folder_plan(folder: str, files: list, idx, series: dict, comic_id=None) -> dict:
    """How to match this folder: its series (or none), the action, each file's issue, and how sure we are."""
    name, year, publisher = folder_identity(folder)
    plan = {"folder": folder, "name": name, "year": year, "publisher": publisher, "count": len(files),
            "action": "add", "confidence": "low", "suggestion": None, "pairs": [], "paired": 0, "pinned_from": None}
    cid = _choose(folder, name, year, publisher, files, idx, series, comic_id)
    if cid is None:
        for f in files:
            p = _parse(os.path.basename(f["path"]))
            plan["pairs"].append({"path": f["path"], "size": f["size"], "number": p.issue if p else None})
        return plan
    s = series[cid]
    plan["suggestion"] = {"comic_id": cid, "name": s["name"], "year": s.get("year"),
                          "publisher": s.get("publisher"), "location": s.get("location")}
    plan["pairs"] = _pairs(files, cid, idx)
    plan["paired"] = sum(1 for x in plan["pairs"] if "issue_id" in x)
    here = bool(s.get("location")) and _key(s["location"]) == _key(folder)
    if not here:
        plan["action"], plan["pinned_from"] = "link", s.get("location")
    elif all(f["reason"] == _NOT_A_SERIES for f in files):
        plan["action"] = "rematch"
    else:
        plan["action"] = "files"
    sure = (matcher.normalise_series(s["name"]) == matcher.normalise_series(name) and year is not None
            and s.get("year") == year and files and plan["paired"] >= 0.8 * len(files))
    plan["confidence"] = "high" if sure else "medium"
    return plan


def order_plans(plans: list) -> list:
    """Surest first, then the biggest folders, then by path."""
    return sorted(plans, key=lambda p: (_RANK[p["confidence"]], -p["count"], p["folder"].lower()))


def _publisher_match(a, b) -> bool:
    a, b = (a or "").casefold().strip(), (b or "").casefold().strip()
    return bool(a and b and (a in b or b in a))


def best_volume(results: list, name: str, year, publisher):
    """volume_id of the likeliest ComicVine result for a folder: same name (required), then same start year, same
    publisher, more issues; ties keep ComicVine's order. None when no result is named like the folder."""
    norm = matcher.normalise_series(name)
    found = [r for r in results if norm and matcher.normalise_series(r.get("name") or "") == norm]
    if not found:
        return None

    def rank(r):
        return (year is not None and str(r.get("start_year")) == str(year),
                _publisher_match(r.get("publisher"), publisher), r.get("issues") or 0)
    return max(found, key=rank)["volume_id"]
