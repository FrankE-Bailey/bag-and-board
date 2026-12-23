"""Trade paperbacks and other collected editions: which series a trade belongs to. Pure functions."""
import re

import matcher

_SPLIT = re.compile(r"\s*:\s*|\s+-\s+")


def parent_key(name: str):
    """The parent series a trade's name gives, normalised and uninverted: "Gwenpool, The Unbelievable: Head of
    M.O.D.O.K." and "The Unbelievable Gwenpool: Lost In The Plot" both give "unbelievable gwenpool". None for a name
    with no ":" or " - "."""
    parts = _SPLIT.split(name or "", maxsplit=1)
    if len(parts) < 2 or not parts[0].strip():
        return None
    return matcher.normalise_series(parts[0]) or None


def _year(y):
    try:
        return int(str(y)[:4])
    except (TypeError, ValueError):
        return None


def pick_parent(trade: dict, candidates: list):
    """The comic_id of the series a trade belongs to: the same name before the ":", the same publisher, started no
    later than the trade; of several (Batman 1940 and 2016), the latest such. None when there's none."""
    key = parent_key(trade.get("name"))
    if key is None:
        return None
    ty = _year(trade.get("year"))
    pub = (trade.get("publisher") or "").strip().lower()
    best = None
    for c in candidates:
        if c.get("comic_id") == trade.get("comic_id") or matcher.normalise_series(c.get("name") or "") != key:
            continue
        if pub and (c.get("publisher") or "").strip().lower() not in ("", pub):
            continue
        cy = _year(c.get("year"))
        if ty is not None and cy is not None and cy > ty:
            continue
        if best is None or (cy or 0) > (_year(best.get("year")) or 0):
            best = c
    return best["comic_id"] if best else None


COLLECTED = ("trade", "gn", "hc")


def file_series(info: dict, trade_volume=None):
    """The (series, number) values the naming template gets for this issue: a numbered run of trades is
    "<series> Vol. NN" with no number; a one-book trade is "<parent> Vol. NN - <subtitle>" (or "<parent> - <subtitle>"
    with no volume known), with no number; single issues and one-shots are unchanged."""
    series, number = info["series"], str(info.get("number") or "")
    if (info.get("format") or "issues") not in COLLECTED:
        return series, number
    if int(info.get("count") or 2) > 1:
        return ("%s Vol. %02d" % (series, int(number)), "") if number.isdigit() else (series, number)
    parts = _SPLIT.split(series, maxsplit=1)
    if len(parts) < 2:
        return ("%s Vol. %02d" % (series, trade_volume), "") if trade_volume else (series, "")
    parent, sub = matcher.uninvert(parts[0].strip()), parts[1].strip()
    if trade_volume:
        return "%s Vol. %02d - %s" % (parent, trade_volume, sub), ""
    return "%s - %s" % (parent, sub), ""
