"""A small ComicVine client: a volume's issues, paced to stay well inside ComicVine's limits.

ComicVine allows about 200 requests an hour per type of lookup and asks for no more than one a second, so this
client keeps requests at least `gap` seconds apart and refuses (ComicVineBusy) once `per_hour` requests have been
made in the last hour. The API key never appears in an error message."""
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import threading

BASE = "https://comicvine.gamespot.com/api"
USER_AGENT = "bag-and-board/1.0"
PAGE = 100
_LEADING = re.compile(r"^-?\d+(\.\d+)?")
LAST = 10 ** 9  # sort position for issue numbers that aren't numbers
RATE_LIMITED = (420, 429)  # HTTP codes ComicVine uses for "slow down"
RATE_LIMIT_STATUS = 107  # status_code in a ComicVine reply for the same


class ComicVineError(Exception):
    pass


class ComicVineBusy(ComicVineError):
    """This hour's request budget is used up; try again later."""


KEY = re.compile(r"[0-9A-Fa-f]{40}")  # a ComicVine API key: 40 hexadecimal characters


def ready(cv) -> bool:
    """A client with a key. The key can be typed in Settings while the app runs, so this is asked each time."""
    return cv is not None and bool(getattr(cv, "api_key", True))


def int_number(number) -> int:
    """A sortable number for an issue number, like Mylar's Int_IssueNumber: "12.5" -> 12500. Unusual numbers
    ("AU", None) sort after everything else."""
    s = str(number).strip() if number is not None else ""
    if s == "1/2":
        return 500
    m = _LEADING.match(s)
    if not m:
        return LAST
    try:
        v = round(float(m.group(0)) * 1000)
    except (OverflowError, ValueError):  # "9" * 400 is infinity as a float
        return LAST
    return v if abs(v) < LAST else LAST  # SQLite integers stop at 2**63; real issue numbers are far below this


def _fetch(url: str) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


# Calls left this hour below which each kind of work stops, so background passes always leave room for what a
# person is doing (spec 0a). "user" stops only when the budget is spent.
FIELDS_VERSION = 2  # version of the issue fields fetched; a stored row with a lower one is fetched again, last
FLOORS = {"user": 0, "filing": 10, "releases": 30, "refresh": 40, "import": 60, "bulk": 80}


