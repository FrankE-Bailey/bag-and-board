"""Catalogue editing (switchover position 3): issue Wanted/Skipped, pause, skip annuals, and series details.

Every action is checked, written through the catalogue (which also locks out the Mylar sync), and journalled as
one "edit" batch that Filing history can undo.
"""
import os
import re
import threading

from catalogue import PAUSED, CatalogueError
from library_index import _key

CLOSED = "Editing opens at position 3"
FLAGS = ("paused", "skip_annuals")
DETAILS = ("name", "year", "publisher", "location")
LABELS = dict(name="name", year="start year", publisher="publisher", location="folder")


class EditError(Exception):
    """An edit refused, with the HTTP status to answer and a message for Frank."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


class Editor:
    def __init__(self, cat, journal, position, roots, wake=lambda: None):
        self.cat, self.journal, self.position, self.roots, self.wake = cat, journal, position, roots, wake
        self.lock = threading.Lock()  # one edit at a time, so two folder edits can't both pass the shared check

    # --- issues ----------------------------------------------------------
    def set_issues(self, comic_id: str, keys: list, status: str) -> dict:
        if status not in ("Wanted", "Skipped"):
            raise EditError(400, "status must be Wanted or Skipped")
        if not keys:
            raise EditError(400, "No issues given")
        with self.lock:
            label = self._open(comic_id)
            try:
                changes = self.cat.set_issue_status(comic_id, keys, status)
            except CatalogueError as e:
                raise EditError(400, str(e)) from e
            n = len(changes)
            batch = self._journal(changes, "%s %d issue%s of %s" % (status, n, "" if n == 1 else "s", label))
            return {"changed": n, "batch": batch}

    # --- series ----------------------------------------------------------
    def set_series(self, comic_id: str, body: dict) -> dict:
        if not isinstance(body, dict) or not body:
            raise EditError(400, "Nothing to change")
        unknown = [k for k in body if k not in FLAGS + DETAILS]
        if unknown:
            raise EditError(400, "%s can't be edited" % ", ".join(unknown))
        if any(k in FLAGS for k in body) and any(k in DETAILS for k in body):
            raise EditError(400, "One kind of change at a time: pause and annuals, or details")
        with self.lock:
            label = self._open(comic_id)
            fields = self._fields(comic_id, body)
            try:
                changes = self.cat.set_series_fields(comic_id, fields)
            except CatalogueError as e:
                raise EditError(400, str(e)) from e
            batch = self._journal(changes, self._title(label, changes))
            if any(ch["field"] in ("location", "name") for ch in changes):
                self.wake()  # the index re-matches files to the series' new folder or name
            return {"series": self.cat.series_detail(comic_id), "batch": batch}

    def revert(self, change: dict):
        """Journal.undo's revert: puts one change back, and re-matches the library after a folder or name."""
        msg = self.cat.revert_edit(change)
        if msg is None and change.get("kind") == "series" and change.get("field") in ("location", "name"):
            self.wake()
        return msg

    # --- helpers ---------------------------------------------------------
    def _open(self, comic_id):
        if self.position() < 3:
            raise EditError(409, CLOSED)
        if self.cat.series_detail(comic_id) is None:
            raise EditError(404, "No such series")
        return self.cat.series_label(comic_id)

    def _journal(self, changes, title):
        if not changes:
            return None
        batch = self.journal.batch("edit", title)
        self.journal.edits(batch, changes)
        return batch

    def _fields(self, comic_id, body) -> dict:
        out = {}
        for k, v in body.items():
            if k in FLAGS:
                if not isinstance(v, bool):
                    raise EditError(400, "%s must be true or false" % k)
                out["status" if k == "paused" else k] = (PAUSED if v else "Active") if k == "paused" else v
            elif k == "name":
                v = v.strip() if isinstance(v, str) else ""
                if not 1 <= len(v) <= 200:
                    raise EditError(400, "The name must be 1 to 200 characters")
                out[k] = v
            elif k == "year":
                v = str(v).strip() if isinstance(v, (str, int)) and not isinstance(v, bool) else None
                if v is None or (v and not (re.fullmatch(r"\d{4}", v) and 1900 <= int(v) <= 2100)):
                    raise EditError(400, "The start year must be a year from 1900 to 2100, or empty")
                out[k] = v or None
            elif k == "publisher":
                v = v.strip() if isinstance(v, str) else None
                if v is None or len(v) > 100:
                    raise EditError(400, "The publisher must be up to 100 characters")
                out[k] = v or None
            else:
                out[k] = self._folder(comic_id, v)
        return out

    def _folder(self, comic_id, v):
        if not isinstance(v, str) or not v.strip():
            raise EditError(400, "Choose a folder")
        path = os.path.normpath(v.strip())
        if not os.path.isdir(path):
            raise EditError(400, "%s isn't a folder" % path)
        mine = _key(path)
        under = False
        for root in self.roots():
            r = _key(root)
            try:
                if mine != r and os.path.commonpath([mine, r]) == r:
                    under = True
            except ValueError:  # another drive
                pass
        if not under:
            raise EditError(400, "The folder must be inside a library folder")
        for cid, name, loc in self.cat.index_inputs()[0]:
            if cid != comic_id and loc and _key(loc) == mine:
                raise EditError(409, "%s already uses that folder" % self.cat.series_label(cid))
        cur = self.cat.series_detail(comic_id)["location"]
        return cur if cur and _key(cur) == mine else path  # the same folder spelled differently: no change

    @staticmethod
    def _title(label, changes):
        parts = []
        for ch in changes:
            f, new = ch["field"], ch["new"]
            if f == "status":
                parts.append("%s %s" % ("Paused" if new == PAUSED else "Resumed", label))
            elif f == "skip_annuals":
                parts.append(("Skipping annuals of %s" if new else "Wanting annuals of %s") % label)
        details = [LABELS[ch["field"]] for ch in changes if ch["field"] in LABELS]
        if details:
            parts.append("Edited %s: %s" % (label, ", ".join(details)))
        return "; ".join(parts)
