"""Trade paperbacks and other collected editions: which series a trade belongs to. Pure functions."""
import datetime
import re
import time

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
    """The comic_id of the series a trade belongs to: its very name (ComicVine files a trade run so) or else the same name
    before the ":", the same publisher, started no later than the trade; of several (Batman 1940 and 2016), the latest
    such. None when there's none."""
    return _parent(trade, candidates, matcher.normalise_series(trade.get("name") or "")) or _parent(trade, candidates, parent_key(trade.get("name")))


def _parent(trade, candidates, key):
    if not key:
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
    dash = lambda x: re.sub(r"\s*:\s*", " - ", x).strip()  # noqa: E731 - a colon in a name becomes " - "
    if int(info.get("count") or 2) > 1:
        return ("%s Vol. %02d" % (dash(series), int(number)), "") if number.isdigit() else (dash(series), number)
    parts = _SPLIT.split(series, maxsplit=1)
    if len(parts) < 2:
        return ("%s Vol. %02d" % (series, trade_volume), "") if trade_volume else (series, "")  # no ":" here
    parent, sub = matcher.uninvert(parts[0].strip()), dash(parts[1])
    if trade_volume:
        return "%s Vol. %02d - %s" % (parent, trade_volume, sub), ""
    return "%s - %s" % (parent, sub), ""


_GUESS = [(re.compile(r"\b(?:trade paperbacks?|tpb|collects|collected editions?|omnibus)\b", re.I), "trade"),
          (re.compile(r"\b(?:hardcovers?|hc)\b", re.I), "hc"),
          (re.compile(r"\b(?:graphic novels?|ogn)\b", re.I), "gn")]


_VOLUME_NAME = re.compile(r"^\s*vol(?:ume|\.)?\s*(?:\d+|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)"
                          r"\b", re.I)


def guess_format(name, deck, count, issue_names=()) -> str:
    """A new ComicVine series' format from its name and deck: trade, hc or gn by their words; else a run whose named
    issues are all "Volume 1: ...", "Vol. 2" and so on is trades (ComicVine files a trade run under the bare series
    name, as Star Trek (2023)); else one issue is a one-shot and more are issues."""
    text = " ".join(x for x in (name, deck) if x)
    for rx, fmt in _GUESS:
        if rx.search(text):
            return fmt
    named = [n for n in issue_names or () if n and n.strip()]
    if named and all(_VOLUME_NAME.match(n) for n in named):
        return "trade"
    return "oneshot" if int(count or 0) == 1 else "issues"


# how the description of a collected edition starts. Only so: an ordinary series' lists the books that collect it
# ("Trade Paperbacks #01-05: ...", "Collected Editions ...")
_ABOUT = re.compile(r"\s*(?:series of (?:[\w-]+ ){0,3}?(?:(?P<run>trade paperbacks|tpbs|collected editions)|(?P<runs>hardcovers|hardcover collections))\b"
                    r"|(?:(?:deluxe|oversized) )?(?:(?P<book>trade paperback|tpb)|(?P<hard>hardcover))(?: and trade paperback)?(?: (?:collecting|that collects|collection)\b|\s*\.?\s*$))", re.I)


def about_format(about):
    """trade or hc when a volume's description starts as a collected edition's does, else None."""
    m = _ABOUT.match(about or "")
    return None if m is None else "trade" if m["run"] or m["book"] else "hc"


def volume_format(vol: dict, issue_names=()) -> str:
    """guess_format for a ComicVine volume, by its description too when its name, deck and issues say nothing."""
    got = guess_format(vol.get("name"), vol.get("deck"), vol.get("issues"), issue_names)
    return got if got in COLLECTED else about_format(vol.get("about")) or got


def lookup_filter(parent: dict, volumes: list) -> list:
    """The ComicVine volumes that are this series' trades: named "<parent>: ..." or "<parent> - ..." (an inverted
    name either way), or just as it and said to be collected editions, from the same publisher, starting within the parent's run plus two years."""
    key = matcher.normalise_series(parent.get("name") or "")
    pub = (parent.get("publisher") or "").strip().lower()
    lo, hi = _year(parent.get("year")), parent.get("last_year")
    out = []
    for v in volumes:
        same = matcher.normalise_series(v.get("name") or "") == key and v.get("volume_id") != parent.get("comic_id") and volume_format(v) in COLLECTED
        if not key or (parent_key(v.get("name")) != key and not same):
            continue
        vp = (v.get("publisher") or "").strip().lower()
        if pub and vp and vp != pub:
            continue
        y = _year(v.get("start_year"))
        if y is not None and ((lo is not None and y < lo) or (hi is not None and y > int(hi) + 2)):
            continue
        out.append(v)
    return out


