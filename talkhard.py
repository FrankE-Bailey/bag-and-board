"""TalkHard: the weekly release list Mylar uses, run by its volunteers (WillowMist). It lists a week's comics days before
ComicVine does. No key or account; the only thing sent is the week's number. Its cover pictures are never used."""
import datetime
import json
import logging
import re
import urllib.error
import urllib.request

log = logging.getLogger(__name__)

URL = "https://talkhard.notaninja.party/newcomics.php?week=%d&year=%d"
TIMEOUT = 30
MAX_BYTES = 8 << 20  # a full week is under 200 KB


class TalkHardError(Exception):
    pass


def week_number(mon: str) -> tuple:
    """(week, year) as TalkHard counts them: weeks start on Sunday and a year's first Sunday starts week 1. The Sunday
    before the Monday is used, so a week over New Year is the old year's last, never week 0 (which it refuses)."""
    sun = datetime.date.fromisoformat(mon) - datetime.timedelta(days=1)
    return int(sun.strftime("%U")), sun.year


def _text(v, most: int = 200):
    """v as short text, or None: numbers come as text or as numbers."""
    if isinstance(v, bool) or not isinstance(v, (str, int, float)):
        return None
    return str(v).strip()[:most] or None


def _digits(v):
    s = _text(v)
    return s if s and re.fullmatch(r"[0-9]{1,12}", s) else None


def _row(r, first: str, last: str):
    """One issue in ComicVine.week_issues' words, or None for one that can't be read or is out another week."""
    if not isinstance(r, dict):
        return None
    name, number, day = _text(r.get("series")), _text(r.get("issue"), 20), _text(r.get("shipdate"))
    if not name or not number or not day or not re.fullmatch(r"\d{4}-\d\d-\d\d", day) or not first <= day <= last:
        return None
    year = _digits(r.get("seriesyear"))
    return {"issue_id": _digits(r.get("issueid")), "number": number, "store_date": day,
            "volume_id": _digits(r.get("comicid")), "volume_name": name,
            "start_year": year if year and len(year) == 4 else None, "publisher": _text(r.get("publisher"), 80)}


class TalkHard:
    def __init__(self, opener=urllib.request.urlopen):
        self.opener = opener

    def week(self, mon: str) -> list:
        """The issues out in the week starting mon (a Monday). Raises TalkHardError."""
        req = urllib.request.Request(URL % week_number(mon), headers={"User-Agent": "BagAndBoard",
                                                                      "Accept": "application/json"})
        try:
            with self.opener(req, timeout=TIMEOUT) as r:
                raw = r.read(MAX_BYTES + 1)
        except urllib.error.HTTPError as e:
            raise TalkHardError("TalkHard answered with error %d" % e.code) from None
        except OSError:
            raise TalkHardError("TalkHard didn't answer") from None
        try:
            rows = json.loads(raw) if len(raw) <= MAX_BYTES else None
        except ValueError:
            rows = None
        if not isinstance(rows, list):
            raise TalkHardError("TalkHard sent something unexpected")
        last = (datetime.date.fromisoformat(mon) + datetime.timedelta(days=6)).isoformat()
        return [x for x in (_row(r, mon, last) for r in rows) if x]
