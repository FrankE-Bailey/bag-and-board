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

ADDED = "a picture you added"  # a new file's source when it came from no other file

PARTIAL = ".partial"
KINDS = ("file", "rename", "duplicate", "variant", "edit", "import", "remove", "aside", "covers", "replace")
_NOT_SAME_DEVICE = 17  # Windows' ERROR_NOT_SAME_DEVICE


class UndoRefused(ValueError):
    """A batch that can't be undone yet (said for Frank); nothing was changed."""


class SourceKept(OSError):
    """The file is in place, but its original couldn't be removed afterwards (a cross-drive move)."""


def _cross_device(e: OSError) -> bool:
    return e.errno == errno.EXDEV or getattr(e, "winerror", None) == _NOT_SAME_DEVICE


def rename_new(src: str, dst: str) -> None:
    """Rename a file to a name that isn't taken: FileExistsError if it is, even if it was taken a moment ago."""
    if os.name == "nt":
        os.rename(src, dst)  # refuses an existing target
        return
    try:
        os.link(src, dst)  # elsewhere rename replaces the target without a word; a second name never does
    except FileExistsError:
        raise
    except OSError as e:
        if _cross_device(e):
            raise
        if os.path.lexists(dst):  # a drive without hard links (exFAT, some shares): look, then rename
            raise FileExistsError(errno.EEXIST, "%s already exists" % dst, dst) from None
        os.rename(src, dst)
        return
    try:
        os.unlink(src)
    except OSError:
        os.unlink(dst)  # back to one name, the one it had
        raise


def safe_move(src: str, dst: str) -> None:
    """Move a file without ever overwriting dst, and never leave half a file under dst's name."""
    if os.path.exists(dst):
        raise FileExistsError(errno.EEXIST, "%s already exists" % dst, dst)
    try:
        rename_new(src, dst)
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
        rename_new(part, dst)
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


def _same_bytes(a: str, b: str) -> bool:
    with open(a, "rb") as fa, open(b, "rb") as fb:
        while True:
            x, y = fa.read(1 << 20), fb.read(1 << 20)
            if x != y:
                return False
            if not x:
                return True


def safe_copy(src: str, dst: str) -> None:
    """Copy a file without ever overwriting dst: to "<dst>.partial", checked byte for byte, then renamed."""
    if os.path.exists(dst):
        raise FileExistsError(errno.EEXIST, "%s already exists" % dst, dst)
    part = dst + PARTIAL
    try:
        with open(src, "rb") as fsrc, open(part, "xb") as fdst:
            shutil.copyfileobj(fsrc, fdst, 1 << 20)
        shutil.copystat(src, part)
        if not _same_bytes(src, part):
            raise OSError(errno.EIO, "the copy of %s didn't match it" % src, src)
        if os.path.exists(dst):
            raise FileExistsError(errno.EEXIST, "%s already exists" % dst, dst)
        rename_new(part, dst)
    except BaseException:
        try:
            os.remove(part)
        except OSError:
            pass
        raise


