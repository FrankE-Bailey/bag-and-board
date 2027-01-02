"""Weekly releases: ComicVine's list of a week's new issues, the pull list it feeds, and the Releases page's view.

A week runs Monday to Sunday and is known by its Monday ("2026-12-21"). This week and next are fetched once a day
at the "releases" priority; the page fetches a week older than a day when it opens it.

ComicVine lists an issue about the day it comes out. With the releases_talkhard setting on, TalkHard's list (talkhard.py)
of this week and next fills in what ComicVine doesn't have yet; each of those gives way to ComicVine's own once it's there.
Their covers come from earlycovers.py.
"""
import datetime
import logging
import re
import threading
import time

import comicvine
import coming
import store
import talkhard
import trades
from catalogue import CatalogueError
from matcher import normalise_issue, normalise_series

log = logging.getLogger(__name__)

DAILY = 86400.0  # how often this week and next are fetched
STALE = 86400.0  # a cached week older than this is fetched again when the page opens it
FIRST_AFTER = 600.0  # the first scheduled fetch waits this long after start
RETRY = 1800.0  # a scheduled fetch that was busy or failed is tried again this soon, not a day later
FAIL_WAIT = 600.0  # after a failed fetch, opening the page doesn't start another one for this long
EARLY_RETRY = 3600.0  # after TalkHard fails it's left alone this long
UNKNOWN = "Unknown publisher"
_COMPANY = re.compile(r"\s+(comics|publishing|entertainment|media|press)$")


def _day(s: str) -> datetime.date:
    return datetime.date.fromisoformat(s)


def week_of(day: str) -> str:
    """The Monday of the week holding day."""
    d = _day(day)
    return (d - datetime.timedelta(days=d.weekday())).isoformat()


def week_end(mon: str) -> str:
    return (_day(mon) + datetime.timedelta(days=6)).isoformat()


def _next(mon: str) -> str:
    return (_day(mon) + datetime.timedelta(days=7)).isoformat()


def _groups(items, key):
    """[{"publisher", "items"}], publishers A-Z, the unknown ones last."""
    by = {}
    for i in items:
        by.setdefault(key(i) or UNKNOWN, []).append(i)
    names = sorted((p for p in by if p != UNKNOWN), key=str.lower) + ([UNKNOWN] if UNKNOWN in by else [])
    return [{"publisher": p, "items": by[p]} for p in names]


def _publisher(name, known: dict):
    """TalkHard's publisher in ComicVine's words ("Image Comics" is "Image"); its "Other" is nobody's name."""
    if not name or name.lower() == "other":
        return None
    low = name.lower()
    return known.get(low) or known.get(_COMPANY.sub("", low)) or name


def _known_publishers(names: list) -> dict:
    out = {n.lower(): n for n in reversed(names)}
    for n in names:
        out.setdefault(_COMPANY.sub("", n.lower()), n)
    return out