class ComicVine:
    def __init__(self, api_key: str, fetch=None, clock=time.monotonic, sleep=time.sleep,
                 per_hour: int = 180, gap: float = 1.1):
        self.api_key = api_key
        self.fetch = fetch or _fetch
        self.clock, self.sleep = clock, sleep
        self.per_hour, self.gap = per_hour, gap
        self._sent = []  # clock times of requests in the last hour
        self._lock = threading.Lock()  # the refresh thread and web requests share one client and one budget

    def _redact(self, text: str) -> str:
        for k in {self.api_key, urllib.parse.quote(self.api_key)}:
            if k:
                text = text.replace(k, "***")
        return text

    def remaining(self) -> int:
        """Requests left in the current rolling hour."""
        with self._lock:
            now = self.clock()
            return self.per_hour - sum(1 for t in self._sent if now - t < 3600)

    def _get(self, path: str, params: dict, priority: str = "user") -> dict:
        if priority not in FLOORS:
            raise ValueError("unknown ComicVine priority %r" % priority)
        with self._lock:  # one request at a time, so the gap and the hourly budget hold across threads
            if priority != "user":
                now = self.clock()
                left = self.per_hour - sum(1 for t in self._sent if now - t < 3600)
                if left <= FLOORS[priority]:
                    raise ComicVineBusy("ComicVine budget kept for other work (%d left this hour)" % left)
            return self._get_locked(path, params)

    def _get_locked(self, path: str, params: dict) -> dict:
        now = self.clock()
        self._sent = [t for t in self._sent if now - t < 3600]
        if len(self._sent) >= self.per_hour:
            raise ComicVineBusy("ComicVine request budget used up for this hour")
        if self._sent and now - self._sent[-1] < self.gap:
            self.sleep(self.gap - (now - self._sent[-1]))
        self._sent.append(self.clock())
        q = dict(params, api_key=self.api_key, format="json")
        url = "%s/%s/?%s" % (BASE, path, urllib.parse.urlencode(q, safe=":,"))
        try:
            data = self.fetch(url)
        except ComicVineError:
            raise
        except urllib.error.HTTPError as e:
            if e.code in RATE_LIMITED:
                raise ComicVineBusy("ComicVine asked us to slow down (HTTP %d)" % e.code) from None
            raise ComicVineError(self._redact("ComicVine request failed: %s" % e)) from None
        except Exception as e:  # network or JSON trouble
            raise ComicVineError(self._redact("ComicVine request failed: %s" % e)) from None
        if isinstance(data, dict) and data.get("status_code") == RATE_LIMIT_STATUS:
            raise ComicVineBusy("ComicVine rate limit reached")
        if not isinstance(data, dict) or data.get("status_code") != 1:
            err = data.get("error") if isinstance(data, dict) else "unexpected reply"
            raise ComicVineError(self._redact("ComicVine: %s" % err))
        return data

    VOLUME_FIELDS = "id,name,start_year,publisher,count_of_issues,image,deck"
    ISSUE_FIELDS = ("id,name,issue_number,description,cover_date,store_date,person_credits,character_credits,"
                    "team_credits,location_credits,story_arc_credits,site_detail_url,volume,"
                    "concept_credits,object_credits,characters_died_in,first_appearance_characters,"
                    "first_appearance_teams,first_appearance_locations,first_appearance_objects,"
                    "first_appearance_concepts,first_appearance_storyarcs,teams_disbanded_in")

    def issue(self, issue_id: str, priority: str = "filing") -> dict:
        """One issue's full details (credits, characters, arcs…) as ComicVine sends them."""
        data = self._get("issue/4000-%s" % issue_id, {"field_list": self.ISSUE_FIELDS}, priority)
        r = data.get("results") if isinstance(data, dict) else None
        if not isinstance(r, dict):
            raise ComicVineError("ComicVine sent an unexpected reply for issue %s" % issue_id)
        return r

    @staticmethod
    def _volume(r) -> dict:
        pub, img = r.get("publisher") or {}, r.get("image") or {}
        return {"volume_id": str(r["id"]), "name": r.get("name"), "start_year": r.get("start_year"),
                "publisher": pub.get("name"), "issues": int(r.get("count_of_issues") or 0),
                "cover_url": img.get("small_url"), "deck": r.get("deck")}

    def search_volumes(self, name: str, limit: int = 20, priority: str = "user") -> list:
        """Volumes (series) whose name matches, as ComicVine ranks them."""
        data = self._get("search", {"resources": "volume", "query": name, "limit": limit,
                                    "field_list": self.VOLUME_FIELDS}, priority)
        try:
            return [self._volume(r) for r in data.get("results") or []]
        except (KeyError, TypeError, AttributeError, ValueError) as e:
            raise ComicVineError("ComicVine sent an unexpected reply (%s)" % type(e).__name__) from None

    def volume(self, volume_id: str, priority: str = "user") -> dict:
        """One volume (series), with the same keys as a search_volumes result."""
        data = self._get("volume/4050-%s" % volume_id, {"field_list": self.VOLUME_FIELDS}, priority)
        try:
            return self._volume(data["results"])
        except (KeyError, TypeError, AttributeError, ValueError) as e:
            raise ComicVineError("ComicVine sent an unexpected reply (%s)" % type(e).__name__) from None

    def volume_issues(self, volume_id: str, priority: str = "user") -> list:
        """Every issue ComicVine lists for a volume (a series), oldest id first."""
        out, offset = [], 0
        while True:
            data = self._get("issues", {"filter": "volume:%s" % volume_id,
                                        "field_list": "id,issue_number,cover_date,store_date,image,name",
                                        "sort": "id:asc", "limit": PAGE, "offset": offset}, priority)
            try:
                results = data.get("results") or []
                for r in results:
                    img = r.get("image") or {}
                    out.append({"issue_id": str(r["id"]), "number": r.get("issue_number"),
                                "cover_date": r.get("cover_date"), "store_date": r.get("store_date"),
                                "cover_url": img.get("original_url"), "name": r.get("name")})
                total = int(data.get("number_of_total_results") or 0)
            except (KeyError, TypeError, AttributeError, ValueError) as e:
                raise ComicVineError("ComicVine sent an unexpected reply (%s)" % type(e).__name__) from None
            offset += len(results)
            if not results or offset >= total:
                return out
