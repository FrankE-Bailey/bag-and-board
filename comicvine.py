"""A small ComicVine client: a volume's issues, paced to stay well inside ComicVine's limits.

ComicVine allows about 200 requests an hour per type of lookup (resource) and asks for no more than one a second,
so this client keeps any two requests at least `gap` seconds apart and refuses (ComicVineBusy) once `per_hour`
requests to one resource have been made in the last hour. When ComicVine asks us to slow down, every resource pauses
for 10, then 30, then 60 minutes; when it was background work it refused, what a person asks for is still tried, and
waits only once that is refused too. The API key never appears in an error message."""
import html
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import threading

import agent

BASE = "https://comicvine.gamespot.com/api"
PAGE = 100
_LEADING = re.compile(r"^-?\d+(\.\d+)?")
LAST = 10 ** 9  # sort position for issue numbers that aren't numbers
RATE_LIMITED = (420, 429)  # HTTP codes ComicVine uses for "slow down"
RATE_LIMIT_STATUS = 107  # status_code in a ComicVine reply for the same


class ComicVineError(Exception):
    pass


class ComicVineBusy(ComicVineError):
    """This hour's request budget is used up, or ComicVine asked us to slow down; try again later. resume_at is the
    wall-clock time (epoch seconds) when a request may go out again, if known."""

    def __init__(self, message: str, resume_at: "float | None" = None):
        super().__init__(message)
        self.resume_at = resume_at


class ComicVineUnreachable(ComicVineError):
    """The request never got a usable answer (network down, timeout, a reply that isn't JSON): nothing about the
    item asked for, so callers should stop and try again later rather than mark the item failed."""


KEY = re.compile(r"[0-9A-Fa-f]{40}")
_ID = re.compile(r"[0-9]+")  # a ComicVine id; anything else could change a request's path or filter  # a ComicVine API key: 40 hexadecimal characters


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


