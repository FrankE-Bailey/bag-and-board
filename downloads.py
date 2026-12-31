"""Queue picked results on their source, watch every source's downloads, and hand finished ones to the filer."""
import hashlib
import logging
import os
import re
import sys
import threading
import time
import traceback

import activity
import filing
import matcher
from desktop import recycle
import packs
from catalogue import CatalogueError
from sources import LABELS, DCSource, OneSource, SourceError, folder_key

log = logging.getLogger(__name__)
ACTIVE = ("queued", "downloading")
KEEP_DONE = 300  # seconds a filed download stays in the queue panel
STALL_AFTER = 120  # no finished watcher pass for this long: log where the watcher thread is stuck
WATCHDOG_EVERY = 30
VARIANT_DIR = re.compile(r"^(.+)\.v[0-9a-f]{8}$")  # staging\<issue id>.v<hash>: one variant cover's own folder
UPGRADE_MARK = ".upgrade"  # in a staging folder: the scan this download replaces (survives a restart)


def _comic_files(folder):
    try:
        names = sorted(os.listdir(folder))
    except OSError:
        return []
    return [n for n in names if n.rpartition(".")[2].lower() in matcher.EXTENSIONS
            and os.path.isfile(os.path.join(folder, n))]


class CancelError(Exception):
    """A download that can't be cancelled, said for the page."""


