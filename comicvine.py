"""A small ComicVine client: a volume's issues, paced to stay well inside ComicVine's limits.

ComicVine allows about 200 requests an hour per type of lookup and asks for no more than one a second, so this
client keeps requests at least `gap` seconds apart and refuses (ComicVineBusy) once `per_hour` requests have been
made in the last hour. The API key never appears in an error message."""
import json
import re
import time
import urllib.parse
import urllib.request

BASE = "https://comicvine.gamespot.com/api"
USER_AGENT = "mylar-airdcpp/1.0"
PAGE = 100
_LEADING = re.compile(r"^-?\d+(\.\d+)?")


class ComicVineError(Exception):
    pass


class ComicVineBusy(ComicVineError):
    """This hour's request budget is used up; try again later."""


def int_number(number) -> int:
    """A sortable number for an issue number, like Mylar's Int_IssueNumber: "12.5" -> 12500. Unusual numbers
    ("AU", None) sort after everything else."""
    s = str(number).strip() if number is not None else ""
    if s == "1/2":
        return 500
    m = _LEADING.match(s)
    return round(float(m.group(0)) * 1000) if m else 10 ** 9


def _fetch(url: str) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


class ComicVine:
    def __init__(self, api_key: str, fetch=None, clock=time.monotonic, sleep=time.sleep,
                 per_hour: int = 180, gap: float = 1.1):
        self.api_key = api_key
        self.fetch = fetch or _fetch
        self.clock, self.sleep = clock, sleep
        self.per_hour, self.gap = per_hour, gap
        self._sent = []  # clock times of requests in the last hour

    def _redact(self, text: str) -> str:
        for k in {self.api_key, urllib.parse.quote(self.api_key)}:
            if k:
                text = text.replace(k, "***")
        return text

    def _get(self, path: str, params: dict) -> dict:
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
        except Exception as e:  # network, HTTP or JSON trouble
            raise ComicVineError(self._redact("ComicVine request failed: %s" % e)) from None
        if not isinstance(data, dict) or data.get("status_code") != 1:
            err = data.get("error") if isinstance(data, dict) else "unexpected reply"
            raise ComicVineError(self._redact("ComicVine: %s" % err))
        return data

    def volume_issues(self, volume_id: str) -> list:
        """Every issue ComicVine lists for a volume (a series), oldest id first."""
        out, offset = [], 0
        while True:
            data = self._get("issues", {"filter": "volume:%s" % volume_id,
                                        "field_list": "id,issue_number,cover_date,store_date,image,name",
                                        "sort": "id:asc", "limit": PAGE, "offset": offset})
            results = data.get("results") or []
            for r in results:
                img = r.get("image") or {}
                out.append({"issue_id": str(r["id"]), "number": r.get("issue_number"),
                            "cover_date": r.get("cover_date"), "store_date": r.get("store_date"),
                            "cover_url": img.get("original_url"), "name": r.get("name")})
            offset += len(results)
            if not results or offset >= int(data.get("number_of_total_results") or 0):
                return out
