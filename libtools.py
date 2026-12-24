"""Convert & tag (spec 2b, 2c): CBRs already in the library made into CBZs, and CBZs given ComicInfo.xml, one file
at a time under the filer's lock, every change journalled and undoable from Filing history. Converted originals
are kept in <library folder>\\.bagboard-originals\\<batch>\\ for originals_keep_days, then go to the Recycle Bin."""
import datetime
import logging
import os
import shutil
import threading
import time
import zipfile

import activity
import comicinfo
import comicvine
import convert
import journal as journal_mod
import library
from filing import MAX_PATH

log = logging.getLogger("mylar-airdcpp")

ORIGINALS = ".bagboard-originals"
GB = 10 ** 9
BACKGROUND_EVERY = 1800  # seconds between tag-later passes


class NotAtPosition3(Exception):
    pass


def _plural(n, word):
    return "%d %s%s" % (n, word, "" if n == 1 else "s")


class _Stop(Exception):
    pass


class _CVDown(Exception):
    """ComicVine didn't answer: try again later, keeping what waits for it."""


UNDONE = "the batch was undone in Filing history"


class LibraryTools:
    def __init__(self, cat, lib, journal, cv, lock, position, feed=None, recycle=None,
                 free_bytes=lambda p: shutil.disk_usage(p).free, clock=time.time, inline=False):
        self.cat, self.lib, self.journal, self.cv, self.lock, self.position = cat, lib, journal, cv, lock, position
        self.feed = feed or activity.FEED
        self._recycle, self.free_bytes, self.clock, self.inline = recycle, free_bytes, clock, inline
        self.running, self.last = None, None
        self._state = threading.Lock()
        self._ours = {}  # file key -> ((size, mtime) when read, whether its ComicInfo.xml is our full tagging)
        self.surveying = False

    # ---------- helpers ----------
    def recycle(self, path):
        if self._recycle is not None:
            return self._recycle(path)
        from downloads import recycle
        return recycle(path)

    def _setting(self, key, default):
        try:
            v = self.cat.settings_get(key, default)
            return v if isinstance(v, (int, float)) and v >= 0 else default
        except Exception:  # noqa: BLE001 - the catalogue being busy only means the default
            return default

    def _root(self, path):
        for root in self.lib.roots_now():
            try:
                rel = os.path.relpath(path, root)
            except ValueError:
                continue
            if not rel.startswith(".."):
                return root, rel
        return os.path.dirname(path), os.path.basename(path)

    def _names(self):
        try:
            return {cid: c["name"] for cid, c in self.cat.comics_info().items()}
        except Exception:  # noqa: BLE001
            return {}

    def _rows(self, comic_id, ext, on_disk=True):
        return sorted((r for r in self.lib.rows_for(comic_id) if r.get("issue_id") and
                       r["path"].lower().endswith(ext) and (not on_disk or os.path.isfile(r["path"]))),
                      key=lambda r: r["path"].lower())

    @staticmethod
    def _stamp(row):
        return row.get("size"), row.get("mtime")

    def _known(self, row):
        """True/False from the cache, None when the file hasn't been looked at since it last changed."""
        hit = self._ours.get(row["key"])
        return hit[1] if hit and hit[0] == self._stamp(row) else None

    def _is_ours(self, row):
        v = self._known(row)
        if v is not None:
            return v
        try:
            v = comicinfo.ours(comicinfo.read(row["path"]))
        except Exception:  # noqa: BLE001 - can't be read: not offered for tagging
            v = True
        self._ours[row["key"]] = (self._stamp(row), v)
        return v

    def _survey(self):
        """Read the ComicInfo.xml of every indexed CBZ not looked at yet (off the page's thread)."""
        try:
            for r in self._rows(None, ".cbz", on_disk=False):
                if self._known(r) is None:
                    self._is_ours(r)
        finally:
            self.surveying = False

    def _title(self, verb, n, series):
        where = series[0] if len(series) == 1 else "%d series" % len(series)
        return "%s %s in %s" % (verb, _plural(n, "file"), where)

    # ---------- what's there ----------
    def summary(self) -> dict:
        names = self._names()

        def grouped(rows):
            counts = {}
            for r in rows:
                counts[r["comic_id"]] = counts.get(r["comic_id"], 0) + 1
            return sorted((dict(comic_id=c, series=names.get(c, c), count=n) for c, n in counts.items()),
                          key=lambda d: (-d["count"], d["series"].lower()))
        cbz = self._rows(None, ".cbz", on_disk=False)
        if self.inline:
            to_tag = [r for r in cbz if not self._is_ours(r)]
        else:  # only what's been looked at: a survey thread reads the rest, so the page never waits on 30k zips
            known = [(r, self._known(r)) for r in cbz]
            if any(v is None for _, v in known) and not self.surveying:
                self.surveying = True
                threading.Thread(target=self._survey, name="tag-survey", daemon=True).start()
            to_tag = [r for r, v in known if v is False]
        per_hour = getattr(self.cv, "per_hour", 180)
        with self._state:
            running = dict(self.running) if self.running else None
            last = dict(self.last) if self.last else None
        return {"convert": grouped(self._rows(None, ".cbr", on_disk=False)), "tag": grouped(to_tag),
                "surveying": self.surveying,
                "estimate_hours": len(to_tag) / max(1, per_hour - comicvine.FLOORS["bulk"]),
                "running": running, "last": last, "keep_days": self._setting("originals_keep_days", 30)}

    # ---------- runs ----------
    def start(self, kind: str, comic_id=None, limit: int = 50) -> bool:
        if self.position() < 3:
            raise NotAtPosition3("Needs switchover position 3")
        if kind not in ("convert", "tag"):
            raise ValueError("kind must be convert or tag")
        with self._state:
            if self.running is not None:
                return False
            self.running = dict(kind=kind, done=0, total=0)
        work = self._convert_run if kind == "convert" else self._tag_run

        def go():
            try:
                work(comic_id, max(1, min(int(limit or 50), 500)))
            finally:
                with self._state:
                    self.running = None
        if self.inline:
            go()
        else:
            threading.Thread(target=go, name="library-tools", daemon=True).start()
        return True

    def _progress(self, **kw):
        with self._state:
            if self.running is not None:
                self.running.update(kw)

    def _finish(self, kind, batch, n, series, problems, stopped):
        verb = "Converted" if kind == "convert" else "Tagged"
        if batch:
            self.journal.retitle(batch, self._title(verb, n, series))
            self.lib.wake()
        msg = self._title(verb, n, series) if n else "%s nothing" % verb.lower().replace("ed", "")
        if stopped:
            msg += "; stopped: %s" % stopped
        if problems:
            msg += "; %s skipped" % _plural(len(problems), "file")
        self.feed.add("library", msg, detail=problems[:40], level="error" if problems and not n else "info")
        with self._state:
            self.last = dict(kind=kind, done=n, problems=problems, stopped=stopped, batch=batch)

    def _convert_run(self, comic_id, limit):
        rows = [r for r in self._rows(comic_id, ".cbr")
                if not os.path.exists(os.path.splitext(r["path"])[0] + ".cbz")][:limit]
        for folder in {os.path.dirname(r["path"]) for r in rows}:  # a crash midway leaves a .partial behind
            try:
                for n in os.listdir(folder):
                    if n.lower().endswith(".cbz.partial"):
                        os.remove(os.path.join(folder, n))
            except OSError as e:
                log.info("couldn't clear leftovers in %s: %s", folder, e)
        names, floor = self._names(), self._setting("min_free_gb", 20)
        self._progress(total=len(rows))
        batch, done, series, problems, stopped = None, 0, [], [], None
        for i, r in enumerate(rows):
            if batch is not None and self.journal.is_undone(batch):
                stopped = UNDONE
                break
            src, name = r["path"], os.path.basename(r["path"])
            root, rel = self._root(src)
            drive = os.path.splitdrive(src)[0] or root
            try:
                free = self.free_bytes(root)
            except OSError:
                free = None
            if free is not None and free < floor * GB:
                stopped = "less than %d GB free on %s" % (floor, drive)
                break
            with self.lock:
                if not os.path.isfile(src) or os.path.exists(os.path.splitext(src)[0] + ".cbz"):
                    continue
                keep = os.path.join(root, ORIGINALS)
                work = os.path.join(keep, ".work")
                try:
                    os.makedirs(work, exist_ok=True)
                    cbz = convert.to_cbz(src, work)
                except Exception as e:  # noqa: BLE001 - one file's problem never stops the batch
                    problems.append("%s: %s" % (name, e))
                    continue
                if batch is None:
                    batch = self.journal.batch("convert", "Converting files")
                park = os.path.join(keep, batch, "undone")
                self.journal.created(batch, cbz, park)  # journalled the moment it exists: undo always finds it
                original = os.path.join(keep, batch, rel)
                if len(original) >= MAX_PATH:
                    original = os.path.join(keep, batch, "%d-%s" % (i + 1, name))
                try:
                    self.journal.move(batch, src, original)
                except journal_mod.SourceKept as e:
                    problems.append("%s: converted, but the CBR couldn't be moved aside (%s)" % (name, e.strerror))
                except OSError as e:
                    try:  # the CBR stays where it was; the new CBZ is set aside so only one copy is in the series
                        self.journal.move(batch, cbz, os.path.join(park, os.path.basename(cbz)))
                    except OSError as e2:
                        problems.append("%s: the new CBZ couldn't be set aside either (%s)" % (name, e2))
                    problems.append("%s: couldn't move it aside: %s" % (name, e))
                    continue
                self.lib.note(r["issue_id"], cbz, r.get("height"), r["comic_id"], r["annual"])
            done += 1
            sname = names.get(r["comic_id"], r["comic_id"])
            if sname not in series:
                series.append(sname)
            self._progress(done=done)
        self._finish("convert", batch, done, series, problems, stopped)

    def _details(self, issue_id):
        """ComicVine's issue details, cached; raises _Stop when ComicVine can't be asked now."""
        hit = self.cat.cv_issue_cached(issue_id)
        if hit is not None:
            return hit
        if not comicvine.ready(self.cv):
            raise _Stop("tagging needs a ComicVine key (Settings → Library)")
        try:
            d = self.cv.issue(issue_id, priority="bulk")
        except comicvine.ComicVineBusy as e:
            raise _Stop("paused: ComicVine budget (%s)" % e) from None
        self.cat.cache_cv_issue(issue_id, d, self.clock())
        return d

    def _tag_one(self, path, comic_id, issue_id, annual, batch_fn, height=None):
        """Write our ComicInfo.xml into one CBZ. True when written; raises _Stop or _CVDown to stop, ValueError to
        skip this file."""
        try:
            return self._tag_one_(path, comic_id, issue_id, annual, batch_fn, height)
        except (_Stop, _CVDown, ValueError):
            raise
        except comicvine.ComicVineError as e:
            raise _CVDown("ComicVine didn't answer: %s" % e) from None
        except Exception as e:  # noqa: BLE001 - an odd archive or a busy catalogue is this file's problem
            raise ValueError(str(e) or type(e).__name__) from None

    def _tag_one_(self, path, comic_id, issue_id, annual, batch_fn, height):
        details = self._details(issue_id)
        info = self.cat.filing_info(comic_id, issue_id, annual)
        if info is None:
            raise ValueError("its issue isn't in the catalogue")
        with self.lock:
            if not os.path.isfile(path):
                raise ValueError("it isn't there any more")
            try:
                previous = comicinfo.read(path)
                with zipfile.ZipFile(path) as z:
                    pages = sum(1 for n in z.namelist() if library.IMAGE.search(n))
                xml = comicinfo.build(info, details, info.get("count"), pages, info.get("format") or "issues",
                                      datetime.date.fromtimestamp(self.clock()), str(issue_id))
                comicinfo.write(path, xml)
            except (comicinfo.TagError, zipfile.BadZipFile, OSError) as e:
                raise ValueError(str(e)) from None
            self.journal.retag(batch_fn(), path, previous)
            self.lib.note(issue_id, path, height, comic_id, annual)  # the page height is unchanged
        try:
            self.cat.tag_later_done(comic_id, issue_id, annual)
        except Exception:  # noqa: BLE001
            pass
        return True

    def _tag_run(self, comic_id, limit):
        rows = [r for r in self._rows(comic_id, ".cbz") if not self._is_ours(r)][:limit]
        names = self._names()
        self._progress(total=len(rows))
        batch, done, series, problems, stopped = [], 0, [], [], None

        def batch_fn():
            if not batch:
                batch.append(self.journal.batch("tag", "Tagging files"))
            return batch[0]
        for r in rows:
            if batch and self.journal.is_undone(batch[0]):
                stopped = UNDONE
                break
            try:
                self._tag_one(r["path"], r["comic_id"], r["issue_id"], r["annual"], batch_fn, r.get("height"))
            except (_Stop, _CVDown) as e:
                stopped = str(e)
                break
            except ValueError as e:
                problems.append("%s: %s" % (os.path.basename(r["path"]), e))
                continue
            done += 1
            sname = names.get(r["comic_id"], r["comic_id"])
            if sname not in series:
                series.append(sname)
            self._progress(done=done)
        self._finish("tag", batch[0] if batch else None, done, series, problems, stopped)

    # ---------- background ----------
    def tag_later_pass(self, limit: int = 20) -> int:
        """Files filed before ComicVine's details came get their full ComicInfo.xml. How many were tagged."""
        if self.position() < 3:
            return 0
        with self._state:
            if self.running is not None:
                return 0
        batch, n = [], 0

        def batch_fn():
            if not batch:
                batch.append(self.journal.batch("tag", "Tagging files"))
            return batch[0]
        heights = {}
        for row in self.cat.tag_later_take(limit):
            if batch and self.journal.is_undone(batch[0]):
                break
            if not os.path.isfile(row["path"]) or not row["path"].lower().endswith(".cbz"):
                self.cat.tag_later_done(row["comic_id"], row["issue_id"], row["annual"])
                continue
            if row["comic_id"] not in heights:
                heights[row["comic_id"]] = {os.path.normcase(r["path"]): r.get("height")
                                            for r in self.lib.rows_for(row["comic_id"])}
            try:
                self._tag_one(row["path"], row["comic_id"], row["issue_id"], row["annual"], batch_fn,
                              heights[row["comic_id"]].get(os.path.normcase(row["path"])))
                n += 1
            except _Stop:
                break
            except _CVDown as e:  # kept for later, moved to the back so one issue never blocks the rest
                log.info("tag later: %s", e)
                self.cat.tag_later_add(row["comic_id"], row["issue_id"], row["annual"], row["path"], self.clock())
                break
            except ValueError as e:
                log.info("tag later: %s: %s", row["path"], e)
                self.cat.tag_later_done(row["comic_id"], row["issue_id"], row["annual"])
        if batch:
            self.journal.retitle(batch[0], "Tagged %s waiting for ComicVine's details" % _plural(n, "file"))
            self.feed.add("library", "Tagged %s waiting for ComicVine's details" % _plural(n, "file"))
        return n

    def tidy_originals(self, now: float) -> int:
        """Originals kept longer than originals_keep_days go to the Recycle Bin. How many batch folders went."""
        if self.position() < 3:
            return 0
        keep = self._setting("originals_keep_days", 30) * 86400
        n = 0
        for root in self.lib.roots_now():
            folder = os.path.join(root, ORIGINALS)
            try:
                names = os.listdir(folder)
            except OSError:
                continue
            for name in names:
                p = os.path.join(folder, name)
                try:
                    if name.startswith(".") or not os.path.isdir(p) or now - os.path.getmtime(p) < keep:
                        continue
                    self.recycle(p)
                    n += 1
                except Exception as e:  # noqa: BLE001 - the Recycle Bin call is a subprocess
                    log.warning("couldn't move old originals %s to the Recycle Bin: %s", p, e)
        if n:
            self.feed.add("library", "Moved %s of converted originals to the Recycle Bin" % _plural(n, "batch folder"))
        return n

    def start_background(self, sleep=time.sleep):
        def loop():
            last_tidy = 0.0
            while True:
                sleep(BACKGROUND_EVERY)
                try:
                    self.tag_later_pass()
                    if time.time() - last_tidy > 86400:
                        self.tidy_originals(time.time())
                        last_tidy = time.time()
                except Exception:  # noqa: BLE001 - the background pass never dies
                    log.exception("library tools background pass failed")
        threading.Thread(target=loop, name="library-tools-bg", daemon=True).start()
