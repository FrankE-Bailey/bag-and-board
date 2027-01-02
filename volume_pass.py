"""The volume pass: for every series in the library, ComicVine's credits for its volume (who wrote, drew and
appears in it), fetched slowly in the background at "bulk" priority. It is off until switched on, remembers what it
has fetched in the database (so a restart carries on), retries a failed volume after a day and fetches a volume
again after a month (still publishing) or a year (ended)."""
import logging
import re
import threading
import time
from datetime import date

import comicvine
import store

log = logging.getLogger("mylar-airdcpp")

CONTINUING_EVERY = 30 * 86400
ENDED_EVERY = 365 * 86400
RETRY_FAILED = 86400
UNREACHABLE_TRIES = 3  # a volume unreachable this many passes in a row is recorded failed, so the pass moves on
VOLUME_EVERY = 300  # seconds between passes
_VOLUME_ID = re.compile(r"\d{1,12}")


class VolumePass:
    SETTING = "volume_pass"

    def __init__(self, cat, cv, cvdb, clock=time.time, today=lambda: date.today().isoformat()):
        self.cat, self.cv, self.cvdb, self.clock, self.today = cat, cv, cvdb, clock, today
        self._wait_until = 0.0  # ComicVine's resume time after a Busy; in memory only
        self._unreachable = {}  # volume id -> Unreachable results in a row; in memory only

    def running(self) -> bool:
        return bool(self.cat.settings_get(self.SETTING, False))

    def set_running(self, on: bool) -> None:
        self.cat.settings_set(self.SETTING, bool(on))

    def _split(self):
        return [(i, n) for i, n in self.cvdb.library_series() if _VOLUME_ID.fullmatch(i)]

    def no_volume_id(self) -> list:
        """Series whose id isn't a ComicVine volume id, so they can't be looked up."""
        return [{"comic_id": i, "name": n} for i, n in self.cvdb.library_series() if not _VOLUME_ID.fullmatch(i)]

    def due(self, now: float) -> list:
        """Volume ids to fetch: never fetched (by id), then failed ones a day on, then stale ones (oldest first)."""
        fetched = self.cvdb.volume_fetches()
        about = self.cvdb.volumes_with_about()
        ongoing = self.cat.ongoing_series(self.today())
        never, failed, no_about, stale = [], [], [], []
        for cid, _ in self._split():
            at, err = fetched.get(cid, (None, None))
            if at is None:
                never.append(cid)
            elif err:
                if now - at >= RETRY_FAILED:
                    failed.append((at, cid))
            elif cid not in about:  # fetched before descriptions were asked for
                no_about.append((at, cid))
            elif now - at >= (CONTINUING_EVERY if cid in ongoing else ENDED_EVERY):
                stale.append((at, cid))
        never.sort(key=int)
        return never + [c for _, c in sorted(failed)] + [c for _, c in sorted(no_about)] + [c for _, c in sorted(stale)]

    def run_pass(self, limit: int = 200) -> int:
        """Fetch up to limit due volumes; returns how many were fetched. Stops when ComicVine is busy."""
        if not self.running() or not comicvine.ready(self.cv) or self.clock() < self._wait_until:
            return 0
        done = 0
        for vid in self.due(self.clock())[:limit]:
            if not self.running():  # Stop was pressed mid-batch
                break
            try:
                credits = self.cv.volume_credits(vid, priority="bulk")
                self.cvdb.save_volume_credits(vid, credits, self.clock())
            except comicvine.ComicVineBusy as e:
                self._wait_until = e.resume_at or 0.0
                break
            except comicvine.ComicVineUnreachable as e:
                tries = self._unreachable.get(vid, 0) + 1
                if tries < UNREACHABLE_TRIES:
                    self._unreachable[vid] = tries
                    log.warning("Volume pass stopped, ComicVine unreachable: %s", e)  # maybe not this volume's fault
                    break
                self._unreachable.pop(vid, None)  # never a usable answer: fail it (retried in a day) and go on
                log.warning("Volume %s credits failed %d times in a row: %s", vid, tries, e)
                self.cvdb.volume_failed(vid, self.clock(), str(e))
                continue
            except Exception as e:
                msg = str(e) if isinstance(e, comicvine.ComicVineError) else \
                    self.cv._redact("%s: %s" % (type(e).__name__, e))
                log.warning("Volume %s credits failed: %s", vid, msg)
                self.cvdb.volume_failed(vid, self.clock(), msg)
                continue
            self._unreachable.pop(vid, None)
            done += 1
        return done

    def status(self) -> dict:
        return dict(store.remembered(getattr(self.cat, "path", None), ("volumes", self.today()), self._counts, lasts=60),
                    running=self.running())

    def _counts(self) -> dict:
        now = self.clock()
        fetched = self.cvdb.volume_fetches()
        mine = [i for i, _ in self._split()]
        due = len(self.due(now))
        spare = max(1, getattr(self.cv, "per_hour", 0) - comicvine.FLOORS["bulk"])  # no client: no key yet
        return {"done": sum(1 for i in mine if fetched.get(i, (None, None))[0] is not None
                            and not fetched[i][1]),
                "total": len(mine), "due": due,
                "failed": sum(1 for i in mine if fetched.get(i, (None, None))[1]),
                "no_volume_id": self.no_volume_id(), "estimate_hours": due / spare}

    def start_background(self, sleep=time.sleep):
        def loop():
            while True:
                delay = VOLUME_EVERY
                try:
                    self.run_pass()
                    delay = max(delay, self._wait_until - self.clock())
                except Exception:  # keep going whatever one round hit
                    log.exception("Volume pass round failed")
                sleep(delay)
        threading.Thread(target=loop, name="volume-pass", daemon=True).start()