def _fetch(url: str, timeout: float = 30) -> dict:
    req = agent.request(url, headers={"Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


# Calls left this hour (in the request's own bucket) below which each kind of work stops, so background passes
# always leave room for what a person is doing (spec 0a). "user" stops only when the budget is spent; "explore" is
# a detail a person is waiting on from the Explore pages.
FIELDS_VERSION = 2  # version of the issue fields fetched; a stored row with a lower one is fetched again, last
FLOORS = {"user": 0, "filing": 10, "explore": 20, "releases": 30, "refresh": 40, "import": 60, "bulk": 80}

# One budget per ComicVine resource. A list endpoint shares its detail's bucket ("issues" with "issue").
BUCKETS = ("issue", "volume", "person", "character", "team", "story_arc", "search", "other")
_PLURALS = {"issues": "issue", "volumes": "volume", "people": "person", "characters": "character",
            "teams": "team", "story_arcs": "story_arc"}
BACKOFF = (600, 1800, 3600)  # seconds every bucket pauses after the 1st, 2nd, 3rd+ rate-limit reply in a row
BACKOFF_RESET = 3600  # the step starts over once this long has passed after a pause ended with no new rate limit
LONG_TIMEOUT = 120  # seconds, for person/character details and volume credits: long lists are slow to come back
HOUR = 3600


def bucket(path: str) -> str:
    """The budget a request path spends: its resource ("volume/4050-1" -> "volume", "people" -> "person")."""
    head = path.strip("/").split("/", 1)[0]
    head = _PLURALS.get(head, head)
    return head if head in BUCKETS else "other"


def _hhmm(epoch: float) -> str:
    return time.strftime("%H:%M", time.localtime(epoch))


class ComicVine:
    def __init__(self, api_key: str, fetch=None, clock=time.monotonic, sleep=time.sleep,
                 per_hour: int = 180, gap: float = 1.1, wall=time.time):
        self.api_key = api_key
        self.fetch = fetch or _fetch
        self.clock, self.sleep, self.wall = clock, sleep, wall
        self.per_hour, self.gap = per_hour, gap
        self._sent = {b: [] for b in BUCKETS}  # bucket -> clock times of its requests in the last hour
        self._last = None  # clock time of the last request in any bucket (the gap is global)
        self._until = None  # clock time a rate-limit pause ends; in memory only, so a restart starts at step 0
        self._person_until = None  # the same for a person's requests: set only when ComicVine refused one of those
        self._step = 0  # how many rate-limit replies in a row (capped at len(BACKOFF))
        self._lock = threading.Lock()  # the refresh thread and web requests share one client and its budgets

    def _redact(self, text: str) -> str:
        for k in {self.api_key, urllib.parse.quote(self.api_key)}:
            if k:
                text = text.replace(k, "***")
        return text

    def _prune(self, now: float) -> None:
        for b, ts in self._sent.items():
            self._sent[b] = [t for t in ts if now - t < HOUR]

    def _to_wall(self, at: float) -> float:
        """A clock time as a wall-clock epoch."""
        return self.wall() + (at - self.clock())

    def remaining(self, bucket: "str | None" = None) -> int:
        """Requests left in the current rolling hour for one bucket; with None, the fewest left in any bucket."""
        with self._lock:
            self._prune(self.clock())
            if bucket is None:
                return min(self.per_hour - len(ts) for ts in self._sent.values())
            return self.per_hour - len(self._sent[bucket])

    def budgets(self) -> dict:
        """Every bucket's use this hour and any rate-limit pause, for the status line."""
        with self._lock:
            now = self.clock()
            self._prune(now)
            paused = self._until is not None and now < self._until
            step = self._step
            if step and self._until is not None and now >= self._until + BACKOFF_RESET:
                step = 0  # an hour of quiet after the pause: the next rate limit starts at 10 minutes again
            until = self._to_wall(self._until) if paused else None
            return {"buckets": {b: {"used": len(ts), "left": self.per_hour - len(ts), "per_hour": self.per_hour}
                                for b, ts in self._sent.items()},
                    "paused_until": until, "resume": _hhmm(until) if paused else None, "backoff_step": step}

    def _paused(self) -> ComicVineBusy:
        at = self._to_wall(self._until)
        return ComicVineBusy("ComicVine asked us to slow down; resuming at %s" % _hhmm(at), resume_at=at)

    def _back_off(self, priority: str) -> ComicVineBusy:
        """ComicVine sent a rate-limit reply: pause every bucket, 10, then 30, then 60 minutes. Takes the lock.
        A reply that lands while a pause is already running (another request was in flight) adds no step."""
        with self._lock:
            t = self.clock()
            if self._until is not None and t < self._until:
                if priority == "user":
                    self._person_until = self._until
                return self._paused()
            if self._step and t >= self._until + BACKOFF_RESET:
                self._step = 0
            self._step = min(self._step + 1, len(BACKOFF))
            self._until = t + BACKOFF[self._step - 1]
            if priority == "user":
                self._person_until = self._until
            return self._paused()

    def _get(self, path: str, params: dict, priority: str = "user", timeout: "float | None" = None) -> dict:
        if priority not in FLOORS:
            raise ValueError("unknown ComicVine priority %r" % priority)
        b = bucket(path)
        # The checks, the gap and the stamps happen under the lock, so sends stay `gap` apart and the budgets hold
        # across threads; the fetch itself happens outside it, so one slow reply never holds up other callers.
        with self._lock:
            now = self.clock()
            until = self._person_until if priority == "user" else self._until
            if until is not None and now < until:
                raise self._paused()
            self._prune(now)
            sent = self._sent[b]
            left = self.per_hour - len(sent)
            free_at = self._to_wall((sent[0] if sent else now) + HOUR)  # when the oldest request leaves the hour
            if priority != "user" and left <= FLOORS[priority]:
                raise ComicVineBusy("ComicVine budget kept for other work (%d left this hour)" % left,
                                    resume_at=free_at)
            if left <= 0:
                raise ComicVineBusy("ComicVine request budget used up for this hour", resume_at=free_at)
            if self._last is not None and now - self._last < self.gap:
                self.sleep(self.gap - (now - self._last))
            self._last = self.clock()
            sent.append(self._last)
        # The stamps above are serialized at least `gap` apart; the send itself happens after the lock is released,
        # so two sends may overlap in flight (accepted: Task 2 ruling).
        return self._send(path, params, timeout, priority)

    def _send(self, path: str, params: dict, timeout, priority: str) -> dict:
        q = dict(params, api_key=self.api_key, format="json")
        url = "%s/%s/?%s" % (BASE, path, urllib.parse.urlencode(q, safe=":,"))
        try:
            data = self.fetch(url) if timeout is None else self.fetch(url, timeout=timeout)
        except ComicVineError:
            raise
        except urllib.error.HTTPError as e:
            if e.code in RATE_LIMITED:
                raise self._back_off(priority) from None
            raise ComicVineError(self._redact("ComicVine request failed: %s" % e)) from None
        except Exception as e:  # network or JSON trouble
            raise ComicVineUnreachable(self._redact("ComicVine request failed: %s" % e)) from None
        if isinstance(data, dict) and data.get("status_code") == RATE_LIMIT_STATUS:
            raise self._back_off(priority)
        if not isinstance(data, dict) or data.get("status_code") != 1:
            err = data.get("error") if isinstance(data, dict) else "unexpected reply"
            raise ComicVineError(self._redact("ComicVine: %s" % err))
        return data

    VOLUME_FIELDS = "id,name,start_year,publisher,count_of_issues,image,deck,description"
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
        about = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]*>", " ", str(r.get("description") or "")[:2000]))).strip()[:200]
        return {**({"about": about} if about else {}),  # how its description starts: it may be all that says "trade paperback"
                "volume_id": str(r["id"]), "name": r.get("name"), "start_year": r.get("start_year"),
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

    # A volume's own list names (live check 2026-12-25): not the *_credits of an issue. A volume has no team list,
    # and its objects list repeats its characters, so neither is asked for.
    CREDIT_KEYS = {"person": "people", "character": "characters", "concept": "concepts", "location": "locations"}

    def volume_credits(self, volume_id: str, priority: str = "bulk") -> dict:
        """Who is credited in a volume, by kind: {"person": [{"entity_id", "name", "count"}], "character": [...],
        "location", "concept"}, plus "about": the volume's own {"deck", "description"} (one line, and ComicVine's
        HTML). count is the number of the volume's issues they are in."""
        data = self._get("volume/4050-%s" % volume_id,
                         {"field_list": "id," + ",".join(self.CREDIT_KEYS.values()) + ",deck,description"}, priority,
                         timeout=LONG_TIMEOUT)  # a long-running volume's credit lists are slow to come back
        try:
            r = data["results"]
            if not isinstance(r, dict):
                raise TypeError("results")
            out = {kind: [{"entity_id": str(x["id"]), "name": x.get("name") or "", "count": int(x.get("count") or 0)}
                          for x in r.get(key) or []] for kind, key in self.CREDIT_KEYS.items()}
            out["about"] = {"deck": r.get("deck") or None, "description": r.get("description") or None}
            return out
        except (KeyError, TypeError, AttributeError, ValueError) as e:
            raise ComicVineError("ComicVine sent an unexpected reply (%s)" % type(e).__name__) from None

    ENTITY_RESOURCES = {"person": "person", "character": "character", "team": "team", "story_arc": "arc"}

    @staticmethod
    def _known_count(r) -> "int | None":
        """ComicVine's issue count when it gave a usable one, else None. People, teams and arcs carry only the
        misspelled count_of_isssue_appearances, which is None or 0 (live check 2026-12-24): unknown, not 0."""
        for key in ("count_of_issue_appearances", "count_of_isssue_appearances"):
            n = r.get(key)
            if isinstance(n, (int, str)) and str(n).isdigit() and int(n) > 0:
                return int(n)
        return None

    def search_entities(self, query: str, priority: str = "user") -> list:
        """People, characters and teams whose name matches, as ComicVine ranks them (its /search never answers with
        story arcs: search_arcs finds those). issue_count is None when ComicVine gave no usable count."""
        data = self._get("search", {"resources": "person,character,team", "query": query, "limit": 20,
                                    "field_list": "id,name,count_of_issue_appearances,image,deck,resource_type"},
                         priority)  # resource_type: without it ComicVine may leave out the field we sort on
        try:
            out = []
            for r in data.get("results") or []:
                kind = self.ENTITY_RESOURCES.get(r.get("resource_type"))
                if kind is None:
                    continue
                img = r.get("image") or {}
                out.append({"kind": kind, "entity_id": str(r["id"]), "name": r.get("name"),
                            "issue_count": self._known_count(r),
                            "image_url": img.get("small_url"), "deck": r.get("deck")})
            return out
        except (KeyError, TypeError, AttributeError, ValueError) as e:
            raise ComicVineError("ComicVine sent an unexpected reply (%s)" % type(e).__name__) from None

    _FILTER_BREAKERS = re.compile(r"[,|:]")

    def search_arcs(self, query: str, priority: str = "user") -> list:
        """Story arcs whose name contains the text (story_arcs?filter=name:, 1 request; ComicVine names them with
        their title first, e.g. '"Batman" Knightfall'), in search_entities' shape with kind "arc". Characters that
        would break the filter (, | :) are taken out; with nothing left, nothing is asked."""
        text = " ".join(self._FILTER_BREAKERS.sub("", query or "").split())
        if not text:
            return []
        data = self._get("story_arcs", {"filter": "name:" + text, "limit": 20,
                                        "field_list": "id,name,deck,image,publisher,count_of_isssue_appearances"},
                         priority)
        try:
            out = []
            for r in data.get("results") or []:
                img = r.get("image") or {}
                out.append({"kind": "arc", "entity_id": str(r["id"]), "name": r.get("name"),
                            "issue_count": self._known_count(r), "image_url": img.get("small_url"),
                            "deck": r.get("deck")})
            return out
        except (KeyError, TypeError, AttributeError, ValueError) as e:
            raise ComicVineError("ComicVine sent an unexpected reply (%s)" % type(e).__name__) from None

    ENTITY_PATHS = {"person": "person/4040-", "character": "character/4005-", "team": "team/4060-"}
    # The field names differ per resource (live check 2026-12-24): a person's issues are `issues`, a character's
    # and a team's `issue_credits`; only characters carry a usable count_of_issue_appearances.
    _CHAR_FIELDS = ("id,name,site_detail_url,image,count_of_issue_appearances,issue_credits,volume_credits,"
                    "story_arc_credits,first_appeared_in_issue,date_last_updated")
    ENTITY_FIELDS = {"person": "id,name,site_detail_url,image,issues,volume_credits,story_arc_credits,date_last_updated",
                     "character": _CHAR_FIELDS, "team": _CHAR_FIELDS}
    ENTITY_ISSUES = {"person": ("issues", "issue_credits"), "character": ("issue_credits", "issues"),
                     "team": ("issue_credits", "issues")}

    @classmethod
    def _issue_count(cls, r, ids) -> int:
        """ComicVine's count when usable, else the length of the list it sent (each id once), so an unknown count
        never makes a list look cut short."""
        n = cls._known_count(r)
        return n if n is not None else len(dict.fromkeys(ids))

    def entity(self, kind: str, entity_id: str, priority: str = "user") -> dict:
        """One person, character or team: who they are and the ids of every issue they appear in. volume_credits is
        asked for but not kept: the volume pass is the source for series."""
        if kind not in self.ENTITY_PATHS:
            raise ValueError("unknown ComicVine entity kind %r" % kind)
        if not _ID.fullmatch(str(entity_id)):
            raise ValueError("not a ComicVine id: %r" % (entity_id,))
        timeout = LONG_TIMEOUT if kind in ("person", "character") else None  # long credit lists are slow
        data = self._get(self.ENTITY_PATHS[kind] + str(entity_id), {"field_list": self.ENTITY_FIELDS[kind]}, priority,
                         timeout=timeout)
        try:
            r = data["results"]
            if not isinstance(r, dict):
                raise TypeError("results")
            img, first = r.get("image") or {}, r.get("first_appeared_in_issue") or {}
            key, other = self.ENTITY_ISSUES[kind]
            ids = [str(x["id"]) for x in (r.get(key) if r.get(key) is not None else r.get(other)) or []]
            return {"kind": kind, "entity_id": str(entity_id), "name": r.get("name"),
                    "site_url": r.get("site_detail_url"), "image_url": img.get("small_url"),
                    "issue_count": self._issue_count(r, ids), "issue_ids": ids,
                    "arcs": [{"entity_id": str(x["id"]), "name": x.get("name")}
                             for x in r.get("story_arc_credits") or []],
                    "first_issue_id": str(first["id"]) if first.get("id") is not None else None,
                    "date_last_updated": r.get("date_last_updated")}
        except (KeyError, TypeError, AttributeError, ValueError) as e:
            raise ComicVineError("ComicVine sent an unexpected reply (%s)" % type(e).__name__) from None

    def story_arc(self, arc_id: str, priority: str = "user") -> dict:
        """One story arc: its name and the ids of its issues, in ComicVine's (curated reading) order. ComicVine
        gives an arc no usable count, so the count is the list's length unless it does."""
        if not _ID.fullmatch(str(arc_id)):
            raise ValueError("not a ComicVine id: %r" % (arc_id,))
        data = self._get("story_arc/4045-" + str(arc_id),
                         {"field_list": "id,name,deck,publisher,count_of_issue_appearances,issues"}, priority)
        try:
            r = data["results"]
            if not isinstance(r, dict):
                raise TypeError("results")
            ids = [str(x["id"]) for x in r.get("issues") or []]
            return {"arc_id": str(arc_id), "name": r.get("name"), "deck": r.get("deck"),
                    "publisher": (r.get("publisher") or {}).get("name"),
                    "issue_count": self._issue_count(r, ids), "issue_ids": ids}
        except (KeyError, TypeError, AttributeError, ValueError) as e:
            raise ComicVineError("ComicVine sent an unexpected reply (%s)" % type(e).__name__) from None

    def issues_by_ids(self, ids: list, priority: str = "user") -> list:
        """Short records (series, number, date) for the given issue ids, fetched 100 at a time. Repeated ids are
        asked for once; ids that aren't all digits are skipped, so they can't change the filter."""
        ids = [x for x in dict.fromkeys(str(i) for i in ids) if _ID.fullmatch(x)]
        out = []
        for i in range(0, len(ids), PAGE):
            data = self._get("issues", {"filter": "id:" + "|".join(ids[i:i + PAGE]),
                                        "field_list": "id,volume,issue_number,cover_date,name", "limit": PAGE},
                             priority)
            try:
                for r in data.get("results") or []:
                    vol = r.get("volume") or {}
                    out.append({"issue_id": str(r["id"]),
                                "volume_id": str(vol["id"]) if vol.get("id") is not None else None,
                                "volume_name": vol.get("name"), "number": r.get("issue_number"),
                                "int_number": int_number(r.get("issue_number")), "cover_date": r.get("cover_date"),
                                "name": r.get("name")})
            except (KeyError, TypeError, AttributeError, ValueError) as e:
                raise ComicVineError("ComicVine sent an unexpected reply (%s)" % type(e).__name__) from None
        return out

    FIRSTS_PATHS = {"character": "characters", "team": "teams", "arc": "story_arcs"}

    def first_appearances(self, kind: str, ids: list, priority: str = "user") -> list:
        """Where each character, team or story arc first appeared: [{kind, entity_id, name, first_issue_id}],
        asked 100 at a time (an issue's own first-appearance fields are always empty on ComicVine, so this comes
        from the entities). An id ComicVine doesn't answer for is left out; repeated or non-numeric ids are not
        asked for."""
        if kind not in self.FIRSTS_PATHS:
            raise ValueError("no first appearances for kind %r" % (kind,))
        ids = [x for x in dict.fromkeys(str(i) for i in ids) if _ID.fullmatch(x)]
        out = []
        for i in range(0, len(ids), PAGE):
            data = self._get(self.FIRSTS_PATHS[kind], {"filter": "id:" + "|".join(ids[i:i + PAGE]),
                                                       "field_list": "id,name,first_appeared_in_issue", "limit": PAGE},
                             priority)
            try:
                for r in data.get("results") or []:
                    first = r.get("first_appeared_in_issue") or {}
                    out.append({"kind": kind, "entity_id": str(r["id"]), "name": r.get("name"),
                                "first_issue_id": str(first["id"]) if first.get("id") is not None else None})
            except (KeyError, TypeError, AttributeError, ValueError) as e:
                raise ComicVineError("ComicVine sent an unexpected reply (%s)" % type(e).__name__) from None
        return out

    WEEK_FIELDS = "id,issue_number,name,cover_date,store_date,image,volume"

    def week_issues(self, mon: str, sun: str, priority: str = "releases", max_pages: int = 5) -> tuple:
        """Issues whose store date falls in [mon, sun], as (issues, truncated): at most max_pages pages; truncated
        says ComicVine had more. An issue with no volume is left out."""
        out, offset, total = [], 0, 0
        for _ in range(max_pages):
            data = self._get("issues", {"filter": "store_date:%s|%s" % (mon, sun), "field_list": self.WEEK_FIELDS,
                                        "sort": "store_date:asc", "limit": PAGE, "offset": offset}, priority)
            try:
                results = data.get("results") or []
                for r in results:
                    vol = r.get("volume") or {}
                    if vol.get("id") is None:
                        continue
                    img = r.get("image") or {}
                    out.append({"issue_id": str(r["id"]), "number": r.get("issue_number"), "name": r.get("name"),
                                "cover_date": r.get("cover_date"), "store_date": r.get("store_date"),
                                "cover_url": img.get("original_url"), "volume_id": str(vol["id"]),
                                "volume_name": vol.get("name")})
                total = int(data.get("number_of_total_results") or 0)
            except (KeyError, TypeError, AttributeError, ValueError) as e:
                raise ComicVineError("ComicVine sent an unexpected reply (%s)" % type(e).__name__) from None
            offset += len(results)
            if not results or offset >= total:
                return out, False
        return out, offset < total

    def volumes_by_ids(self, ids: list, priority: str = "releases") -> list:
        """Volumes by id, PAGE ids a request, each in search_volumes' shape."""
        out = []
        for i in range(0, len(ids), PAGE):
            data = self._get("volumes", {"filter": "id:" + "|".join(ids[i:i + PAGE]), "field_list": self.VOLUME_FIELDS,
                                         "limit": PAGE}, priority)
            try:
                out.extend(self._volume(r) for r in data.get("results") or [])
            except (KeyError, TypeError, AttributeError, ValueError) as e:
                raise ComicVineError("ComicVine sent an unexpected reply (%s)" % type(e).__name__) from None
        return out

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
