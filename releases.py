"""Weekly releases: ComicVine's list of a week's new issues, the pull list it feeds, and the Releases page's view.

A week runs Monday to Sunday and is known by its Monday ("2026-12-21"). This week and next are fetched once a day
at the "releases" priority; the page fetches a week older than a day when it opens it.
"""
import datetime
import logging
import threading
import time

import comicvine
import trades
from catalogue import CatalogueError

log = logging.getLogger(__name__)

DAILY = 86400.0  # how often this week and next are fetched
STALE = 86400.0  # a cached week older than this is fetched again when the page opens it
FIRST_AFTER = 600.0  # the first scheduled fetch waits this long after start
UNKNOWN = "Unknown publisher"


def _day(s: str) -> datetime.date:
    return datetime.date.fromisoformat(s)


def week_of(day: str) -> str:
    """The Monday of the week holding day."""
    d = _day(day)
    return (d - datetime.timedelta(days=d.weekday())).isoformat()


def week_end(mon: str) -> str:
    return (_day(mon) + datetime.timedelta(days=6)).isoformat()


def _groups(items, key):
    """[{"publisher", "items"}], publishers A-Z, the unknown ones last."""
    by = {}
    for i in items:
        by.setdefault(key(i) or UNKNOWN, []).append(i)
    names = sorted((p for p in by if p != UNKNOWN), key=str.lower) + ([UNKNOWN] if UNKNOWN in by else [])
    return [{"publisher": p, "items": by[p]} for p in names]


class Releases:
    def __init__(self, cat, cv, feed, annuals_on: bool, clock=time.time,
                 today=lambda: datetime.date.today().isoformat()):
        self.cat, self.cv, self.feed, self.annuals_on = cat, cv, feed, annuals_on
        self.clock, self.today = clock, today
        self._started = clock()
        self._last_tick = None  # when the last scheduled fetch ran; in memory, so a restart fetches again
        self._said = None  # the last error said in the feed, so each is said once
        self._threads = {}  # week -> its running fetch
        self._lock = threading.Lock()

    # ---------- fetching ----------

    def fetch(self, mon: str, priority: str = "releases") -> None:
        """Fetch one week from ComicVine, cache it and the publishers of its new series, and add the catalogue's
        series' issues in it (the pull list). Raises ComicVine errors to the caller."""
        now = self.clock()
        issues, truncated = self.cv.week_issues(mon, week_end(mon), priority)
        self.cat.save_week(mon, issues, truncated, now)
        mine = self.cat.catalogue_volume_ids()
        others = sorted({i["volume_id"] for i in issues if i["volume_id"] not in mine})
        known = self.cat.volumes_cached(others)
        ask = [v for v in others if v not in known]
        if ask:
            self.cat.save_volumes(self.cv.volumes_by_ids(ask, priority), now)
        by_volume = {}
        for i in issues:
            if i["volume_id"] in mine:
                by_volume.setdefault(i["volume_id"], []).append(i)
        for cid, its in by_volume.items():
            added = self.cat.add_cv_issues(cid, its, now, mark_refreshed=False)
            if added:
                self.feed.add("catalogue", "Pull list: %d new issue%s for %s"
                              % (added, "" if added == 1 else "s", self.cat.series_label(cid)))

    def _say(self, msg: str):
        if msg != self._said:
            self._said = msg
            self.feed.add("catalogue", "Releases: %s" % msg, level="error")

    def _run(self, mon: str, priority: str) -> bool:
        """fetch(), with errors said once. False when ComicVine was busy or failed."""
        try:
            self.fetch(mon, priority)
        except comicvine.ComicVineBusy:
            return False
        except (comicvine.ComicVineError, CatalogueError) as e:
            self._say(str(e))
            return False
        except Exception as e:  # noqa: BLE001 - one bad week never stops the thread
            log.exception("releases fetch failed")
            self._say("%s: %s" % (type(e).__name__, e))
            return False
        self._said = None
        return True

    def start_fetch(self, mon: str, priority: str) -> bool:
        """Fetch a week on a thread. False when that week is already being fetched."""
        with self._lock:
            t = self._threads.get(mon)
            if t is not None and t.is_alive():
                return False
            t = threading.Thread(target=self._run, args=(mon, priority), daemon=True, name="releases-" + mon)
            self._threads[mon] = t
            t.start()
            return True

    def fetching(self, mon: str) -> bool:
        with self._lock:
            t = self._threads.get(mon)
            return t is not None and t.is_alive()

    def tick(self) -> None:
        """Once a day (the first time FIRST_AFTER after start), fetch this week and next."""
        now = self.clock()
        if not comicvine.ready(self.cv):
            return
        if self._last_tick is None:
            if now - self._started < FIRST_AFTER:
                return
        elif now - self._last_tick < DAILY:
            return
        self._last_tick = now
        mon = week_of(self.today())
        for week in (mon, (_day(mon) + datetime.timedelta(days=7)).isoformat()):
            if self.fetching(week):
                continue
            if not self._run(week, "releases"):
                return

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
        w = self.cat.week_cached(mon)
        return w is None or self.clock() - w["fetched_at"] >= STALE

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
        if w is not None:
            mine = self.cat.catalogue_volume_ids()
            items = [i for i in w["issues"] if i.get("volume_id") not in mine]
            vols = self.cat.volumes_cached(sorted({i["volume_id"] for i in items}))
            for i in items:
                v = vols.get(i["volume_id"]) or {}
                pub = v.get("publisher")
                if pub and pub.strip().lower() in off:
                    continue
                name = v.get("name") or i.get("volume_name")
                volume = dict(volume_id=i["volume_id"], name=name, start_year=v.get("start_year"), publisher=pub,
                              issues=v.get("issues"), cover_url=v.get("cover_url"), deck=v.get("deck"),
                              format=trades.guess_format(name, v.get("deck"), v.get("issues")))
                new.append(dict(i, volume=volume))
            new.sort(key=lambda i: ((i["volume"]["name"] or "").lower(), comicvine.int_number(i.get("number"))))
        return {"week": mon, "end": sun, "this_week": week_of(self.today()),
                "yours": _groups(yours, lambda i: i.get("publisher")),
                "new": _groups(new, lambda i: i["volume"]["publisher"]),
                "truncated": bool(w and w["truncated"]), "fetched_at": w["fetched_at"] if w else None,
                "fetching": self.fetching(mon), "hidden": hidden}