class DownloadManager:
    def __init__(self, airdc, runner, staging_dir: str, poll: float = 10, feed=None, clock=time.monotonic,
                 keep_done: float = KEEP_DONE, stall_after: float = STALL_AFTER, wall=time.time, store=None,
                 sources=None, filer=None, on_queued=None):
        self.filer = filer  # files each finished download (an upgrade too: it replaces the file it upgrades)
        self.on_queued = on_queued  # on_queued(issue_id): fetch what filing will need (ComicVine's details) now
        self.clock, self.keep_done, self.wall = clock, keep_done, wall  # wall: epoch time the page shows as "2 min ago"
        self.stall_after, self.last_tick, self._watcher, self._stalled = stall_after, None, None, False
        self.feed = feed or activity.FEED
        self.runner = runner
        self.sources = sources or OneSource(DCSource(airdc, 0, 0))
        self._progress_errors = {}  # source name -> last progress() error said, so each change is said once
        self.staging, self.poll = staging_dir, poll
        self.store = store  # the app's catalogue, for issue lookups
        self.items_by_issue = {}
        self._rowless = set()  # staging folders still being downloaded into that had no row at the last pass
        self.recycle = recycle  # where a split pack's leftovers go (the Recycle Bin)
        self.on_slow = None  # on_slow([(item, why)]): cancelled for the long queues they were in, to be searched for again
        self.on_failed = None  # on_failed(item, why, bad): a download that failed or stalled (automatic search retries)
        self.stall_for = lambda: None  # seconds with no progress before a download is given up on; None: never
        self.lock = threading.Lock()

    def _title(self, cid, iid, annual):
        """(series, number) for a row rebuilt from the staging folder, so the queue names it after a restart."""
        try:
            info = self.store.filing_info(cid, iid, annual) if self.store is not None else None
        except CatalogueError:
            info = None
        return (info["series"], str(info["number"])) if info else ("", "")

    def _sub(self, issue_id):
        return os.path.join(self.staging, issue_id)

    @staticmethod
    def _label(sub):
        try:
            with open(os.path.join(sub, filing.VARIANT_MARK), encoding="utf-8") as f:
                return f.read().strip() or "variant"
        except OSError:
            return "variant"

    def _of(self, folder):
        """The issue a staging folder belongs to: its name, or for a variant's own folder the issue before .v<hash>."""
        m = VARIANT_DIR.match(folder)
        return m.group(1) if m and os.path.exists(os.path.join(self._sub(folder), filing.VARIANT_MARK)) else folder

    # --- public ----------------------------------------------------------
    def queue(self, job_id: str, rids: list) -> list:
        out = []
        for rid in rids:
            try:
                name, hit, iss = self.runner.lookup(job_id, rid)
            except KeyError:
                out.append(dict(rid=rid, issue_id=None, ok=False, error="Result not found — search this series again."))
                continue
            out.append(self.queue_hit(name, hit, iss, job_id, rid))
        return out

    def queue_hit(self, name, hit, iss, job_id=None, rid=None) -> dict:
        """Queue one result on its source for one issue (iss as a search builds it, plus result_name): the
        search page's picks, automatic search, the RSS watch and retries all come here."""
        rid = rid or hit.rid
        real = iss["issue_id"]
        variant = iss.get("variant")
        if getattr(hit, "pack", None) and not variant:
            return self._queue_pack(job_id, rid, name, hit, iss)
        # a variant cover gets its own folder and row, so it never takes the issue's one download
        iid = "%s.v%s" % (real, hashlib.sha1(iss.get("result_name", rid).encode("utf-8")).hexdigest()[:8]) \
            if variant else real
        with self.lock:
            cur = self.items_by_issue.get(iid)
            busy = cur is not None and not cur["filed"] and cur["state"] != "failed"
        if busy:
            return dict(rid=rid, issue_id=real, ok=False,
                        error="#%s%s is already queued — one download per issue." % (iss["number"], " (" + variant + ")" if variant else ""))
        try:
            os.makedirs(self._sub(iid), exist_ok=True)
            if variant:
                with open(os.path.join(self._sub(iid), filing.VARIANT_MARK), "w", encoding="utf-8") as f:
                    f.write(variant)
            if iss.get("upgrade_from"):
                with open(os.path.join(self._sub(iid), UPGRADE_MARK), "w", encoding="utf-8") as f:
                    f.write(iss["upgrade_from"])
            src = self.sources.get(name)
            if src is None:
                raise SourceError("other", "%s is turned off — turn it on in Settings or pick another result"
                                  % LABELS.get(name, name))
            src.download(hit, self._sub(iid) + os.sep)
        except SourceError as e:
            msg = "Search expired — search this series again." if e.kind == "expired" else str(e)
            self.feed.add("download", "Couldn't queue %s: %s" % (iss.get("result_name", rid), msg), level="error")
            return dict(rid=rid, issue_id=real, ok=False, error=msg)
        except OSError as e:
            return dict(rid=rid, issue_id=real, ok=False, error="Can't create staging folder: %s" % e)
        with self.lock:
            self.items_by_issue[iid] = dict(issue_id=iid, comic_id=iss["comic_id"], series=iss["series"],
                                            number=iss["number"], name=iss.get("result_name", ""),
                                            state="queued", progress=0.0, error=None, filed=False, msg=None,
                                            since=self.wall(), upgrade_from=iss.get("upgrade_from"),
                                            annual=bool(iss.get("annual")), source=LABELS.get(name, name), src=name,
                                            job_id=job_id, rid=rid, moved_at=self.wall())
            if variant:
                self.items_by_issue[iid].update(of_issue=real, variant=variant)
        self.feed.add("download", "Queued %s #%s: %s → %s" % (iss["series"], iss["number"],
                                                             iss.get("result_name", ""), self._sub(iid)))
        if self.on_queued is not None and not variant:
            try:
                self.on_queued(iid)
            except Exception as e:  # noqa: BLE001 - a missing detail never stops a download
                log.info("after queueing %s: %s", iid, e)
        return dict(rid=rid, issue_id=real, ok=True, error=None)

    def in_pipeline(self, issue_id: str) -> bool:
        """The issue is on its way already: a download row that hasn't failed (queued, downloading, finished,
        filed but still listed, held), or files in its staging folder. Automatic search, the RSS watch and
        retries never queue such an issue."""
        with self.lock:
            cur = self.items_by_issue.get(issue_id)
            if cur is not None and cur["state"] != "failed":
                return True
        try:
            return bool(os.listdir(self._sub(issue_id)))
        except OSError:
            return False

    def _queue_pack(self, job_id, rid, name, hit, iss):
        """One download for a pack, into staging\\pack.<hash>\\, and a row for each issue of the search it holds
        that has no live download of its own; the picked issue first."""
        real = iss["issue_id"]
        try:
            covered = list(getattr(self.runner, "pack_cover", lambda j, r: [])(job_id, rid))
        except KeyError:
            covered = []
        covered = [iss] + [i for i in covered if i["issue_id"] != real]
        pname = packs.folder_name(name, hit.key or hit.id)
        pdir = self._sub(pname)

        def live(i):
            return i is not None and not i["filed"] and i["state"] != "failed"
        with self.lock:
            cur = self.items_by_issue.get(real)
            if live(cur) and cur.get("pack") == pname:
                return dict(rid=rid, issue_id=real, ok=True, error=None)  # already coming in this pack
            if live(cur):
                return dict(rid=rid, issue_id=real, ok=False,
                            error="#%s is already queued — one download per issue." % iss["number"])
            started = any(live(i) and i.get("pack") == pname for i in self.items_by_issue.values())
            new = [i for i in covered if not live(self.items_by_issue.get(i["issue_id"]))]
            # the rows go in first: a watcher pass must never meet the folder without them and take it for a leftover
            before = {i["issue_id"]: self.items_by_issue.get(i["issue_id"]) for i in new}
            for i in new:
                self.items_by_issue[i["issue_id"]] = dict(
                    issue_id=i["issue_id"], comic_id=i.get("comic_id") or iss["comic_id"], series=i["series"],
                    number=i["number"], name=hit.name, state="queued", progress=0.0, error=None, filed=False, msg=None,
                    since=self.wall(), upgrade_from=None, annual=bool(i.get("annual")), source=LABELS.get(name, name),
                    src=name, pack=pname, pack_name=hit.name)

        def undo():
            with self.lock:
                for iid, old in before.items():
                    if old is None:
                        self.items_by_issue.pop(iid, None)
                    else:
                        self.items_by_issue[iid] = old
        try:
            os.makedirs(pdir, exist_ok=True)
            old = packs.read_manifest(pdir) if started else None
            have = {i["issue_id"] for i in (old or {}).get("issues", [])}
            keep = ("issue_id", "number", "annual", "series", "aliases", "year", "volume", "format", "language", "comic_id")
            packs.write_manifest(pdir, {"comic_id": iss["comic_id"], "name": hit.name, "source": name,
                                        "issues": (old or {}).get("issues", []) +
                                        [{k: i.get(k) for k in keep} for i in new if i["issue_id"] not in have]})
            if not started:
                src = self.sources.get(name)
                if src is None:
                    raise SourceError("other", "%s is turned off — turn it on in Settings or pick another result"
                                      % LABELS.get(name, name))
                src.download(hit, pdir + os.sep)
        except SourceError as e:
            undo()
            msg = "Search expired — search this series again." if e.kind == "expired" else str(e)
            self.feed.add("download", "Couldn't queue %s: %s" % (hit.name, msg), level="error")
            return dict(rid=rid, issue_id=real, ok=False, error=msg)
        except OSError as e:
            undo()
            return dict(rid=rid, issue_id=real, ok=False, error="Can't create staging folder: %s" % e)
        self.feed.add("download", "Queued the pack %s for %s #%s → %s" % (
            hit.name, iss["series"], ", #".join(str(i["number"]) for i in new), pdir))
        for i in new:
            if self.on_queued is not None:
                try:
                    self.on_queued(i["issue_id"])
                except Exception as e:  # noqa: BLE001 - a missing detail never stops a download
                    log.info("after queueing %s: %s", i["issue_id"], e)
        return dict(rid=rid, issue_id=real, ok=True, error=None)

    def _packs(self, per_source, by_folder):
        """Rows waiting on a pack follow its download; once it's whole it is split into their own folders."""
        with self.lock:
            waiting = {}
            for i in self.items_by_issue.values():
                if i.get("pack") and not i["filed"]:
                    waiting.setdefault(i["pack"], []).append(i)
        for pname, rows in waiting.items():
            pdir = self._sub(pname)
            src = rows[0].get("src")
            b = (per_source.get(src, {}) if src else by_folder).get(folder_key(pdir))
            if b and b.state != "finished":
                for item in rows:
                    with self.lock:
                        was = item["state"]
                        item.update(state=b.state, progress=b.progress, error=b.error)
                    if was != b.state:
                        self._said(item, "%s%s" % (b.state, ": " + b.error if b.error else ""),
                                   event="failed" if b.state == "failed" else None)
                    if b.state == "failed":
                        with self.lock:
                            item.pop("pack", None)
                            item["filed"] = True  # nothing more to do: search again
                continue
            if not b and not [n for n in filing.staged(pdir)]:
                continue  # not there yet (or after a restart, never finished)
            with self.lock:  # finished from here on: too late to cancel
                rows = [i for i in rows if not self._gone(i)]
                for i in rows:
                    i["state"] = "finished"
            if not rows:
                continue
            self._split(pname, pdir, rows)

    def _split(self, pname, pdir, rows):
        try:
            got = packs.split(pdir, self.staging, recycle=self.recycle)
        except (filing.FilingError, OSError) as e:
            why = "the pack can't be split: %s" % e
            try:
                with open(os.path.join(pdir, filing.HOLD_MARK), "w", encoding="utf-8") as f:
                    f.write(why)
            except OSError:
                pass
            for item in rows:
                with self.lock:
                    item.pop("pack", None)
                self._fail(item, why, filed=True)
            return
        self.feed.add("download", "Split the pack %s: %s" % (rows[0].get("pack_name") or pname, ", ".join(
            "#%s %s" % (i["number"], "✓" if got.get(i["issue_id"]) else "✗") for i in rows)))
        for item in rows:
            with self.lock:
                item.pop("pack", None)
            if not got.get(item["issue_id"]):
                self._fail(item, "#%s isn't in the pack" % item["number"], filed=True)
            else:
                with self.lock:
                    item.update(state="finished", progress=1.0, error=None, name=got[item["issue_id"]])
                self._said(item, "taken from the pack: %s" % got[item["issue_id"]])

    def _pack_orphan(self, pname, pdir, src, b):
        """A pack folder with no rows (after a restart): rows rebuilt from its manifest. b: how far src has got with
        it, or None once its download is whole."""
        if os.path.exists(os.path.join(pdir, filing.HOLD_MARK)) or not (b or filing.staged(pdir)):
            return
        m = packs.read_manifest(pdir)
        if not m:
            return
        with self.lock:
            for i in m["issues"]:
                iid = i.get("issue_id")
                if not iid or iid in self.items_by_issue:
                    continue
                self.items_by_issue[iid] = dict(
                    issue_id=iid, comic_id=i.get("comic_id") or m.get("comic_id"), series=i.get("series") or "",
                    number=i.get("number") or "", name=m.get("name") or "", state=b.state if b else "finished",
                    progress=b.progress if b else 1.0, error=None,
                    filed=False, msg=None, since=self.wall(), upgrade_from=None, annual=bool(i.get("annual")),
                    source=LABELS.get(m.get("source"), m.get("source") or ""), src=src, pack=pname,
                    pack_name=m.get("name") or "")
        self.feed.add("download", ("The pack %s is still coming" if b else "Found the pack %s left in the staging folder")
                      % (m.get("name") or pname))

    def items(self) -> list:
        with self.lock:
            return [dict(i) for i in self.items_by_issue.values()]

    def retry(self, issue_id: str) -> bool:
        """Retry filing a held download: the hold mark goes, and the next pass files it again."""
        sub = self._sub(issue_id)
        with self.lock:
            item = self.items_by_issue.get(issue_id)
        if item is None and not os.path.isdir(sub):
            return False
        try:
            os.remove(os.path.join(sub, filing.HOLD_MARK))
        except FileNotFoundError:
            pass
        if item is not None:
            with self.lock:
                item.update(state="finished", progress=1.0, error=None, filed=False, msg=None, held=False)
            self._said(item, "filing again")
        return True

    def _held_again(self, item):
        """A filing undone from Filing history comes back to staging held: show it held, with Retry filing."""
        if item.get("held") or item.get("filed_by") != "app":
            return
        try:
            with open(os.path.join(self._sub(item["issue_id"]), filing.HOLD_MARK), encoding="utf-8") as f:
                why = f.read().strip() or "held"
        except OSError:
            return
        with self.lock:
            item["held"] = True
        self._fail(item, why)

    def _held_gone(self, item):
        """A held download whose comic has left the staging folder (filed by hand, say): its row goes."""
        if not item.get("held"):
            return
        sub = self._sub(item["issue_id"])
        if self._staged(sub):
            item["waited"] = True
            return
        if not item.get("waited") or not os.path.isdir(self.staging):  # never had one, or the drive is away
            return
        try:
            os.remove(os.path.join(sub, filing.HOLD_MARK))  # or the next pass would show it held again
        except FileNotFoundError:
            pass
        except OSError:
            return
        if self._drop([item]):
            self._said(item, "no longer waiting in staging: cleared from the queue")

    def _held_row(self, iid, sub, mark):
        """A held folder with no row (after a restart, or a filing undone long after): show it held."""
        try:
            with open(mark, encoding="utf-8") as f:
                why = f.read().strip() or "held"
            files = filing.staged(sub)
            key = self.store.issue_key(self._of(iid)) if self.store is not None else None
            cid, annual = (key[0], bool(key[1])) if key else (None, False)
        except (OSError, CatalogueError):
            return
        if cid is None:
            return
        real = self._of(iid)
        series, number = self._title(cid, real, annual)
        item = dict(issue_id=iid, comic_id=cid, series=series, number=number, name=files[0] if files else "", state="failed",
                    progress=1.0, error=why, filed=True, msg=None, since=self.wall(), upgrade_from=None,
                    annual=annual, held=True)
        if real != iid:
            item.update(of_issue=real, variant=self._label(sub))
        with self.lock:
            if iid in self.items_by_issue:
                return
            self.items_by_issue[iid] = item
        self._said(item, "held in staging: %s" % why, "error")

    @staticmethod
    def _staged(sub):
        """What in a staging folder makes the download finished: comic files, or rar volumes the filer unpacks."""
        return filing.staged(sub)

    def _finish(self, item):
        if self.filer is None or not self._staged(self._sub(item["issue_id"])):
            return
        try:
            if item.get("of_issue"):  # a variant cover: filed into Variants from its own folder
                out = self.filer.file(item["of_issue"], item["comic_id"], item.get("annual", False), None,
                                      item.get("src") or "", sub=item["issue_id"])
            else:
                out = self.filer.file(item["issue_id"], item["comic_id"], item.get("annual", False),
                                      item.get("upgrade_from"), item.get("src") or "")
        except Exception as e:  # noqa: BLE001 - one download going wrong never stalls the watcher
            log.exception("filing %s failed", item["issue_id"])
            out = filing.Outcome("held", "filing failed: %s" % (str(e) or type(e).__name__))
            try:
                with open(os.path.join(self._sub(item["issue_id"]), filing.HOLD_MARK), "w", encoding="utf-8") as f:
                    f.write(out.message)
            except OSError:
                pass
        if out.state == "held":
            with self.lock:
                item["held"] = True  # the page offers Retry filing
            self._fail(item, out.message, filed=True)  # held: nothing more until Retry filing
            import autosearch
            if autosearch.release_fault(out.message):  # the file itself is broken: try another release
                self._release_failed(item, out.message, True)
            return
        with self.lock:
            item.update(filed=True, filed_at=self.clock(), msg=out.message, filed_by="app")

    def _release_failed(self, item, why, bad):
        """Hand a failed (bad) or stalled download to automatic search's retries."""
        if self.on_failed is None or item.get("of_issue") or item.get("pack"):
            return
        try:
            self.on_failed(dict(item), why, bad)
        except Exception:  # noqa: BLE001 - a retry going wrong never stalls the watcher
            log.exception("retrying %s failed", item["issue_id"])

    def _slow_row(self, item) -> bool:
        """Whether a download cancelled for a long queue goes to automatic search, which it does once."""
        if self.on_slow is None or item.get("slow_said") or item.get("of_issue") or item.get("pack"):
            return False
        item["slow_said"] = True
        return True

    def _stalled_row(self, item):
        limit = self.stall_for()
        if not limit or item["state"] not in ("queued", "downloading"):
            return
        if self.wall() - item.get("moved_at", self.wall()) >= limit:
            hours = limit / 3600
            why = "no progress for %s hour%s" % ("%g" % hours, "" if hours == 1 else "s")
            self._fail(item, why)
            self._release_failed(item, why, False)

    def clear_slot(self, issue_id: str):
        """Empty an issue's download slot: its staging folder to the Recycle Bin, its source's entry (a DC
        bundle, SAB's job) removed where the source can, and its row dropped, so it can be queued again."""
        sub = self._sub(issue_id)
        with self.lock:
            item = self.items_by_issue.pop(issue_id, None)
        src = self.sources.get(item["src"]) if item and item.get("src") else None
        if src is not None and hasattr(src, "forget"):
            try:
                src.forget(sub)
            except Exception as e:  # noqa: BLE001 - a source that can't drop its entry only leaves it listed
                log.info("couldn't remove %s's entry for %s: %s", item["src"], issue_id, e)
        self._bin_folder(sub)

    def cancel(self, issue_id: str) -> int:
        """Stop a download under way: its source drops it, its staging folder goes to the Recycle Bin and its row
        goes. A pack is one download, so all its rows go. The issue's status is left alone. Returns how many rows
        went; CancelError, with the row kept, when there's nothing to stop or the source can't be told."""
        with self.lock:
            item = self.items_by_issue.get(issue_id)
            if item is None or item["filed"] or item["state"] not in ACTIVE:
                raise CancelError("That download isn't under way any more")
            folder, src_name = item.get("pack") or issue_id, item.get("src")
        what = item.get("pack_name") or item.get("name") or issue_id
        label = LABELS.get(src_name, src_name or "its source")
        src = self.sources.get(src_name) if src_name else None
        if src is not None and hasattr(src, "forget"):
            try:
                src.forget(self._sub(folder))
            except Exception as e:  # noqa: BLE001 - still coming, so the row stays
                log.info("couldn't cancel %s on %s: %s", folder, label, e)
                raise CancelError("%s couldn't stop it: %s" % (label, e)) from None
        with self.lock:
            rows = [i for i in self.items_by_issue.values() if (i.get("pack") or i["issue_id"]) == folder and not i["filed"]]
            if not rows or any(i["state"] not in ACTIVE for i in rows):
                raise CancelError("It finished before it could be cancelled")
            for i in rows:
                del self.items_by_issue[i["issue_id"]]
        self._bin_folder(self._sub(folder))
        self.feed.add("download", "Cancelled %s #%s: %s%s" % (
            item["series"], ", #".join(str(i["number"]) for i in rows), what,
            " (the torrent stays in qBittorrent)" if src_name == "torrents" else ""))
        return len(rows)

    def _bin_folder(self, sub):
        if os.path.isdir(sub):
            try:
                self.recycle(sub)
            except OSError as e:
                log.warning("couldn't recycle %s: %s", sub, e)

    def _gone(self, item):
        """Taken out of the queue since this pass began (lock held)."""
        return self.items_by_issue.get(item["issue_id"]) is not item

    def start(self):
        self.last_tick = self.clock()
        self._watcher = threading.Thread(target=self._loop, daemon=True, name="downloads")
        self._watcher.start()
        threading.Thread(target=self._watchdog, daemon=True, name="downloads-watchdog").start()

    def check_stall(self):
        """(level, message) when the watcher thread has stopped or gone quiet — with its stack, so the log shows
        where it's stuck — and once more when it recovers; None otherwise."""
        t = self._watcher
        if t is None:
            return None
        if not t.is_alive():
            if self._stalled:
                return None
            self._stalled = True
            return "error", "Download watcher thread has stopped — finished downloads won't be filed until the app is restarted"
        age = self.clock() - (self.last_tick or 0)
        if age < self.stall_after:
            if self._stalled:
                self._stalled = False
                return "info", "Download watcher is running again"
            return None
        if self._stalled:
            return None
        self._stalled = True
        frame = sys._current_frames().get(t.ident)
        stack = "".join(traceback.format_stack(frame)) if frame else "(no stack available)"
        return "error", "Download watcher hasn't finished a pass for %d s — it's stuck here:\n%s" % (age, stack)

    def _watchdog(self):
        while True:
            time.sleep(WATCHDOG_EVERY)
            try:
                found = self.check_stall()
            except Exception:
                log.exception("watchdog check failed")
                continue
            if found:
                level, text = found
                log.log(logging.ERROR if level == "error" else logging.INFO, text)
                first, _, rest = text.partition("\n")
                self.feed.add("download", first, rest.splitlines(), level=level)

    def tick(self):
        per_source, by_folder = self._progress()
        self._packs(per_source, by_folder)
        with self.lock:
            tracked = list(self.items_by_issue.values())
        slow = []
        for item in tracked:
            if item.get("pack"):
                continue  # follows its pack until that is split
            if item["filed"]:
                self._held_again(item)
                self._held_gone(item)
                continue
            sub = self._sub(item["issue_id"])
            # a row follows its own source: another source may remember an earlier, failed try for the same folder
            b = (per_source.get(item["src"], {}) if item.get("src") else by_folder).get(folder_key(sub))
            if b and b.slow and not self._gone(item) and self._slow_row(item):
                slow.append((dict(item), b.slow))
                continue
            if b:
                with self.lock:
                    if self._gone(item):
                        continue
                    was, before = item["state"], item["progress"]
                    item.update(state=b.state, progress=b.progress, error=b.error, place=b.place)
                    if was != b.state or before != b.progress:
                        item["moved_at"] = self.wall()
                if was != b.state:
                    self._said(item, "%s%s" % (b.state, ": " + b.error if b.error else ""),
                                   event="failed" if b.state == "failed" else None)
                    if b.state == "failed":
                        self._release_failed(item, b.error or "the download failed", True)
                        continue
                self._stalled_row(item)
            elif self._staged(sub):
                with self.lock:
                    if self._gone(item):
                        continue
                    was = item["state"]
                    item.update(state="finished", progress=1.0)
                if was != "finished":
                    self._said(item, "finished (file is in the staging folder)")
            if item["state"] == "finished":
                self._finish(item)
        if slow:
            try:
                self.on_slow(slow)
            except Exception:  # noqa: BLE001 - what it left behind is a failed download on the next pass
                log.exception("searching again for downloads in long queues failed")
        self._orphans(per_source)
        self._clear_done()

    # --- internals -------------------------------------------------------
    def _progress(self):
        """({source name: {folder: Progress}}, every source's merged by folder) for the watched sources.
        A source whose progress() fails is skipped, and said once per change of what it says."""
        out, per = {}, {}
        for src in getattr(self.sources, "watched", self.sources.enabled)():
            try:
                got = src.progress()
            except Exception as e:  # noqa: BLE001 - one source failing never stops the others
                msg = str(e) or type(e).__name__
                if self._progress_errors.get(src.name) != msg:
                    self._progress_errors[src.name] = msg
                    log.info("%s progress skipped: %s", src.name, msg)
                    self.feed.add("download", "Couldn't read %s's downloads: %s" % (LABELS.get(src.name, src.name), msg),
                                  level="error", event="source_down:" + src.name)
                continue
            if self._progress_errors.pop(src.name, None) is not None:
                self.feed.add("download", "%s's downloads can be read again" % LABELS.get(src.name, src.name),
                              event="source_up:" + src.name)
            per[src.name] = got
            for folder, p in got.items():
                if folder not in out or (p.state in ACTIVE and out[folder].state not in ACTIVE):
                    out[folder] = p
        return per, out

    def _said(self, item, what, level="info", event=None):
        item["since"] = self.wall()  # every change to a row is said, so this is when it last changed
        who = ("%s #%s" % (item["series"], item["number"])) if item["series"] else "issue %s" % item["issue_id"]
        self.feed.add("download", "%s: %s" % (who, what), level=level, event=event)

    def _fail(self, item, why, filed=None):
        with self.lock:
            item.update(state="failed", error=why, msg=None)
            if filed is not None:
                item["filed"] = filed  # nothing more for the watcher to do with it
        self._said(item, why, "error", event="failed")

    def _clear_done(self):
        """Drop rows filed more than keep_done ago, once the file has left staging."""
        now = self.clock()
        with self.lock:
            old = [i for i in self.items_by_issue.values()
                   if i["filed"] and i["state"] != "failed" and now - i.get("filed_at", now) >= self.keep_done]
        for item in self._drop(old):
            self._said(item, "cleared from the queue")

    def sweep(self) -> int:
        """Drop every row there's nothing left to do about: filed, or failed with no file in staging. Downloads under
        way and held ones stay. Returns how many went."""
        with self.lock:
            over = [i for i in self.items_by_issue.values() if not i.get("held") and (i["filed"] or i["state"] == "failed")]
        n = len(self._drop(over))
        if n:
            self.feed.add("download", "Swept %d finished row%s from the queue" % (n, "" if n == 1 else "s"))
        return n

    def _drop(self, items) -> list:
        """Take rows out of the queue, except any with a file still in staging. Returns those that went."""
        out = []
        for item in items:
            sub = self._sub(item["issue_id"])
            if _comic_files(sub):
                continue  # still in staging: keep the row so that shows
            try:
                os.rmdir(sub)  # only succeeds when empty
            except OSError:
                pass
            with self.lock:
                if self.items_by_issue.get(item["issue_id"]) is not item:
                    continue  # queued again meanwhile
                del self.items_by_issue[item["issue_id"]]
            out.append(item)
        return out

    def _loop(self):
        while True:
            try:
                self.tick()
            except Exception:
                log.exception("download watcher pass failed")
            self.last_tick = self.clock()
            time.sleep(self.poll)

    @staticmethod
    def _coming_from(per_source, key):
        """(source name, Progress) of the source still downloading into this folder, or that just cancelled it for a
        long queue; (None, None) for none."""
        return next(((name, got[key]) for name, got in per_source.items()
                     if key in got and (got[key].state in ACTIVE or got[key].slow)), (None, None))

    def _orphans(self, per_source):
        """Staging folders without a row (after a restart): held, left there finished, or still being downloaded into.
        That last kind gets its row at the second pass that finds it so: this pass's progress may be older than a cancel."""
        try:
            subs = sorted(os.listdir(self.staging))
        except OSError:
            return
        before, self._rowless = self._rowless, set()
        for iid in subs:
            sub = self._sub(iid)
            if iid.startswith(packs.PREFIX):
                if packs.is_pack(sub):
                    with self.lock:
                        followed = any(i.get("pack") == iid for i in self.items_by_issue.values())
                    if not followed:
                        src, b = self._coming_from(per_source, folder_key(sub))
                        if b:
                            self._rowless.add(iid)
                        if not b or iid in before:
                            self._pack_orphan(iid, sub, src, b)
                continue
            with self.lock:
                if iid in self.items_by_issue or not os.path.isdir(sub):
                    continue
            mark = os.path.join(sub, filing.HOLD_MARK)
            if os.path.exists(mark):
                self._held_row(iid, sub, mark)  # held: shown with Retry filing, never filed by itself
                continue
            src, b = self._coming_from(per_source, folder_key(sub))
            if b:
                self._rowless.add(iid)
                if iid not in before:
                    continue
            files = self._staged(sub)
            if not files and not b:
                continue
            annual = False
            real = self._of(iid)
            try:
                key = self.store.issue_key(real) if self.store is not None else None
                cid, annual = (key[0], bool(key[1])) if key else (None, False)
            except CatalogueError:
                continue
            if cid is None:
                continue
            series, number = self._title(cid, real, annual)
            item = dict(issue_id=iid, comic_id=cid, series=series, number=number, name=files[0] if files else "", state="finished",
                        progress=1.0, error=None, filed=False, msg=None, since=self.wall(), upgrade_from=None,
                        annual=annual)
            if b:
                item.update(name=b.name or item["name"], state="queued" if b.slow else b.state, progress=b.progress,
                            src=src, source=LABELS.get(src, src), moved_at=self.wall())
            if real != iid:
                item.update(of_issue=real, variant=self._label(sub))
            try:
                with open(os.path.join(sub, UPGRADE_MARK), encoding="utf-8") as f:
                    item["upgrade_from"] = f.read().strip() or None
            except OSError:
                pass
            with self.lock:
                if iid in self.items_by_issue:
                    continue  # queued meanwhile
                self.items_by_issue[iid] = item
            if b and b.slow:
                continue  # the next pass has it searched for again
            if b:
                self._said(item, "still coming from %s" % item["source"])
                continue
            self._said(item, "found %s left in the staging folder" % files[0])
            self._finish(item)