class Journal:
    # set by the importer: unimport({"comic_id", "folder"}) takes an imported series out and returns problems;
    # check_undo(batch_id, entries) returns why a batch can't be undone yet, or None
    unimport = None
    check_undo = None
    # set by the importer too: unimport_many([{"comic_id", "folder"}, ...]) for a batch of many series at once
    unimport_many = None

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

    def _make_folders(self, batch: str, dst: str) -> None:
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

    def move(self, batch: str, src: str, dst: str) -> None:
        """Move src to dst (FileExistsError if dst exists), making and journalling any missing folders."""
        if os.path.exists(dst):
            raise FileExistsError(errno.EEXIST, "%s already exists" % dst, dst)
        self._make_folders(batch, dst)
        try:
            safe_move(src, dst)
        except SourceKept:
            self._add(batch, "move", src, dst)  # it is in place: journal it so it can be undone
            raise
        self._add(batch, "move", src, dst)

    def copy(self, batch: str, src: str, dst: str) -> None:
        """Copy src to dst, checked byte for byte (FileExistsError if dst exists), making any missing folders."""
        if os.path.exists(dst):
            raise FileExistsError(errno.EEXIST, "%s already exists" % dst, dst)
        self._make_folders(batch, dst)
        safe_copy(src, dst)
        self._add(batch, "copy", src, dst)

    def create(self, batch: str, dst: str, data: bytes, src: str) -> None:
        """Write a new file taken out of src (FileExistsError if dst exists), making any missing folders. Journalled
        as a copy: undo sends it to the Recycle Bin, as long as src is still there."""
        if os.path.exists(dst):
            raise FileExistsError(errno.EEXIST, "%s already exists" % dst, dst)
        self._make_folders(batch, dst)
        part = dst + PARTIAL
        try:
            with open(part, "xb") as f:
                f.write(data)
            rename_new(part, dst)
        except OSError:
            try:
                os.remove(part)
            except OSError:
                pass
            raise
        self._add(batch, "copy", src, dst)

    def imported(self, batch: str, comic_id: str, folder: str) -> None:
        """A series added by an import: undoing the batch takes it out again (through unimport)."""
        self._add(batch, "import", json.dumps({"comic_id": comic_id, "folder": folder}))

    def imported_many(self, batch: str, rows) -> None:
        """Many imported series at once, [(comic_id, folder)], in one transaction."""
        c = self._conn()
        try:
            with c:
                c.executemany("insert into journal (batch, op, src, dst) values (?, 'import', ?, '')",
                              [(batch, json.dumps({"comic_id": cid, "folder": folder})) for cid, folder in rows])
        finally:
            c.close()

    def removed(self, batch: str, comic_id: str, label: str) -> None:
        """A series taken out of the catalogue: undo can only say how to add it again."""
        self._add(batch, "remove", json.dumps({"comic_id": comic_id, "label": label}))

    def filed_into(self, folder: str, after: float) -> bool:
        """Whether a filing not undone, later than `after`, moved a file into folder (or below it)."""
        want = os.path.normcase(os.path.abspath(folder)).rstrip("\\/") + os.sep
        c = self._conn()
        try:
            rows = c.execute("select j.dst from journal j join journal_batches b on b.id = j.batch "
                             "where b.kind = 'file' and b.undone_at is null and b.at > ? and j.op = 'move'",
                             (after,)).fetchall()
        finally:
            c.close()
        return any(d and os.path.normcase(os.path.abspath(d)).startswith(want) for (d,) in rows)

    def at(self, batch_id: str):
        c = self._conn()
        try:
            r = c.execute("select at from journal_batches where id = ?", (batch_id,)).fetchone()
            return r[0] if r else None
        finally:
            c.close()

    def _bin(self, path: str) -> None:
        rec = self._recycle
        if rec is None:
            from downloads import recycle as rec  # imported late: downloads imports filing, which imports this
        rec(path)

    def recycle(self, batch: str, path: str) -> None:
        self._bin(path)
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
        if self.check_undo is not None:
            why = self.check_undo(batch_id, [dict(op=op, src=src, dst=dst) for op, src, dst in entries])
            if why:
                raise UndoRefused(why)
        problems, edits = [], []
        imports = [json.loads(src) for op, src, _ in entries if op == "import"]
        if len(imports) > 1 and self.unimport_many is not None:  # an Import from Mylar: all of them in one go
            problems += [m for m in self.unimport_many(imports) if m]
            entries = [e for e in entries if e[0] != "import"]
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
            elif op == "copy":
                # the copy goes only while its original is still there to fall back on
                if not os.path.isfile(dst):
                    continue
                if src != ADDED and not os.path.isfile(src):
                    problems.append("Kept %s: its original is gone" % dst)
                    continue
                try:
                    self._bin(dst)
                except Exception as e:  # noqa: BLE001 - the Recycle Bin's own failures too; the rest still undo
                    problems.append("Couldn't remove the copy %s: %s" % (dst, e))
            elif op == "import":
                if self.unimport is None:
                    problems.append("Can't undo an import here")
                else:
                    problems += [m for m in self.unimport(json.loads(src)) if m]
            elif op == "remove":
                problems.append("Add %s again with Add series" % json.loads(src)["label"])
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
