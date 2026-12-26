"""The drop folder: put comics in one folder and they are filed into the library by themselves.

Every couple of minutes each comic file in the folder (and its subfolders) that has sat unchanged since the last
look is matched by its name: the series by name and year, then the issue by number, the way library files are
matched. A match is filed like a download (moved and renamed, never repacked; undoable in Filing history). A file
that can't be placed, or isn't better than the copy you have, stays where it is with the reason, and shows on the
Import page to match by hand."""
import logging
import os
import threading
import time

import activity
from library_index import SeriesIndex, _key, _parse, is_comic, match_in_series, skip_dir
from unmatched import _candidates, _norm

log = logging.getLogger(__name__)

EVERY = 120   # seconds between looks
SETTLE = 60   # a file must sit unchanged this long (across two looks) before it is filed: it may still be copying


class DropError(Exception):
    def __init__(self, status: int, msg: str):
        super().__init__(msg)
        self.status = status


def check_folder(folder: str, roots, staging) -> str:
    """The drop folder setting as saved: "" (none), or a full path to a folder that exists and is neither inside
    nor around a library folder or staging (those are the library's own). ValueError says why not."""
    folder = (folder or "").strip()
    if not folder:
        return ""
    if not os.path.isabs(folder) or len(folder) > 240:
        raise ValueError("The drop folder must be a full path, like D:\\Comics to file")
    if not os.path.isdir(folder):
        raise ValueError("There's no folder at %s" % folder)
    me = os.path.normcase(os.path.abspath(folder))
    for other in list(roots) + [staging]:
        if not other:
            continue
        them = os.path.normcase(os.path.abspath(other))
        try:
            common = os.path.commonpath([me, them])
        except ValueError:  # another drive
            continue
        if common in (me, them):
            raise ValueError("The drop folder can't be inside or around %s: pick a folder of its own" % other)
    return folder


def place(name: str, idx: SeriesIndex, series: dict, issue_year):
    """(comic_id, issue_id, annual, None) for a loose file of this name, or (None, None, None, reason).
    The series is found by name (and year, as a folder is); where several series share the name, the one that
    has this issue, or whose issue is from the file's year, wins."""
    p = _parse(name)
    if not p or not p.series:
        return None, None, None, "can't read a series name from the file name"
    norm = _norm(p.series)
    year = str(p.year) if p.year else None
    cands = _candidates(norm, "", year, None, series) if norm else []
    if not cands:
        return None, None, None, "no series called %s" % p.series
    hits, first_reason = [], None
    for cid in cands:
        _c, iid, annual, _how, reason = match_in_series(name, cid, idx)
        if iid is None:
            first_reason = first_reason or reason
        else:
            hits.append((cid, iid, annual))
    if not hits:
        return None, None, None, first_reason
    if len(hits) > 1 and p.year:
        near = [h for h in hits if (issue_year(*h) or -99) in (p.year - 1, p.year, p.year + 1)]
        if near:
            hits = near
    if len(hits) > 1:
        what = ("annual #%s" if hits[0][2] else "#%s") % (p.issue or "?")
        return None, None, None, "%s is in %d series called %s: match it by hand" % (what, len(hits), p.series)
    cid, iid, annual = hits[0]
    return cid, iid, annual, None


