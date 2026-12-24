"""Queue picked results on their source, watch every source's downloads, and hand finished files to Mylar."""
import filecmp
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import traceback

import activity
import filing
import library
import matcher
import mylar_db
from catalogue import CatalogueError
from mylar_api import MylarApiError
from sources import LABELS, DCSource, OneSource, SourceError, folder_key

log = logging.getLogger(__name__)
ACTIVE = ("queued", "downloading")
KEEP_DONE = 300  # seconds a filed download stays in the queue panel
RESCAN_AFTER = 600  # Mylar left the file in staging this long after the hand-off: file it ourselves and rescan
VERIFY_AFTER = 60  # then give Mylar's rescan this long before checking it worked
STALL_AFTER = 120  # no finished watcher pass for this long: log where the watcher thread is stuck
WATCHDOG_EVERY = 30
UPGRADE_MARK = ".upgrade"  # in a staging folder: the scan this download replaces (survives a restart)


def recycle(path):
    """Send a file or folder to the Windows Recycle Bin, so a replaced scan (or SABnzbd's leftovers) can be restored."""
    ps = ("Add-Type -AssemblyName Microsoft.VisualBasic; [Microsoft.VisualBasic.FileIO.FileSystem]::%s("
          "$env:RECYCLE_PATH, 'OnlyErrorDialogs', 'SendToRecycleBin')" % ("DeleteDirectory" if os.path.isdir(path) else "DeleteFile"))
    subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], check=True, timeout=120,
                   capture_output=True, env=dict(os.environ, RECYCLE_PATH=path),
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if os.path.exists(path):
        raise OSError("%s is still there" % path)
_DOTTED_DATE = re.compile(r"([\(\[])((?:19|20)\d\d)\.\d\d([\)\]])")
_BARE_DATE = re.compile(r"\s+-\s+((?:19|20)\d\d)(?:0[1-9]|1[0-2])(?=\s|\.[^.\s]+$)")


def _tidy(folder, name):
    """Mylar reads "(1990.06)" as the issue number, and "Concrete 002 - 198705" as series "Concrete 002",
    issue #198705: rename the file to "(1990)" / "Concrete 002 (1987)". Returns the name to use."""
    new = _DOTTED_DATE.sub(lambda m: m.group(1) + m.group(2) + m.group(3), name)
    new = _BARE_DATE.sub(lambda m: " (%s)" % m.group(1), new)
    if new == name or os.path.exists(os.path.join(folder, new)):
        return name
    try:
        os.rename(os.path.join(folder, name), os.path.join(folder, new))
    except OSError:
        return name
    return new


def _comic_files(folder):
    try:
        names = sorted(os.listdir(folder))
    except OSError:
        return []
    return [n for n in names if n.rpartition(".")[2].lower() in matcher.EXTENSIONS
            and os.path.isfile(os.path.join(folder, n))]