class Releases:
    def __init__(self, cat, cv, feed, annuals_on: bool, clock=time.time,
                 today=lambda: datetime.date.today().isoformat()):
        self.cat, self.cv, self.feed, self.annuals_on = cat, cv, feed, annuals_on
        self.clock, self.today = clock, today
        self.early = talkhard.TalkHard()
        self.covers = None  # earlycovers.EarlyCovers, once the app has set it
        self._early_failed = None  # (message, when) of TalkHard's last failure, until it answers
        self._next_tick = clock() + FIRST_AFTER  # in memory, so a restart fetches again
        self._said = None  # the last error said in the feed, so each is said once
        self._failed = {}  # week -> (message, when) of its last failed fetch, until one succeeds
        self._threads = {}  # week -> the thread fetching it (a page fetch's own, or the tick thread)
        self._lock = threading.Lock()

    # ---------- fetching ----------

    def fetch(self, mon: str, priority: str = "releases") -> None:
        """Fetch one week from ComicVine, cache it and the publishers of its new series, and add the catalogue's
        series' issues in it (the pull list). Raises ComicVine errors to the caller."""
        now = self.clock()
        early = self._fetch_early(mon)
        issues, truncated = self.cv.week_issues(mon, week_end(mon), priority)
        mine = self.cat.catalogue_volume_ids()
        this = week_of(self.today())
        if mon in (this, _next(this)):  # the pull list first: a failed publisher lookup never holds it up
            self._pull(issues, mine, now)
        others = sorted({i["volume_id"] for i in issues + early if i["volume_id"] and i["volume_id"] not in mine})
        known = self.cat.volumes_cached(others)
        ask = [v for v in others if v not in known]
        if ask:
            self.cat.save_volumes(self.cv.volumes_by_ids(ask, priority), now)
        self.cat.save_week(mon, issues, truncated, now)  # last: a week is fresh only when all of it worked
        if self._covers_due(mon):  # an extra: whatever goes wrong here, the week itself is done
            try:
                self.covers.fetch(mon, (this, _next(this)))
            except Exception:  # noqa: BLE001
                log.exception("fetching early covers failed")

    def early_on(self) -> bool:
        return bool(self.cat.settings_get("releases_talkhard", False))

    def _early_due(self, mon: str) -> bool:
        """TalkHard is asked for this week and next, once a day each, and left alone a while after it fails."""
        this = week_of(self.today())
        if not self.early_on() or mon not in (this, _next(this)):
            return False
        with self._lock:
            failed = self._early_failed
        if failed is not None and self.clock() - failed[1] < EARLY_RETRY:
            return False
        w = self.cat.early_week(mon)
        return w is None or self.clock() - w["fetched_at"] >= STALE

    def _covers_due(self, mon: str) -> bool:
        """This week or next has a comic only TalkHard lists, and someone may be asked for its cover."""
        this = week_of(self.today())
        if self.covers is None or not self.early_on() or mon not in (this, _next(this)) or not self.covers.due(mon):
            return False
        w = self.cat.week_cached(mon)
        return any(self._early_only(mon, w["issues"] if w is not None else [], self.cat.catalogue_volume_ids()))

    def _fetch_early(self, mon: str) -> list:
        """TalkHard's list of the week, fetched when due. Its failure is kept for the page and never holds up
        ComicVine's list; the last list it gave stays."""
        if self._early_due(mon):
            failed = None
            try:
                self.cat.save_early_week(mon, self.early.week(mon), self.clock())
            except talkhard.TalkHardError as e:
                log.warning("%s", e)
                failed = (str(e), self.clock())
            with self._lock:
                self._early_failed = failed
        w = self.cat.early_week(mon) if self.early_on() else None
        return w["issues"] if w else []

    def _pull(self, issues, mine, now):
        by_volume = {}
        for i in issues:
            if i["volume_id"] in mine:
                by_volume.setdefault(i["volume_id"], []).append(i)
        for cid, its in by_volume.items():
            added = self.cat.add_cv_issues(cid, its, now, mark_refreshed=False)
            if added:
                self.feed.add("catalogue", "Pull list: %d new issue%s for %s"
                              % (added, "" if added == 1 else "s", self.cat.series_label(cid)), event="new_issues")

    def _say(self, msg: str):
        with self._lock:
            if msg == self._said:
                return
            self._said = msg
        self.feed.add("catalogue", "Releases: %s" % msg, level="error")

    def _run(self, mon: str, priority: str) -> bool:
        """fetch(), with errors said once and kept for the page. False when ComicVine was busy or failed."""
        msg = None
        try:
            self.fetch(mon, priority)
        except comicvine.ComicVineBusy as e:
            msg = str(e)
        except (comicvine.ComicVineError, CatalogueError) as e:
            msg = str(e)
            self._say(msg)
        except Exception as e:  # noqa: BLE001 - one bad week never stops the thread
            log.exception("releases fetch failed")
            msg = "%s: %s" % (type(e).__name__, e)
            self._say(msg)
        with self._lock:
            if msg is None:
                self._failed.pop(mon, None)
                self._said = None
            else:
                self._failed[mon] = (msg, self.clock())
        return msg is None

    def _claim(self, mon: str, thread) -> bool:
        """Under the lock: make thread the one fetching mon, unless another is already at it."""
        t = self._threads.get(mon)
        if t is not None and t is not thread and t.is_alive():
            return False
        self._threads[mon] = thread
        return True

    def _owned_run(self, mon: str, priority: str) -> bool:
        """_run on this thread, as the week's one fetch; False straight away when another has it."""
        me = threading.current_thread()
        with self._lock:
            if not self._claim(mon, me):
                return False
        try:
            return self._run(mon, priority)
        finally:
            with self._lock:
                if self._threads.get(mon) is me:
                    del self._threads[mon]

    def start_fetch(self, mon: str, priority: str) -> bool:
        """Fetch a week on a thread. False when that week is already being fetched."""
        with self._lock:
            t = threading.Thread(target=self._owned_run, args=(mon, priority), daemon=True, name="releases-" + mon)
            if not self._claim(mon, t):
                return False
            t.start()
            return True

    def fetching(self, mon: str) -> bool:
        with self._lock:
            t = self._threads.get(mon)
            return t is not None and t.is_alive()

    def tick(self) -> None:
        """Once a day (the first time FIRST_AFTER after start), fetch this week and next; when either is busy or
        fails, try again RETRY later rather than a day later."""
        now = self.clock()
        if not comicvine.ready(self.cv) or now < self._next_tick:
            return
        mon = week_of(self.today())
        ok = True
        for week in (mon, _next(mon)):
            if self.fetching(week):
                continue  # a page fetch has it
            if not self._owned_run(week, "releases"):
                ok = False
                break
        self._next_tick = now + (DAILY if ok else RETRY)

    def start(self) -> None:
        def loop():
            while True:
                try:
                    self.tick()
                except Exception:  # noqa: BLE001 - keep ticking whatever one round hit
                    log.exception("releases round failed")
                time.sleep(60)
        threading.Thread(target=loop, daemon=True, name="releases").start()

    # ---------- the page ----------

    def stale(self, mon: str) -> bool:
        """Due a fetch when the page opens: never fetched or a day old, and not just failed."""
        with self._lock:
            failed = self._failed.get(mon)
        if failed is not None and self.clock() - failed[1] < FAIL_WAIT:
            return False
        w = self.cat.week_cached(mon)
        return w is None or self.clock() - w["fetched_at"] >= STALE or self._early_due(mon) \
            or self._covers_due(mon)

    def _early_only(self, mon: str, listed: list, mine: set) -> tuple:
        """(for your series, for the others): what TalkHard lists for the week and neither ComicVine's list nor the
        catalogue has. An issue is the same one by its ComicVine id, or by its number and its series' id or name."""
        w = self.cat.early_week(mon) if self.early_on() else None
        if w is None:
            return [], []
        ids, seen = set(), set()

        def keys(i):
            n = normalise_issue(str(i.get("number") or ""))
            out = {("name", normalise_series(i.get("volume_name") or ""), n)}
            if i.get("volume_id"):
                out.add(("id", i["volume_id"], n))
            return out
        for i in listed:
            ids.add(i["issue_id"])
            seen |= keys(i)
        own = self.cat.series_numbers(sorted({i["volume_id"] for i in w["issues"] if i["volume_id"] in mine}))
        yours, others = [], []
        for i in w["issues"]:
            k = keys(i)
            if i["issue_id"] in ids or k & seen:
                continue
            seen |= k
            s = own.get(i["volume_id"])
            if s is None:
                others.append(i)
            elif not s["paused"] and normalise_issue(i["number"]) not in {normalise_issue(n) for n in s["numbers"]}:
                yours.append(dict(comic_id=i["volume_id"], series=s["name"], publisher=s["publisher"], issue_id=None,
                                  annual=0, number=i["number"], date=i["store_date"], cover_url=None,
                                  status="Announced"))
        return yours, others

    def coming(self) -> dict:
        """Coming up: the next issue of each of your series, on its listed day or a guessed one. Asks nobody anything."""
        today = self.today()
        return store.remembered(getattr(self.cat, "path", None), ("coming", today), lambda: self._coming(today))

    def _coming(self, today: str) -> dict:
        this = week_of(today)
        mine = self.cat.catalogue_volume_ids()
        announced = []
        for mon in (this, _next(this)):
            w = self.cat.week_cached(mon)
            announced += self._early_only(mon, w["issues"] if w is not None else [], mine)[0]
        return {"today": today, "this_week": this, "items": coming.rows(self.cat.release_days(), today, announced)}

    def hidden(self) -> list:
        h = self.cat.settings_get("releases_hidden_publishers", [])
        return [str(p) for p in h] if isinstance(h, list) else []

    def view(self, mon: str) -> dict:
        sun = week_end(mon)
        yours = self.cat.week_issues(mon, sun, self.today(), self.annuals_on)
        w = self.cat.week_cached(mon)
        hidden = self.hidden()
        off = {p.strip().lower() for p in hidden}
        new = []
        mine = self.cat.catalogue_volume_ids()
        listed = w["issues"] if w is not None else []
        early_yours, early = self._early_only(mon, listed, mine)
        if self.covers is not None and (early_yours or early):
            find = self.covers.find(mon)
            early_yours = [dict(i, early_cover=find(i["series"], i["number"])) for i in early_yours]
            early = [dict(i, early_cover=find(i["volume_name"], i["number"])) for i in early]
        if early_yours:
            yours = sorted(yours + early_yours, key=lambda i: (
                (i["series"] or "").lower(), i["annual"], comicvine.int_number(i["number"]) or 0))
        items = [i for i in listed if i.get("volume_id") not in mine]
        if items or early:
            known = _known_publishers(self.cat.publisher_names()) if early else {}
            items += [dict(i, early=True, name=None, cover_date=None, cover_url=None,
                           publisher=_publisher(i["publisher"], known)) for i in early]
            vols = self.cat.volumes_cached(sorted({i["volume_id"] for i in items if i["volume_id"]}))
            for i in items:
                v = vols.get(i["volume_id"]) or {}
                pub = v.get("publisher") or i.get("publisher")
                if pub and pub.strip().lower() in off:
                    continue
                name = v.get("name") or i.get("volume_name")
                volume = dict(volume_id=i["volume_id"], name=name, start_year=v.get("start_year") or i.get("start_year"),
                              publisher=pub,
                              issues=v.get("issues"), cover_url=v.get("cover_url"), deck=v.get("deck"),
                              format=trades.guess_format(name, v.get("deck"), v.get("issues")))
                new.append(dict(i, volume=volume))
            new.sort(key=lambda i: ((i["volume"]["name"] or "").lower(), comicvine.int_number(i.get("number"))))
        return {"week": mon, "end": sun, "this_week": week_of(self.today()),
                "yours": _groups(yours, lambda i: i.get("publisher")),
                "new": _groups(new, lambda i: i["volume"]["publisher"]),
                "truncated": bool(w and w["truncated"]), "fetched_at": w["fetched_at"] if w else None,
                "fetching": self.fetching(mon), "hidden": hidden, "error": self._error(mon),
                "early": self.early_on(), "early_error": self._early_error()}

    def _early_error(self):
        with self._lock:
            return self._early_failed[0] if self._early_failed and self.early_on() else None

    def _error(self, mon: str):
        with self._lock:
            f = self._failed.get(mon)
        return f[0] if f else None
