"""The drop folder: put comics in one folder and they are filed into the library by themselves.

Every couple of minutes each comic file in the folder (and its subfolders) that has sat unchanged since the last
look is matched by its name: the series by name and year, then the issue by number, the way library files are
matched. A match is filed like a download (moved and renamed, never repacked; undoable in Filing history). A file
that can't be placed, or isn't better than the copy you have, stays where it is with the reason, and shows on the
Import page to match by hand, try again or set aside.

What was learned about such a file is remembered (over restarts too), and it is tried again only when something it
rested on changes: the file itself; for one with no match, the catalogue; for a duplicate, your copy. A damaged file
waits until it is replaced."""
import logging
import os
import threading
import time

import activity
from catalogue import CatalogueError
from library_index import SeriesIndex, _key, _parse, is_comic, match_in_series, skip_dir
from unmatched import _candidates, _norm

log = logging.getLogger(__name__)

EVERY = 120   # seconds between looks
RETRY_PROBLEM = 6 * 3600  # a trouble that may pass (a locked file, a full disk) is tried again this much later
ASIDE = "_Unmatchable"    # in the drop folder: files set aside, never looked at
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
        self.lock = threading.Lock()  # one scan at a time; held while files are checked, which can take minutes
        self._mem = threading.Lock()  # guards the four below, only ever briefly
        self._wake = threading.Event()
        self._seen = {}     # key -> ((size, mtime), first seen at)
        self._known = None  # key -> what is remembered (catalogue.DROP_COLS), loaded when first needed
        self._again = set()  # keys to try again whatever is remembered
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
            dirs[:] = sorted(d for d in dirs if not d.startswith(".") and not skip_dir(d)
                             and not (top == folder and d.lower() == ASIDE.lower()))
            for n in sorted(names):
                if is_comic(n) and not n.startswith("."):
                    yield os.path.join(top, n)

    # ---------- what is remembered ----------

    def _memory(self) -> dict:
        """The remembered files, by key. Call with self._mem held."""
        if self._known is None:
            try:
                self._known = {r["key"]: r for r in self.cat.drop_files()}
            except CatalogueError as e:
                log.warning("couldn't read what is known about the drop folder: %s", e)
                return {}
        return self._known

    def _forget(self, keys):
        with self._mem:
            known = self._memory()
            keys = [k for k in keys if known.pop(k, None) is not None or k in self._again]
            self._again.difference_update(keys)
        if keys:
            try:
                self.cat.drop_forget(keys)
            except CatalogueError as e:
                log.warning("couldn't forget %d drop folder files: %s", len(keys), e)

    def _remember(self, path, sig, kind, reason, target, basis):
        key = _key(path)
        cid, iid, annual = target
        row = dict(key=key, path=path, size=sig[0], mtime=sig[1], kind=kind, reason=reason, comic_id=cid, issue_id=iid,
                   annual=1 if annual else 0, basis=basis, tried_at=self.clock())
        with self._mem:
            old = self._memory().get(key)
            self._memory()[key] = row
            self._again.discard(key)
        try:
            self.cat.drop_remember(row)
        except CatalogueError as e:
            log.warning("couldn't remember %s: %s", path, e)
        if not old or old["reason"] != reason:
            self.feed.add("drop", "%s left in the drop folder: %s" % (row["path"].rpartition(os.sep)[2], reason))

    def _facts(self, target) -> str:
        """What a file's name was compared with: changes when the issue or its series does."""
        return repr(self.cat.filing_info(*target))

    def _basis(self, kind, target, signature) -> str:
        if kind == "duplicate":
            return self.filer.copies(*target)
        if kind == "mismatch":
            return signature + "|" + self._facts(target)
        return signature if kind == "unmatched" else ""

    def _settled(self, row, signature, now) -> bool:
        """Whether what is remembered still holds, so the file needs no other try."""
        if row["kind"] == "damaged":
            return True
        if row["kind"] == "problem":
            return now - row["tried_at"] < RETRY_PROBLEM
        return row["basis"] == self._basis(row["kind"], (row["comic_id"], row["issue_id"], row["annual"]), signature)

    # ---------- looking ----------

    def scan(self) -> dict:
        """One look at the folder: file what has settled and can be placed. {filed, waiting}."""
        with self.lock:
            folder = self.folder()
            if folder is None:
                self._seen.clear()
                return {"filed": 0, "waiting": 0}
            now, filed, present, index, signature = self.clock(), 0, set(), None, self.cat.match_signature()
            for path in self._files(folder):
                key = _key(path)
                try:
                    st = os.stat(path)
                except OSError:
                    continue
                present.add(key)
                sig = (st.st_size, int(st.st_mtime))
                with self._mem:
                    row = self._memory().get(key)
                    again = key in self._again
                if row and (row["size"], row["mtime"]) != sig:
                    row = None  # replaced since: as good as new
                if row is None:
                    seen = self._seen.get(key)
                    if seen is None or seen[0] != sig:
                        self._seen[key] = (sig, now)  # new or still changing: look again next time
                        continue
                    if now - seen[1] < self.settle:
                        continue
                elif not again and self._settled(row, signature, now):
                    continue
                if index is None:
                    index = self._index()
                cid, iid, annual, reason = place(os.path.basename(path), index[0], index[1], self._issue_year)
                target, kind = (cid, iid, annual), "unmatched"
                if iid is not None:
                    if (row and not again and row["kind"] == "mismatch"
                            and target == (row["comic_id"], row["issue_id"], row["annual"])
                            and row["basis"].partition("|")[2] == self._facts(target)):
                        # the catalogue changed, but not for this file: no need to read the archive again
                        self._remember(path, sig, "mismatch", row["reason"], target, self._basis("mismatch", target, signature))
                        continue
                    out = self.filer.file_loose(path, cid, iid, bool(annual), source="drop folder")
                    if out.state == "filed":
                        filed += 1
                        self._gone(key)
                        continue
                    if not os.path.isfile(path):  # matched by hand or set aside while it waited its turn
                        self._gone(key)
                        continue
                    reason, kind = out.message, out.kind
                self._remember(path, sig, kind, reason, target, self._basis(kind, target, signature))
            with self._mem:
                gone = [k for k in list(self._memory()) + list(self._again) if k not in present]
            self._forget(gone)
            for k in set(self._seen) - present:
                self._seen.pop(k, None)
            self.last = now
            return {"filed": filed, "waiting": len(self.waiting())}

    def _gone(self, key):
        self._seen.pop(key, None)
        self._forget([key])

    def waiting(self) -> list:
        """The files that couldn't be filed, with why; a scan under way doesn't hold this up."""
        folder = self.folder()
        if folder is None:
            return []
        inside = _key(folder).rstrip("\\/") + os.sep
        with self._mem:
            rows = [dict(r, trying=r["key"] in self._again) for r in self._memory().values()
                    if r["key"].startswith(inside)]
        return [dict({k: r[k] for k in ("path", "size", "reason", "kind", "tried_at", "trying")},
                     name=os.path.basename(r["path"])) for r in sorted(rows, key=lambda r: r["path"].lower())]

    # ---------- by hand ----------

    def _own(self, path) -> str:
        """The drop folder, once path is known to be a comic in it that isn't set aside. DropError otherwise."""
        folder = self.folder()
        if not isinstance(path, str) or folder is None:
            raise DropError(400, "There's no drop folder set")
        me, inside = _key(os.path.abspath(path)), _key(os.path.abspath(folder)).rstrip("\\/") + os.sep
        if not me.startswith(inside) or not is_comic(path):
            raise DropError(400, "That isn't a comic in the drop folder")
        if me.startswith(inside + os.path.normcase(ASIDE) + os.sep):
            raise DropError(400, "That file is set aside: undo that in Filing history first")
        if not os.path.isfile(path):
            raise DropError(404, "That file isn't in the drop folder any more")
        return folder

    def assign(self, path, comic_id, issue_id, annual) -> dict:
        """File a waiting file as the issue you picked."""
        self._own(path)
        out = self.filer.file_loose(path, comic_id, issue_id, bool(annual), source="drop folder", trust=True)
        if out.state == "filed":
            self._gone(_key(path))
        else:
            if os.path.isfile(path):
                st, target = os.stat(path), (comic_id, issue_id, 1 if annual else 0)
                self._remember(path, (st.st_size, int(st.st_mtime)), out.kind, out.message, target,
                               self._basis(out.kind, target, ""))
            raise DropError(409, out.message)
        return {"state": out.state, "message": out.message, "paths": out.paths}

    def retry(self, paths=None) -> dict:
        """Try these waiting files (all of them, given none) again in the background. {trying}."""
        want = None if paths is None else {_key(p) for p in paths}
        waiting = {_key(w["path"]) for w in self.waiting()}
        keys = waiting if want is None else waiting & want
        with self._mem:
            self._again |= keys
        self.wake()
        return {"trying": len(keys)}

    def set_aside(self, paths) -> dict:
        """Move files into the drop folder's _Unmatchable folder, out of sight; undoable from Filing history."""
        if not paths:
            raise DropError(400, "No files were given")
        for p in paths:
            folder = self._own(p)
        moved, problems = self.filer.set_aside(list(paths), os.path.join(folder, ASIDE))
        for p in moved:
            self._gone(_key(p))
        return {"moved": len(moved), "problems": problems}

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
