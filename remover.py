"""Removing a series: out of the catalogue, and its files to the Recycle Bin when asked.

Only the files the library has matched to the series go (its issues, trades and variant covers); anything else
in its folder stays, and a folder goes only once it is empty. If any file can't go, the series stays in the
catalogue, so no file is ever left that nothing tracks."""
import json
import os
import threading

from library_index import _folder_of, _key


class RemoveRefused(ValueError):
    pass


def _inside(path: str, roots) -> bool:
    k = _key(path)
    return any(k.startswith(r.rstrip("\\/") + os.sep) for r in roots)


class SeriesRemover:
    def __init__(self, cat, lib, journal, roots, busy, feed=None):
        """roots() lists the library folders; busy(comic_id) says a download for the series isn't filed yet."""
        self.cat, self.lib, self.journal, self.roots, self.busy, self.feed = cat, lib, journal, roots, busy, feed
        self._lock = threading.Lock()

    def _plan(self, cid):
        d = self.cat.series_detail(cid)
        if d is None:
            raise KeyError(cid)
        files = sorted((r for r in self.lib.rows_for(cid) if r.get("issue_id")), key=lambda r: r["path"].lower())
        folders = {_key(_folder_of(r["path"])): _folder_of(r["path"]) for r in files}  # key -> the folder as named
        if d.get("location"):
            folders[_key(d["location"])] = d["location"]
        keys = {r["key"] for r in files}
        kept = sorted((r["path"] for r in self.lib.rows_for()
                       if r["key"] not in keys and _key(_folder_of(r["path"])) in folders), key=str.lower)
        return d, files, kept, folders

    @staticmethod
    def _label(d):
        return "%s (%s)" % (d["name"], d["year"]) if d.get("year") else d["name"]

    def preview(self, cid) -> dict:
        d, files, kept, _ = self._plan(cid)
        return dict(comic_id=cid, name=d["name"], year=d.get("year"), folder=d.get("location"), files=len(files),
                    bytes=sum(r.get("size") or 0 for r in files), kept=kept, busy=bool(self.busy(cid)))

    def remove(self, cid, delete_files: bool) -> dict:
        """{"removed", "recycled", "problems", "kept"}: problems said for Frank."""
        with self._lock:
            d, files, kept, folders = self._plan(cid)
            if self.busy(cid):
                raise RemoveRefused("A download for this series hasn't been filed yet; cancel it or let it finish first")
            label = self._label(d)
            roots = [_key(r) for r in self.roots()]
            if delete_files:
                outside = [r["path"] for r in files if not _inside(r["path"], roots)]
                if outside:
                    return dict(removed=False, recycled=0, kept=kept, problems=[
                        "%s isn't inside a library folder; left as it is" % p for p in outside] + [
                        "Nothing was removed"])
            batch = self.journal.batch("remove", "Removed %s%s" % (label, " and its files" if delete_files else ""))
            gone, problems = [], []
            if delete_files:
                for r in files:
                    if not os.path.exists(r["path"]):
                        gone.append(r)
                        continue
                    try:
                        self.journal.recycle(batch, r["path"])
                        gone.append(r)
                    except Exception as e:  # noqa: BLE001 - the Recycle Bin's own failures too; the rest still go
                        problems.append("Couldn't send %s to the Recycle Bin: %s" % (r["path"], e))
                self.lib.forget([r["key"] for r in gone])
                if problems:
                    self._say("Remove %s: %d files to the Recycle Bin, %d couldn't go; the series stays"
                              % (label, len(gone), len(problems)), "error")
                    return dict(removed=False, recycled=len(gone), kept=kept,
                                problems=problems + ["The series is still here; close whatever has those files "
                                                     "open and remove it again"])
            self.cat.remove_series(cid)
            self.journal.removed(batch, cid, label)
            if delete_files:
                self._tidy({os.path.dirname(r["path"]) for r in gone}, roots)
            for f in sorted(folders.values(), key=str.lower):
                if os.path.isdir(f):
                    self.lib.rematch(f)
            self.lib.wake()
            self._say("Removed %s%s" % (label, " and sent %d files to the Recycle Bin" % len(gone) if delete_files else ""))
            return dict(removed=True, recycled=len(gone), problems=[], kept=kept)

    @staticmethod
    def _tidy(dirs, roots):
        """Empty folders the files left go: a variants folder, then its series folder; never a library root."""
        todo = set(dirs)
        while todo:
            d = max(todo, key=len)  # deepest first
            todo.discard(d)
            k = _key(d)
            if k in roots or not any(k.startswith(r.rstrip("\\/") + os.sep) for r in roots):
                continue
            try:
                if os.path.isdir(d) and not os.listdir(d):
                    os.rmdir(d)
                    parent = os.path.dirname(d)
                    if parent in dirs or any(_key(x) == _key(d) for x in dirs):
                        todo.add(parent)
            except OSError:
                pass

    def _say(self, msg, level="info"):
        if self.feed is not None:
            self.feed.add("library", msg, level=level)