WANTS = ("all", "new", "none")


class AddError(Exception):
    """Adding a series from ComicVine failed; status is the HTTP status the route answers with."""
    def __init__(self, status: int, msg: str):
        super().__init__(msg)
        self.status = status


def new_folder(cat, root: str, vol: dict, volume_id: str, fmt: str) -> str:
    """The folder for a series about to be added, by the naming rules, that no other series has: a folder belongs to
    one series, so sharing it would take the other's files. A collection beside its miniseries (same name, publisher
    and year) gets "<name> TPB" (or HC), anything else "<name> (<ComicVine number>)"."""
    import naming
    from library_index import _key
    name = vol.get("name") or volume_id
    used = {_key(r[2]): (r[3] if len(r) > 3 else None) for r in cat.index_inputs()[0] if r[2]}

    def folder(n):
        return naming.series_folder(root, vol.get("publisher"), n, vol.get("start_year"))
    first = folder(name)
    if _key(first) not in used:
        return first
    label = {"hc": "HC", "trade": "TPB", "gn": "TPB"}.get(fmt)
    if fmt == "oneshot" and used[_key(first)] == "issues":  # one book of a miniseries' name collects it
        label = "TPB"
    if label and _key(folder("%s %s" % (name, label))) not in used:
        return folder("%s %s" % (name, label))
    return folder("%s (%s)" % (name, volume_id))


def add_from_cv(cv, cat, roots, volume_id: str, fmt=None, feed=None, priority: str = "user", folder=None,
                issue_status=None, want=None, today=None) -> str:
    """Add a ComicVine volume as a series with its issues, its folder made from the naming rules under the first
    library folder (or the given folder, unchanged); its format is the guess (source cv) unless fmt says otherwise
    (source you). issue_status ("Wanted" or "Skipped") is the new issues' status: an import adds them Skipped.
    want: what a person adding it chose. "all"; "new", the issues out from today (YYYY-MM-DD) on, the rest Skipped; or
    "none", all Skipped and the series paused, so that later issues aren't wanted either. The message."""
    import comicvine
    from catalogue import PAUSED, CatalogueError, effective_date
    if not comicvine.ready(cv):
        raise AddError(503, "Adding a series needs a ComicVine key (Settings → Library)")
    if volume_id in cat.comics_info():
        raise AddError(409, "That series is already in the catalogue")
    rts = tuple(roots or ())
    if not rts:
        raise AddError(503, "There's no library folder to put a new series in")
    try:
        vol = cv.volume(volume_id, priority=priority)
        issues = cv.volume_issues(volume_id, priority=priority)
    except comicvine.ComicVineBusy as e:
        raise AddError(503, str(e))
    except comicvine.ComicVineError as e:
        raise AddError(502, str(e))
    name = vol.get("name") or volume_id
    guess = volume_format(dict(vol, name=name, issues=vol.get("issues") or len(issues)), [i.get("name") for i in issues])
    chosen = fmt or guess
    folder = folder or new_folder(cat, rts[0], vol, volume_id, chosen)
    try:
        cat.add_series(volume_id, name, vol.get("start_year"), vol.get("publisher"), folder, vol.get("cover_url"))
    except CatalogueError as e:
        raise AddError(409, str(e))
    says, held, fresh = "", 0, issues
    if want == "none":  # before its issues: a paused series' come in Skipped
        cat.set_series_fields(volume_id, {"status": PAUSED})
        says = ", none wanted, and it's paused"
    elif want == "new":
        day = today or datetime.date.today().isoformat()
        fresh = [i for i in issues if (effective_date(i.get("store_date"), i.get("cover_date")) or "") >= day]
        old = [i for i in issues if i not in fresh]
        says = ", %s wanted" % (len(fresh) or "none")
        # the older ones first, and not marked refreshed: cut short here, the series is looked at again
        held = cat.add_cv_issues(volume_id, old, time.time(), mark_refreshed=False, status="Skipped")
    elif want == "all":
        says = ", all wanted"
    n = held + cat.add_cv_issues(volume_id, fresh, time.time(), status=issue_status)
    cat.set_series_format(volume_id, chosen, "you" if chosen != guess else "cv")
    label = {"trade": "trade", "gn": "graphic novel", "hc": "hardcover", "oneshot": "one-shot"}.get(chosen)
    msg = "Added %s (%s)%s with %d issue%s%s; new files go in %s" % (
        name, vol.get("start_year") or "?", " as a %s" % label if label else "", n, "" if n == 1 else "s", says, folder)
    if feed is not None:
        feed.add("catalogue", msg)
    return msg