class DropFolder:
    def __init__(self, cat, filer, folder_fn, feed=None, clock=time.time, settle: float = SETTLE,
                 every: float = EVERY):
        self.cat, self.filer, self.folder_fn = cat, filer, folder_fn
        self.feed = feed or activity.FEED
        self.clock, self.settle, self.every = clock, settle, every
        self.lock = threading.Lock()
        self._wake = threading.Event()
        self._seen = {}     # key -> ((size, mtime), first seen at)
        self._waiting = {}  # key -> {path, name, size, reason, sig, placed}
        self.last = None

    def folder(self):
        f = self.folder_fn()
        return f if f and os.path.isdir(f) else None

    def _issue_year(self, comic_id, issue_id, annual):
        info = self.cat.filing_info(comic_id, issue_id, annual)
        return info.get("year") if info else None

    def _index(self):
        rows = self.cat.index_inputs()
        info = self.cat.comics_info()
        series = {cid: {"name": i["name"], "year": i["year"], "publisher": i["publisher"], "location": None}
                  for cid, i in info.items()}
        for cid, _name, location, *_ in rows[0]:
            if cid in series:
                series[cid]["location"] = location
        return SeriesIndex.build(*rows), series

    def _files(self, folder):
        for top, dirs, names in os.walk(folder):
            dirs[:] = sorted(d for d in dirs if not d.startswith(".") and not skip_dir(d))
            for n in sorted(names):
                if is_comic(n) and not n.startswith("."):
                    yield os.path.join(top, n)

    def scan(self) -> dict:
        """One look at the folder: file what has settled and can be placed. {filed, waiting}."""
        with self.lock:
            folder = self.folder()
            if folder is None:
                self._seen.clear()
                self._waiting.clear()
                return {"filed": 0, "waiting": 0}
            now, filed, present, index = self.clock(), 0, set(), None
            for path in self._files(folder):
                key = _key(path)
                try:
                    st = os.stat(path)
                except OSError:
                    continue
                present.add(key)
                sig = (st.st_size, int(st.st_mtime))
                seen = self._seen.get(key)
                if seen is None or seen[0] != sig:
                    self._seen[key] = (sig, now)  # new or still changing: look again next time
                    continue
                if now - seen[1] < self.settle:
                    continue
                w = self._waiting.get(key)
                if w and w["sig"] == sig and w["placed"]:
                    continue  # placed but held by filing (not better, already filed): unchanged, so still held
                if index is None:
                    index = self._index()
                cid, iid, annual, reason = place(os.path.basename(path), index[0], index[1], self._issue_year)
                placed = iid is not None
                if placed:
                    out = self.filer.file_loose(path, cid, iid, bool(annual), source="drop folder")
                    if out.state == "filed":
                        filed += 1
                        self._waiting.pop(key, None)
                        self._seen.pop(key, None)
                        continue
                    reason = out.message
                self._wait(key, path, st.st_size, sig, reason, placed)
            for gone in set(self._waiting) - present:
                del self._waiting[gone]
            for gone in set(self._seen) - present:
                del self._seen[gone]
            self.last = now
            return {"filed": filed, "waiting": len(self._waiting)}

    def _wait(self, key, path, size, sig, reason, placed):
        old = self._waiting.get(key)
        if not old or old["reason"] != reason:
            self.feed.add("drop", "%s left in the drop folder: %s" % (os.path.basename(path), reason))
        self._waiting[key] = {"path": path, "name": os.path.basename(path), "size": size, "reason": reason,
                              "sig": sig, "placed": placed}

    def waiting(self) -> list:
        with self.lock:
            return [{k: w[k] for k in ("path", "name", "size", "reason")}
                    for w in sorted(self._waiting.values(), key=lambda w: w["path"].lower())]

    def assign(self, path, comic_id, issue_id, annual) -> dict:
        """File a waiting file as the issue you picked."""
        folder = self.folder()
        if not isinstance(path, str) or folder is None:
            raise DropError(400, "There's no drop folder set")
        me = os.path.normcase(os.path.abspath(path))
        inside = os.path.normcase(os.path.abspath(folder))
        try:
            ok = os.path.commonpath([me, inside]) == inside and me != inside
        except ValueError:
            ok = False
        if not ok or not is_comic(path):
            raise DropError(400, "That isn't a comic in the drop folder")
        if not os.path.isfile(path):
            raise DropError(404, "That file isn't in the drop folder any more")
        out = self.filer.file_loose(path, comic_id, issue_id, bool(annual), source="drop folder", trust=True)
        with self.lock:
            key = _key(path)
            if out.state == "filed":
                self._waiting.pop(key, None)
                self._seen.pop(key, None)
            else:
                st = os.stat(path)
                self._wait(key, path, st.st_size, (st.st_size, int(st.st_mtime)), out.message, True)
        if out.state != "filed":
            raise DropError(409, out.message)
        return {"state": out.state, "message": out.message, "paths": out.paths}

    def wake(self):
        self._wake.set()

    def start(self):
        threading.Thread(target=self._loop, name="drop-folder", daemon=True).start()

    def _loop(self):
        while True:
            try:
                self.scan()
            except Exception:  # noqa: BLE001 - a bad pass must not end the loop
                log.exception("drop folder pass failed")
            self._wake.wait(self.every)
            self._wake.clear()
