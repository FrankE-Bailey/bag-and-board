"""The Usenet RSS watch: every few minutes, the Newznab indexers' newest comics are matched to Wanted issues and a
digital match is queued through automatic search's gate (spec: docs/specs/2026-12-24-mylar-parity-core-design.md,
3d). DC and Easynews have no feed; the scheduled search covers them."""
import datetime
import logging
import threading
import time

import activity
import matcher
import pdf
import scoring
from autosearch import setting
from sources import SourceError

log = logging.getLogger(__name__)
LOOK_AHEAD_DAYS = 7  # a release can turn up a few days before ComicVine's date for it
CHECK_EVERY = 60


class RssWatch:
    def __init__(self, cat, sources, gate, feed=None, today=None, annuals_on=True, wall=time.time):
        self.cat, self.sources, self.gate = cat, sources, gate
        self.feed = feed or activity.FEED
        self.today = today or (lambda: datetime.date.today().isoformat())
        self.annuals_on, self.wall = annuals_on, wall
        self.last, self._failed, self.thread = None, None, None

    def _usenet(self):
        return self.sources.get("usenet")

    def due(self) -> bool:
        every = float(setting(self.cat, "rss_every_minutes"))
        if every <= 0 or self._usenet() is None:
            return False
        return self.last is None or self.wall() - self.last >= every * 60

    def _index(self):
        """normalised series name -> the Wanted issues of series by that name."""
        ahead = (datetime.date.fromisoformat(self.today()) + datetime.timedelta(days=LOOK_AHEAD_DAYS)).isoformat()
        by = {}
        for i in self.cat.auto_candidates(ahead, self.annuals_on, float("inf"), 1_000_000):
            for n in {matcher.normalise_series(x) for x in matcher.series_names(i)}:
                by.setdefault(n, []).append(i)
        return by

    def _match(self, hit, index):
        name = matcher.as_comic(hit.name)
        p = matcher.parse_filename(name)
        if p is None:
            return None
        best = None
        for iss in index.get(matcher.normalise_series(p.series), []):
            pts, _ = matcher.judge(name, iss, 1, 1)
            if pts is not None and (best is None or pts > best[0]):
                best = (pts, iss)
        return best and best[1]

    def run_once(self):
        """One look at the feeds: [queue results], or None when Usenet is off."""
        src = self._usenet()
        if src is None:
            return None
        self.last = self.wall()
        try:
            hits = src.newest(100)
        except SourceError as e:
            if str(e) != self._failed:
                self._failed = str(e)
                self.feed.add("rss", "Usenet RSS: %s — trying again next time" % e, level="error")
            return []
        self._failed = None
        fresh = set(self.cat.rss_unseen([h.key or h.id for h in hits], self.wall()))
        hits = [h for h in hits if (h.key or h.id) in fresh]
        if not hits:
            return []
        index, digital_only = self._index(), bool(setting(self.cat, "rss_digital_only"))
        rules = self.cat.settings_get("rules", scoring.DEFAULT_RULES)
        out, lines = [], []
        for h in hits:
            iss = self._match(h, index)
            if iss is None:
                continue
            label = "%s #%s" % (iss["series"], ("Annual " if iss["annual"] else "") + iss["number"])
            if pdf.is_pdf(h.name):
                lines.append("· %s: %s — a PDF, left for the scheduled search, which takes one only when there's nothing else" % (label, h.name))
                continue
            if digital_only and not matcher.is_digital(matcher.as_comic(h.name)):
                lines.append("· %s: %s — a scan, left for the scheduled search" % (label, h.name))
                continue
            if h.name.lower() in self.cat.bad_releases(iss["issue_id"], iss["annual"]):
                lines.append("· %s: %s — failed before" % (label, h.name))
                continue
            no = scoring.excluded(rules, h.name, h.size, "usenet")
            if no:
                lines.append("· %s: %s — excluded: %s" % (label, h.name, no))
                continue
            res = self.gate.queue_hit("usenet", h, dict(iss, result_name=h.name), "rss")
            out.append(res)
            lines.append("%s %s: %s%s" % ("✓" if res["ok"] else "✗", label, h.name, "" if res["ok"] else " — " + res["error"]))
        if lines:
            self.feed.add("rss", "Usenet RSS: %d new comic%s matched Wanted issues, queued %d" % (
                len(lines), "" if len(lines) == 1 else "s", sum(1 for r in out if r["ok"])), lines)
        return out

    def start(self):
        self.thread = threading.Thread(target=self._loop, daemon=True, name="rss-watch")
        self.thread.start()

    def _loop(self):
        while True:
            time.sleep(CHECK_EVERY)
            try:
                if self.due():
                    self.run_once()
            except Exception:  # noqa: BLE001 - never stop the thread
                log.exception("RSS watch failed")
