"""The undo journal: every folder the app makes, file it moves and file it sends to the Recycle Bin, grouped in
batches (one filing, one rename run, ...) that can be undone from the page.

Moves never overwrite. Across drives a file is copied to "<target>.partial" first and only then renamed and the
original removed, so a failure midway leaves the original whole and nothing under the real name."""
import errno
import json
import os
import shutil
import time
import uuid

import store

PARTIAL = ".partial"
KINDS = ("file", "rename", "duplicate", "variant", "edit", "import")
_NOT_SAME_DEVICE = 17  # Windows' ERROR_NOT_SAME_DEVICE


class SourceKept(OSError):
    """The file is in place, but its original couldn't be removed afterwards (a cross-drive move)."""


def _cross_device(e: OSError) -> bool:
    return e.errno == errno.EXDEV or getattr(e, "winerror", None) == _NOT_SAME_DEVICE


def safe_move(src: str, dst: str) -> None:
    """Move a file without ever overwriting dst, and never leave half a file under dst's name."""
    if os.path.exists(dst):
        raise FileExistsError(errno.EEXIST, "%s already exists" % dst, dst)
    try:
        os.rename(src, dst)  # refuses an existing target on Windows
        return
    except OSError as e:
        if not _cross_device(e):
            raise
    part = dst + PARTIAL
    try:
        with open(src, "rb") as fsrc, open(part, "xb") as fdst:
            shutil.copyfileobj(fsrc, fdst, 1 << 20)
        shutil.copystat(src, part)
        if os.path.exists(dst):
            raise FileExistsError(errno.EEXIST, "%s already exists" % dst, dst)
        os.replace(part, dst)
    except BaseException:
        try:
            os.remove(part)
        except OSError:
            pass
        raise
    try:
        os.remove(src)
    except OSError as e:
        raise SourceKept(e.errno, "moved, but the original couldn't be removed: %s" % e, src) from None