class DownloadManager:
    def __init__(self, airdc, mylar_api, runner, staging_dir: str, db_path: str, poll: float = 10, feed=None,
                 clock=time.monotonic, keep_done: float = KEEP_DONE, rescan_after: float = RESCAN_AFTER,
                 verify_after: float = VERIFY_AFTER, stall_after: float = STALL_AFTER, wall=time.time,
                 measure=library.page_height, recycle=recycle, on_upgrade=None, store=None, sources=None,
                 filer=None, position=lambda: 1, on_queued=None):
        # filer: files finished downloads at switchover positions 2 and 3; position() is read when a download
        # finishes, so a switch applies to what's already downloading
        self.filer, self.position = filer, position
        self.on_queued = on_queued  # on_queued(issue_id): fetch what filing will need (ComicVine's details) now
        # Upgrade mode: measure(path) -> page height; recycle(path) bins the replaced scan;
        # on_upgrade(issue_id, new_path, height, comic_id, annual) tells the library index about the new file
        self.measure, self.recycle, self.on_upgrade = measure, recycle, on_upgrade
        self.clock, self.keep_done, self.wall = clock, keep_done, wall  # wall: epoch time the page shows as "2 min ago"
        self.stall_after, self.last_tick, self._watcher, self._stalled = stall_after, None, None, False
        self.rescan_after, self.verify_after = rescan_after, verify_after
        self.feed = feed or activity.FEED
        self.mylar, self.runner = mylar_api, runner
        self.sources = sources or OneSource(DCSource(airdc, 0, 0))
        self._progress_errors = {}  # source name -> last progress() error said, so each change is said once
        self.staging, self.db, self.poll = staging_dir, db_path, poll
        # store: the app's catalogue, for series folders and issue lookups. Whether Mylar has filed an issue is
        # always asked of Mylar's own DB (self.db), because only Mylar knows that while it does the filing
        self.store = store
        self.items_by_issue = {}
        self.lock = threading.Lock()

    def _comic_location(self, comic_id):
        if self.store is not None:
            return self.store.comic_location(comic_id)
        return mylar_db.comic_location(self.db, comic_id)

    def _comic_for_issue(self, issue_id):
        if self.store is not None:
            return self.store.comic_for_issue(issue_id)
        return mylar_db.comic_for_issue(self.db, issue_id)

    def _title(self, cid, iid, annual):
        """(series, number) for a row rebuilt from the staging folder, so the queue names it after a restart."""
        try:
            info = self.store.filing_info(cid, iid, annual) if self.store is not None else None
        except CatalogueError:
            info = None
        return (info["series"], str(info["number"])) if info else ("", "")

    def _sub(self, issue_id):
        return os.path.join(self.staging, issue_id)

    # --- public ----------------------------------------------------------
    def queue(self, job_id: str, rids: list) -> list:
        out = []
        for rid in rids:
            try:
                name, hit, iss = self.runner.lookup(job_id, rid)
            except KeyError:
                out.append(dict(rid=rid, issue_id=None, ok=False, error="Result not found — search this series again."))
                continue
            iid = iss["issue_id"]
            with self.lock:
                cur = self.items_by_issue.get(iid)
                busy = cur is not None and not cur["filed"] and cur["state"] != "failed"
            if busy:
                out.append(dict(rid=rid, issue_id=iid, ok=False,
                                error="#%s is already queued — one download per issue." % iss["number"]))
                continue
            try:
                os.makedirs(self._sub(iid), exist_ok=True)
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
                out.append(dict(rid=rid, issue_id=iid, ok=False, error=msg))
                self.feed.add("download", "Couldn't queue %s: %s" % (iss.get("result_name", rid), msg), level="error")
                continue
            except OSError as e:
                out.append(dict(rid=rid, issue_id=iid, ok=False, error="Can't create staging folder: %s" % e))
                continue
            with self.lock:
                self.items_by_issue[iid] = dict(issue_id=iid, comic_id=iss["comic_id"], series=iss["series"],
                                                number=iss["number"], name=iss.get("result_name", ""),
                                                state="queued", progress=0.0, error=None, filed=False, mylar_msg=None,
                                                since=self.wall(), upgrade_from=iss.get("upgrade_from"),
                                                annual=bool(iss.get("annual")), source=LABELS.get(name, name), src=name)
            out.append(dict(rid=rid, issue_id=iid, ok=True, error=None))
            self.feed.add("download", "Queued %s #%s: %s → %s" % (iss["series"], iss["number"],
                                                                 iss.get("result_name", ""), self._sub(iid)))
            if self.on_queued is not None:
                try:
                    self.on_queued(iid)
                except Exception as e:  # noqa: BLE001 - a missing detail never stops a download
                    log.info("after queueing %s: %s", iid, e)
        return out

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
                item.update(state="finished", progress=1.0, error=None, filed=False, mylar_msg=None, held=False)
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

    def _held_row(self, iid, sub, mark):
        """A held folder with no row (after a restart, or a filing undone long after): show it held."""
        try:
            with open(mark, encoding="utf-8") as f:
                why = f.read().strip() or "held"
            files = filing.staged(sub)
            key = self.store.issue_key(iid) if self.store is not None else None
            cid, annual = (key[0], bool(key[1])) if key else (self._comic_for_issue(iid), False)
        except (OSError, mylar_db.MylarDbError, CatalogueError):
            return
        if cid is None:
            return
        series, number = self._title(cid, iid, annual)
        item = dict(issue_id=iid, comic_id=cid, series=series, number=number, name=files[0] if files else "", state="failed",
                    progress=1.0, error=why, filed=True, mylar_msg=None, since=self.wall(), upgrade_from=None,
                    annual=annual, held=True)
        with self.lock:
            if iid in self.items_by_issue:
                return
            self.items_by_issue[iid] = item
        self._said(item, "held in staging: %s" % why, "error")

    def _app_files(self):
        return self.filer is not None and self.position() >= 2

    def _staged(self, sub):
        """What in a staging folder makes the download finished: comic files, or at positions 2 and 3 (where the
        app unpacks) rar volumes too."""
        return filing.staged(sub) if self._app_files() else _comic_files(sub)

    def _finish(self, item):
        if self._app_files():
            self._file_app(item)
        else:
            (self._upgrade if item.get("upgrade_from") else self._file)(item)

    def _file_app(self, item):
        if not self._staged(self._sub(item["issue_id"])):
            return
        try:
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
            return
        with self.lock:
            item.update(filed=True, filed_at=self.clock(), mylar_msg=out.message, filed_by="app")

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
        with self.lock:
            tracked = list(self.items_by_issue.values())
        for item in tracked:
            if item["filed"]:
                self._held_again(item)
                continue
            sub = self._sub(item["issue_id"])
            # a row follows its own source: another source may remember an earlier, failed try for the same folder
            b = (per_source.get(item["src"], {}) if item.get("src") else by_folder).get(folder_key(sub))
            if b:
                with self.lock:
                    was = item["state"]
                    item.update(state=b.state, progress=b.progress, error=b.error)
                if was != b.state:
                    self._said(item, "%s%s" % (b.state, ": " + b.error if b.error else ""))
            elif self._staged(sub):
                with self.lock:
                    was = item["state"]
                    item.update(state="finished", progress=1.0)
                if was != "finished":
                    self._said(item, "finished (file is in the staging folder)")
            if item["state"] == "finished":
                self._finish(item)
        self._orphans(by_folder)
        self._rescan_stuck()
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
                                  level="error")
                continue
            if self._progress_errors.pop(src.name, None) is not None:
                self.feed.add("download", "%s's downloads can be read again" % LABELS.get(src.name, src.name))
            per[src.name] = got
            for folder, p in got.items():
                if folder not in out or (p.state in ACTIVE and out[folder].state not in ACTIVE):
                    out[folder] = p
        return per, out

    def _said(self, item, what, level="info"):
        item["since"] = self.wall()  # every change to a row is said, so this is when it last changed
        who = ("%s #%s" % (item["series"], item["number"])) if item["series"] else "issue %s" % item["issue_id"]
        self.feed.add("download", "%s: %s" % (who, what), level=level)

    def _rescan_stuck(self):
        """Mylar accepted the hand-off but never filed it (it skips any series named "...Special" while annuals
        are on): move the file into the series folder and ask Mylar to rescan that series instead. Position 1 only:
        from position 2 the app files."""
        if self._app_files():
            return
        now = self.clock()
        with self.lock:
            stuck = [i for i in self.items_by_issue.values() if i["filed"] and not i.get("rescanned_at")
                     and i["state"] != "failed" and now - i.get("filed_at", now) >= self.rescan_after]
        for item in stuck:
            sub = self._sub(item["issue_id"])
            files = _comic_files(sub)
            if not files:
                continue
            try:
                dest = self._comic_location(item["comic_id"])
            except (mylar_db.MylarDbError, CatalogueError):
                continue
            if not dest:
                self._fail(item, "Mylar didn't file it and has no folder for this series")
                continue
            clash = [f for f in files if os.path.exists(os.path.join(dest, f))]
            same = [f for f in clash if filecmp.cmp(os.path.join(sub, f), os.path.join(dest, f), shallow=False)]
            if clash and same == clash:
                # downloaded again, and the series folder already holds it byte for byte: drop the staged copy
                try:
                    for f in same:
                        os.remove(os.path.join(sub, f))
                    files = [f for f in files if f not in same]
                except OSError as e:
                    self._fail(item, "%s is already in the series folder, and the duplicate couldn't be removed: %s"
                               % (same[0], e))
                    continue
                clash = []
                self._said(item, "%s was already in %s; removed the duplicate download" % (same[0], dest))
            if clash:
                self._fail(item, "Mylar didn't file it, and %s is already in the series folder" % clash[0])
                continue
            try:
                os.makedirs(dest, exist_ok=True)
                for f in files:
                    shutil.move(os.path.join(sub, f), os.path.join(dest, f))
                os.rmdir(sub)
            except OSError as e:
                self._fail(item, "Couldn't move it into the series folder: %s" % e)
                continue
            try:
                self.mylar.recheck_files(item["comic_id"])
            except MylarApiError as e:
                self._said(item, "moved into %s, but the Mylar rescan failed: %s" % (dest, e), "error")
            with self.lock:
                item.update(rescanned_at=now, mylar_msg="Mylar didn't file it; %s the series folder and rescanned"
                            % ("moved into" if files else "already in"))
            if files:
                self._said(item, "Mylar didn't file it after %d min; moved %s into %s and asked Mylar to rescan the series"
                           % (self.rescan_after // 60, files[0], dest))
            else:
                self._said(item, "asked Mylar to rescan the series")

    def _fail(self, item, why, filed=None):
        with self.lock:
            item.update(state="failed", error=why, mylar_msg=None)
            if filed is not None:
                item["filed"] = filed  # nothing more for the watcher to do with it
        self._said(item, why, "error")

    def _clear_done(self):
        """Drop rows filed more than keep_done ago, once Mylar has moved the file out of staging."""
        now = self.clock()
        with self.lock:
            old = [i for i in self.items_by_issue.values()
                   if i["filed"] and i["state"] != "failed" and now - i.get("filed_at", now) >= self.keep_done]
        for item in old:
            if item.get("rescanned_at"):
                if now - item["rescanned_at"] < self.verify_after:
                    continue
                try:
                    status = mylar_db.issue_status(self.db, item["issue_id"])
                except mylar_db.MylarDbError:
                    continue
                if status not in ("Downloaded", "Archived"):
                    self._fail(item, "Mylar's rescan didn't recognise the file in the series folder (issue is %s)"
                               % (status or "missing"))
                    continue
            sub = self._sub(item["issue_id"])
            if _comic_files(sub):
                continue  # Mylar hasn't taken it: keep the row so that shows
            try:
                os.rmdir(sub)  # only succeeds when empty
            except OSError:
                pass
            with self.lock:
                self.items_by_issue.pop(item["issue_id"], None)
            self._said(item, "cleared from the queue")

    def _loop(self):
        while True:
            try:
                self.tick()
            except Exception:
                log.exception("download watcher pass failed")
            self.last_tick = self.clock()
            time.sleep(self.poll)

    def _file(self, item):
        sub = self._sub(item["issue_id"])
        files = _comic_files(sub)
        if not files:
            return
        try:
            for f in files:
                f = _tidy(sub, f)
                msg = self.mylar.force_process(sub, f, item["issue_id"], item["comic_id"])
            with self.lock:
                item.update(filed=True, mylar_msg=msg, filed_at=self.clock())
            self._said(item, "handed to Mylar for filing")
        except MylarApiError as e:
            with self.lock:
                if e.unreachable:
                    item["mylar_msg"] = "%s — will retry" % e
                else:
                    item.update(state="failed", error="Mylar refused it: %s" % e, mylar_msg=None)
            self._said(item, "Mylar %s" % ("unreachable, will retry" if e.unreachable else "refused it: %s" % e), "error")

    def _upgrade(self, item):
        """Upgrade mode: check the download really is digital, bin the scan it replaces, move it into the
        scan's folder and ask Mylar to rescan the series. Not handed to Mylar: its duplicate check keeps the
        bigger file, which can be the scan."""
        sub = self._sub(item["issue_id"])
        files = _comic_files(sub)
        if not files:
            return
        staged = os.path.join(sub, files[0])
        old = item["upgrade_from"]
        h = self.measure(staged)
        if h is None or library.is_scan(h):
            self._fail(item, "the download isn't digital (%s); kept the scan, and the download is in %s"
                       % ("pages only %d px tall" % h if h else "pages couldn't be measured", sub), filed=True)
            return
        dest = os.path.dirname(old)
        target = os.path.join(dest, files[0])
        if os.path.exists(target) and os.path.normcase(target) != os.path.normcase(old):
            self._fail(item, "%s is already in %s" % (files[0], dest), filed=True)
            return
        try:
            if os.path.exists(old):
                self.recycle(old)
        except (OSError, subprocess.SubprocessError) as e:
            self._fail(item, "couldn't move the scan to the Recycle Bin: %s" % e, filed=True)
            return
        try:
            os.makedirs(dest, exist_ok=True)
            shutil.move(staged, target)
            for f in os.listdir(sub):
                os.remove(os.path.join(sub, f))
            os.rmdir(sub)
        except OSError as e:
            self._fail(item, "couldn't move the digital copy into %s: %s (the scan is in the Recycle Bin)"
                       % (dest, e), filed=True)
            return
        if self.on_upgrade:
            self.on_upgrade(item["issue_id"], target, h, item["comic_id"], item.get("annual", False))
        try:
            self.mylar.recheck_files(item["comic_id"])
        except MylarApiError as e:
            self._said(item, "upgraded, but the Mylar rescan failed: %s" % e, "error")
        now = self.clock()
        with self.lock:
            item.update(filed=True, filed_at=now, rescanned_at=now,
                        mylar_msg="upgraded: replaced %s" % os.path.basename(old))
        self._said(item, "scan → digital: replaced %s with %s (%d px pages) and asked Mylar to rescan"
                   % (os.path.basename(old), files[0], h))

    def _orphans(self, by_folder):
        try:
            subs = sorted(os.listdir(self.staging))
        except OSError:
            return
        for iid in subs:
            sub = self._sub(iid)
            with self.lock:
                if iid in self.items_by_issue or not os.path.isdir(sub):
                    continue
            mark = os.path.join(sub, filing.HOLD_MARK)
            if os.path.exists(mark):
                self._held_row(iid, sub, mark)  # held: shown with Retry filing, never filed by itself
                continue
            b = by_folder.get(folder_key(sub))
            if b and b.state in ACTIVE:
                continue
            files = self._staged(sub)
            if not files:
                continue
            annual = False
            try:
                if self.store is not None:
                    key = self.store.issue_key(iid)
                    cid, annual = (key[0], bool(key[1])) if key else (None, False)
                else:
                    cid = self._comic_for_issue(iid)
            except (mylar_db.MylarDbError, CatalogueError):
                continue
            if cid is None:
                continue
            series, number = self._title(cid, iid, annual)
            item = dict(issue_id=iid, comic_id=cid, series=series, number=number, name=files[0], state="finished",
                        progress=1.0, error=None, filed=False, mylar_msg=None, since=self.wall(), upgrade_from=None,
                        annual=annual)
            try:
                with open(os.path.join(sub, UPGRADE_MARK), encoding="utf-8") as f:
                    item["upgrade_from"] = f.read().strip() or None
            except OSError:
                pass
            with self.lock:
                self.items_by_issue[iid] = item
            self._said(item, "found %s left in the staging folder" % files[0])
            self._finish(item)
