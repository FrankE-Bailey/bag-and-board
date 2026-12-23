"""Catalogue editing (switchover position 3): issue Wanted/Skipped, pause, skip annuals, and series details.

Every action is checked, written through the catalogue (which also locks out the Mylar sync), and journalled as
one "edit" batch that Filing history can undo.
"""
import os
import re
import threading

from catalogue import FORMATS, PAUSED, TRADES_SETTINGS, CatalogueError
from library_index import _key

CLOSED = "Editing opens at position 3"
FLAGS = ("paused", "skip_annuals", "trades")
DETAILS = ("name", "year", "publisher", "location", "format")
LABELS = dict(name="name", year="start year", publisher="publisher", location="folder", format="format")
TRADES_WORDS = dict(off="off", show="shown", collect="collected")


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
            batch = []
            title = lambda ch: "%s %d issue%s of %s" % (status, len(ch), "" if len(ch) == 1 else "s", label)
            try:
                changes = self.cat.set_issue_status(comic_id, keys, status, journal=self._journal(batch, title))
            except CatalogueError as e:
                raise EditError(400, str(e)) from e
            return {"changed": len(changes), "batch": batch[0] if batch else None}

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
            batch = []
            try:
                changes = self.cat.set_series_fields(comic_id, fields,
                                                     journal=self._journal(batch, lambda ch: self._title(label, ch)))
            except CatalogueError as e:
                raise EditError(400, str(e)) from e
            if any(ch["field"] in ("location", "name") for ch in changes):
                self.wake()  # the index re-matches files to the series' new folder or name
            return {"series": self.cat.series_detail(comic_id), "batch": batch[0] if batch else None}

    def revert(self, changes: list) -> list:
        """Journal.undo's revert: puts a batch's changes back in one transaction, and re-matches the library after
        a folder or name went back. Returns a message per change left as it is."""
        results = self.cat.revert_edits(changes)
        if any(m is None and ch.get("kind") == "series" and ch.get("field") in ("location", "name")
               for ch, m in zip(changes, results)):
            self.wake()
        return [m for m in results if m]

    # --- helpers ---------------------------------------------------------
    def _open(self, comic_id):
        if self.position() < 3:
            raise EditError(409, CLOSED)
        if self.cat.series_detail(comic_id) is None:
            raise EditError(404, "No such series")
        return self.cat.series_label(comic_id)

    def _journal(self, out, title):
        """The catalogue's journal callback: the batch is written in the edit's own transaction; its id lands in out."""
        return lambda c, changes: out.append(self.journal.record_edits(c, title(changes), changes))

    def _fields(self, comic_id, body) -> dict:
        out = {}
        for k, v in body.items():
            if k == "trades":
                if v not in TRADES_SETTINGS:
                    raise EditError(400, "Trades must be off, show or collect")
                out[k] = v
            elif k == "format":
                if v not in FORMATS:
                    raise EditError(400, "Format must be one of %s" % ", ".join(FORMATS))
                out[k] = v
            elif k in FLAGS:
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
        for cid, name, loc, *_ in self.cat.index_inputs()[0]:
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
            elif f == "trades":
                parts.append("Trades %s for %s" % (TRADES_WORDS[new], label))
        details = [LABELS[ch["field"]] for ch in changes if ch["field"] in LABELS]
        if details:
            parts.append("Edited %s: %s" % (label, ", ".join(details)))
        return "; ".join(parts)