class Journal:
    def __init__(self, db_path: str, recycle=None, clock=time.time, revert=None):
        """revert(changes) puts a batch's catalogue edits back in one go and returns a message for each one it
        couldn't (Catalogue.revert_edits, through the editor)."""
        self.db_path, self._recycle, self.clock, self._revert = db_path, recycle, clock, revert
        store.open_db(db_path).close()

    def _conn(self):
        return store.open_db(self.db_path)

    def _add(self, batch, op, src, dst=None):
        c = self._conn()
        try:
            with c:
                c.execute("insert into journal (batch, op, src, dst) values (?, ?, ?, ?)", (batch, op, src, dst))
        finally:
            c.close()

    def entries(self, batch_id: str) -> list:
        """One batch's entries, oldest first."""
        c = self._conn()
        try:
            return [dict(op=op, src=src, dst=dst) for op, src, dst in c.execute(
                "select op, src, dst from journal where batch = ? order by id", (batch_id,))]
        finally:
            c.close()

    def batch(self, kind: str, title: str) -> str:
        if kind not in KINDS:
            raise ValueError("unknown journal batch kind %r" % kind)
        bid = uuid.uuid4().hex[:12]
        c = self._conn()
        try:
            with c:
                c.execute("insert into journal_batches (id, kind, title, at) values (?, ?, ?, ?)",
                          (bid, kind, title, self.clock()))
        finally:
            c.close()
        return bid

    def move(self, batch: str, src: str, dst: str) -> None:
        """Move src to dst (FileExistsError if dst exists), making and journalling any missing folders."""
        if os.path.exists(dst):
            raise FileExistsError(errno.EEXIST, "%s already exists" % dst, dst)
        missing, d = [], os.path.dirname(os.path.abspath(dst))
        while d and not os.path.isdir(d):
            missing.append(d)
            parent = os.path.dirname(d)
            if parent == d:
                break
            d = parent
        for folder in reversed(missing):
            os.mkdir(folder)
            self._add(batch, "mkdir", folder)
        try:
            safe_move(src, dst)
        except SourceKept:
            self._add(batch, "move", src, dst)  # it is in place: journal it so it can be undone
            raise
        self._add(batch, "move", src, dst)

    def recycle(self, batch: str, path: str) -> None:
        rec = self._recycle
        if rec is None:
            from downloads import recycle as rec  # imported late: downloads imports filing, which imports this
        rec(path)
        self._add(batch, "recycle", path)

    def edits(self, batch: str, changes: list) -> None:
        """Journal catalogue edits (each a dict with its old and new value), all in one transaction."""
        c = self._conn()
        try:
            with c:
                c.executemany("insert into journal (batch, op, src, dst) values (?, 'edit', ?, '')",
                              [(batch, json.dumps(ch)) for ch in changes])
        finally:
            c.close()

    def record_edits(self, c, title: str, changes: list) -> str:
        """An edit batch and its entries, written on c inside the caller's transaction (the edit's own)."""
        bid = uuid.uuid4().hex[:12]
        c.execute("insert into journal_batches (id, kind, title, at) values (?, 'edit', ?, ?)", (bid, title, self.clock()))
        c.executemany("insert into journal (batch, op, src, dst) values (?, 'edit', ?, '')",
                      [(bid, json.dumps(ch)) for ch in changes])
        return bid

    def kind_of(self, batch_id: str):
        c = self._conn()
        try:
            r = c.execute("select kind from journal_batches where id = ?", (batch_id,)).fetchone()
            return r[0] if r else None
        finally:
            c.close()

    def batches(self, limit: int = 100) -> list:
        c = self._conn()
        try:
            out = []
            for bid, kind, title, at, undone in c.execute(
                    "select id, kind, title, at, undone_at from journal_batches order by at desc, rowid desc limit ?",
                    (limit,)).fetchall():
                entries = [dict(op=op, src=src, dst=dst, **({"change": json.loads(src)} if op == "edit" else {}))
                           for op, src, dst in c.execute(
                               "select op, src, dst from journal where batch = ? order by id", (bid,))]
                out.append(dict(id=bid, kind=kind, title=title, at=at, undone_at=undone, entries=entries))
            return out
        finally:
            c.close()

    def undo(self, batch_id: str) -> list:
        """Reverse a batch, newest entry first. Returns what couldn't be undone, said for Frank."""
        c = self._conn()
        try:
            r = c.execute("select undone_at from journal_batches where id = ?", (batch_id,)).fetchone()
            if r is None:
                raise KeyError(batch_id)
            if r[0] is not None:
                raise ValueError("already undone")
            entries = c.execute("select op, src, dst from journal where batch = ? order by id desc",
                                (batch_id,)).fetchall()
        finally:
            c.close()
        problems, edits = [], []
        for op, src, dst in entries:
            if op == "move":
                if os.path.isfile(dst) and not os.path.exists(src):
                    try:
                        os.makedirs(os.path.dirname(src), exist_ok=True)
                        safe_move(dst, src)
                    except OSError as e:
                        problems.append("Couldn't move %s back to %s: %s" % (dst, src, e))
                else:
                    problems.append("%s has changed since; left as it is" % dst)
            elif op == "mkdir":
                try:
                    os.rmdir(src)  # only an empty folder goes
                except OSError:
                    pass
            elif op == "recycle":
                problems.append("Restore %s from the Recycle Bin" % src)
            elif op == "edit":
                edits.append(json.loads(src))  # newest first; put back together, in one transaction
        if edits:
            if self._revert is None:
                return problems + ["Can't undo catalogue edits here"]
            try:
                problems += [m for m in self._revert(edits) if m]
            except Exception as e:  # nothing went back: leave the batch to be undone again
                return problems + ["Couldn't undo the edits: %s. Nothing was changed; try again." % e]
        c = self._conn()
        try:
            with c:
                c.execute("update journal_batches set undone_at = ? where id = ?", (self.clock(), batch_id))
        finally:
            c.close()
        return problems
