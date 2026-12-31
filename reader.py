"""The reader: a comic's pages, one at a time, from its .cbz, .cbr or .pdf, and where each issue was left.

Archives are only ever read (the repack rule: a downloaded file is never changed). A zip page is read straight from
the archive; a RAR page stored as-is is read from its place in the file; a packed RAR is unpacked once, whole, into
a cache folder of the app's own (a solid archive can't give one page without unpacking everything before it), and
only the newest few books are kept there."""
import io
import os
import re
import shutil
import struct
import subprocess
import threading
import time
import zipfile
import zlib
import hashlib

import library
import pdf
import reads
import store

IMAGE = library.IMAGE
CTYPES = {"jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png", "webp": "image/webp", "gif": "image/gif",
          "bmp": "image/bmp"}
UNPACK_TIMEOUT = 300  # seconds for unrar to unpack one book


class ReadError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


def _natural(name: str):
    return [(0, int(t), "") if t.isdigit() else (1, 0, t) for t in re.split(r"(\d+)", name.lower()) if t]


def page_names(names) -> list:
    """The page images among an archive's names, in reading order: numbers compared as numbers, case ignored.
    Folders, Mac resource forks (__MACOSX, ._x) and anything that isn't an image are left out."""
    out = [n for n in names if IMAGE.search(n) and not n.endswith("/")
           and "__MACOSX/" not in n and not n.rsplit("/", 1)[-1].startswith(".")]
    return sorted(out, key=_natural)


def ctype(name: str) -> str:
    return CTYPES.get(name.rpartition(".")[2].lower(), "application/octet-stream")


def _unrar_extract(path, dest):
    if not library.UNRAR:
        raise ReadError(415, "Reading a .cbr needs unrar (WinRAR), and it wasn't found")
    try:
        r = subprocess.run([library.UNRAR, "x", "-inul", "-p-", "-o+", "-y", path, dest + os.sep],
                           stdin=subprocess.DEVNULL, capture_output=True, timeout=UNPACK_TIMEOUT,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError) as e:
        raise ReadError(415, "unrar couldn't unpack it: %s" % e) from None
    # 1 is a warning. 3 is a checksum error: unrar leaves the bad pages out, so what came out is good (sometimes all of
    # it: old scans can have a bad extra block beside their pages); a page that's missing says so when it's opened
    if r.returncode not in (0, 1) and not (r.returncode == 3 and any(
            library.IMAGE.search(n) for _, _, names in os.walk(dest) for n in names)):
        raise ReadError(415, "unrar couldn't unpack it (code %d)" % r.returncode)


class Reader:
    def __init__(self, cache_dir: str, extract=None, max_books: int = 12):
        self.cache_dir, self.extract, self.max_books = cache_dir, extract or _unrar_extract, max_books
        self.lock = threading.Lock()
        self._books = {}  # (path, size, mtime) -> {"kind", "pages", "where"}
        self._unpacking = {}  # folder -> lock, so one book is unpacked once even when pages are asked for together
        self._used = 0  # when a book was last opened, in ns
        self._again = set()  # folders unpacked a second time because a page was missing: once is enough

    def _stamp(self, path):
        try:
            st = os.stat(path)
        except OSError:
            raise ReadError(404, "That file isn't there any more") from None
        return path, st.st_size, st.st_mtime_ns

    def _book(self, path) -> dict:
        key = self._stamp(path)
        with self.lock:
            b = self._books.get(key)
        if b is None:
            b = self._open(path)
            with self.lock:
                self._books[key] = b
                while len(self._books) > 200:
                    self._books.pop(next(iter(self._books)))
        return b

    def _open(self, path) -> dict:
        if pdf.is_pdf(path):
            try:
                return {"kind": "pdf", "pages": pdf.names(path)}
            except (pdf.PdfError, OSError) as e:
                raise ReadError(415, str(e)[:1].upper() + str(e)[1:]) from None
        try:
            with zipfile.ZipFile(path) as z:
                names = page_names(z.namelist())
                return {"kind": "zip", "pages": names}
        except zipfile.BadZipFile:
            pass
        except (OSError, RuntimeError, ValueError, EOFError) as e:
            raise ReadError(415, "Couldn't read the archive: %s" % e) from None
        try:
            with open(path, "rb") as f:
                sig = f.read(8)
                sig = library.RAR4_SIG if sig[:7] == library.RAR4_SIG else library.RAR5_SIG \
                    if sig == library.RAR5_SIG else None
                if sig is None:
                    names = page_names(library._unrar_names(path))  # one missing its first bytes: unrar still finds the pages
                    if not names:
                        raise ReadError(415, "That isn't a comic archive (.cbz or .cbr)")
                    return {"kind": "rar", "pages": names, "entries": {}}
                library._rar_main(f, sig)
                entries = {e[0]: e for e in (library._rar4 if sig == library.RAR4_SIG else library._rar5)(f)}
        except ReadError:
            raise
        except (ValueError, OSError, IndexError, struct.error) as e:  # struct.error: its end is clipped
            if "encrypted" in str(e):
                raise ReadError(415, "That archive is password-protected") from None
            names = page_names(library._unrar_names(path))
            if not names:
                raise ReadError(415, "Couldn't read the archive") from None
            return {"kind": "rar", "pages": names, "entries": {}}
        names = page_names(entries)
        if any(entries[n][5] for n in names):
            raise ReadError(415, "That archive is password-protected")
        return {"kind": "rar", "pages": names, "entries": entries}

    def count(self, path) -> int:
        """How many pages a comic has, without keeping it among the open books."""
        return len(self._open(path)["pages"])

    def pages(self, path) -> list:
        return list(self._book(path)["pages"])

    def page(self, path, n):
        """Page n (from 0) as (bytes, content type)."""
        b = self._book(path)
        if not isinstance(n, int) or not 0 <= n < len(b["pages"]):
            raise ReadError(404, "There's no page %s" % n)
        name = b["pages"][n]
        if b["kind"] == "pdf":
            try:
                return pdf.page(path, n)
            except (pdf.PdfError, OSError, ValueError) as e:
                raise ReadError(415, "Couldn't read the page: %s" % e) from None
        if b["kind"] == "zip":
            try:
                with zipfile.ZipFile(path) as z:
                    return z.read(name), ctype(name)
            except (OSError, RuntimeError, ValueError, EOFError, zipfile.BadZipFile, KeyError) as e:
                raise ReadError(415, "Couldn't read the page: %s" % e) from None
        e = b["entries"].get(name)
        if e is not None and e[4]:  # stored as-is: read from its place
            with open(path, "rb") as f:
                f.seek(e[2])
                return f.read(e[3]), ctype(name)
        for _ in range(2):  # twice: a book can be trimmed between unpacking it and opening its page
            folder = self._unpacked(path, name)
            try:
                with open(os.path.join(folder, *name.split("/")), "rb") as f:
                    return f.read(), ctype(name)
            except OSError:
                pass
        raise ReadError(415, "unrar didn't give page %d" % (n + 1))

    def _sizes(self, path):
        """Each page's (width, height), None where it can't be read; from the pages' first bytes where those tell."""
        b = self._book(path)
        if b["kind"] == "pdf":
            yield from pdf.sizes(path)
            return

        def of(f):
            head = f.read(library.HEAD)
            return library._size(head) or library._size(head + f.read())  # a long colour profile can come first
        if b["kind"] == "zip":
            with zipfile.ZipFile(path) as z:
                for name in b["pages"]:
                    try:
                        with z.open(name) as f:
                            size = of(f)
                    except (RuntimeError, ValueError, EOFError, zipfile.BadZipFile, zlib.error):  # a damaged page
                        size = None
                    yield size
            return
        for n, name in enumerate(b["pages"]):
            e = b["entries"].get(name)
            if e is not None and e[4]:
                yield of(io.BytesIO(self.page(path, n)[0]))
            else:
                try:
                    with open(os.path.join(self._unpacked(path, name), *name.split("/")), "rb") as f:
                        size = of(f)
                except FileNotFoundError:  # unrar leaves a damaged page out
                    size = None
                yield size

    def wide(self, path) -> list:
        """The pages (from 0) wider than they are tall: double pages, shown by themselves."""
        b = self._book(path)
        if "wide" not in b:
            try:
                b["wide"] = [n for n, s in enumerate(self._sizes(path)) if s and s[0] > s[1]]
            except (pdf.PdfError, OSError, RuntimeError, ValueError, EOFError, KeyError, struct.error, zipfile.BadZipFile, zlib.error) as e:
                raise ReadError(415, "Couldn't read the pages' sizes: %s" % e) from None
        return list(b["wide"])

    def _unpacked(self, path, name) -> str:
        """The folder the book is unpacked in; unpacked again, once, when it's there but the page isn't."""
        p, size, mtime = self._stamp(path)
        folder = os.path.join(self.cache_dir, hashlib.sha1(("%s|%d|%d" % (os.path.normcase(p), size, mtime))
                                                           .encode("utf-8")).hexdigest()[:20])
        with self.lock:
            lock = self._unpacking.setdefault(folder, threading.Lock())
        with lock:
            done = os.path.join(folder, ".done")
            ready = os.path.exists(done)
            if ready and folder not in self._again and not os.path.exists(os.path.join(folder, *name.split("/"))):
                self._again.add(folder)
                ready = False
            if not ready:
                shutil.rmtree(folder, ignore_errors=True)  # a half-finished unpack of ours
                os.makedirs(folder)
                self.extract(path, folder)
                with open(done, "w"):
                    pass
            with self.lock:  # newest first when trimming; a clock's step apart at least, so two opened together never tie
                self._used = max(time.time_ns(), self._used + 1000)
                os.utime(done, ns=(self._used, self._used))
        self._trim(keep=folder)
        return folder

    def _trim(self, keep):
        """Keep only the newest max_books unpacked books in the app's cache folder. A book being unpacked right now
        has no .done yet, so it looks like the oldest: its lock is held, and it's left alone."""
        try:
            dirs = [os.path.join(self.cache_dir, d) for d in os.listdir(self.cache_dir)]
        except OSError:
            return
        def used(d):
            try:
                return os.path.getmtime(os.path.join(d, ".done"))
            except OSError:
                return 0
        dirs.sort(key=used, reverse=True)
        for d in dirs[self.max_books:]:
            if d == keep:
                continue
            with self.lock:
                lock = self._unpacking.setdefault(d, threading.Lock())
            if not lock.acquire(blocking=False):
                continue
            try:
                try:
                    os.remove(os.path.join(d, ".done"))  # first, so a half-deleted book never passes for a whole one
                except OSError:
                    pass
                shutil.rmtree(d, ignore_errors=True)
            finally:
                lock.release()


class ReadState:
    """Where each issue was left in the reader, and whether it has been read. Reading an issue to its last page
    marks it read; it stays read when it's opened again."""

    def __init__(self, db_path: str, clock=time.time):
        self.db_path, self.clock = db_path, clock

    def _q(self, fn, write=False):
        c = store.open_db(self.db_path)
        try:
            if write:
                with c:
                    return fn(c)
            return fn(c)
        finally:
            c.close()

    @staticmethod
    def _row(r):
        return None if r is None else {"page": r[0], "pages": r[1], "finished": bool(r[2]), "updated": r[3]}

    def get(self, comic_id, issue_id, annual):
        return self._q(lambda c: self._row(c.execute(
            "select page, pages, finished, updated from reading where comic_id = ? and issue_id = ? and annual = ?",
            (str(comic_id), str(issue_id), 1 if annual else 0)).fetchone()))

    def save(self, comic_id, issue_id, annual, page, pages) -> dict:
        if not all(isinstance(v, int) and not isinstance(v, bool) for v in (page, pages)) or not 0 <= page < pages:
            raise ReadError(400, "page must be from 0 to pages - 1")
        key = (str(comic_id), str(issue_id), 1 if annual else 0)
        done = page >= pages - 1

        now = self.clock()

        def w(c):
            reads.turned(c, key, pages, done, now)
            c.execute("insert into reading (comic_id, issue_id, annual, page, pages, finished, updated) "
                      "values (?, ?, ?, ?, ?, ?, ?) on conflict (comic_id, issue_id, annual) do update set "
                      "page = excluded.page, pages = excluded.pages, updated = excluded.updated, "
                      "finished = max(reading.finished, excluded.finished)", key + (page, pages, int(done), now))
            return self._row(c.execute("select page, pages, finished, updated from reading where comic_id = ? "
                                       "and issue_id = ? and annual = ?", key).fetchone())
        return self._q(w, write=True)

    def mark(self, comic_id, issue_id, annual, finished: bool) -> None:
        """Mark an issue read by hand, or forget its reading altogether: read or not, and where it was left."""
        key = (str(comic_id), str(issue_id), 1 if annual else 0)
        now = self.clock()

        def w(c):
            if not finished:
                reads.forgotten(c, key[0], now, key[1:])
                c.execute("delete from reading where comic_id = ? and issue_id = ? and annual = ?", key)
                return
            was = c.execute("select finished from reading where comic_id = ? and issue_id = ? and annual = ?", key).fetchone()
            if not (was and was[0]):
                reads.marked(c, key, now)
            c.execute("insert into reading (comic_id, issue_id, annual, page, pages, finished, updated) "
                      "values (?, ?, ?, 0, 1, 1, ?) on conflict (comic_id, issue_id, annual) do update set finished = 1, "
                      "updated = excluded.updated", key + (now,))
        self._q(w, write=True)

    def reset(self, comic_id) -> int:
        """Forget the reading of a whole series; how many issues that was."""
        def w(c):
            reads.forgotten(c, str(comic_id), self.clock())
            return c.execute("delete from reading where comic_id = ?", (str(comic_id),)).rowcount
        return self._q(w, write=True)

    def recent(self, limit: int = 50) -> list:
        """The issues the reader touched most lately, newest first, with where each was left."""
        return self._q(lambda c: [dict(comic_id=r[0], issue_id=r[1], annual=bool(r[2]), **self._row(r[3:]))
                                  for r in c.execute("select comic_id, issue_id, annual, page, pages, finished, updated "
                                                     "from reading order by updated desc limit ?", (int(limit),))])

    def series(self, comic_id) -> dict:
        """Every issue of a series the reader knows, as "issue_id:annual" -> state, with how many times it was read."""
        def r(c):
            n = reads.times(c, comic_id)
            return {"%s:%d" % (r[0], r[1]): dict(self._row(r[2:]), times=n.get((r[0], r[1]), 0)) for r in c.execute(
                "select issue_id, annual, page, pages, finished, updated from reading where comic_id = ?", (str(comic_id),))}
        return self._q(r)


class Books:
    """The reader's side of the app: a matched file's pages, where it was left, and what comes next."""

    def __init__(self, reader, state, shelf, lists=None):
        self.reader, self.state, self.shelf, self.lists = reader, state, shelf, lists

    def _book(self, key):
        b = self.shelf.book(key) if isinstance(key, str) and key else None
        if b is None:
            raise ReadError(404, "That file isn't a matched issue in the library")
        if not os.path.isfile(b["path"]):
            raise ReadError(404, "That file isn't there any more")
        return b

    def _part(self, key, issue=None):
        """(file, the issue read, first page, end page): a bundle reads one of its issues at a time, its chapter's
        pages where the chapters show them, else the whole file; any other file is its own issue, whole."""
        import bundles
        b = self._book(key)
        n = len(self.reader.pages(b["path"]))
        held = self.shelf.bundle_issues(key) if hasattr(self.shelf, "bundle_issues") else []
        if not held:
            if issue not in (None, "", b["issue_id"]):
                raise ReadError(404, "That file doesn't hold that issue")
            return b, {"issue_id": b["issue_id"], "annual": b["annual"], "label": b["label"]}, 0, n, None
        want = issue or b["issue_id"]
        at = next((k for k, h in enumerate(held) if h["issue_id"] == want), None)
        if at is None:
            raise ReadError(404, "That file doesn't hold that issue")
        ranges = bundles.parts(self.reader.pages(b["path"]), [h["number"] for h in held])
        start, end = ranges[at] if ranges else (0, n)
        nxt = held[at + 1] if at + 1 < len(held) else None
        return b, dict(held[at], next=nxt), start, end, held

    def book(self, key, issue=None) -> dict:
        b, part, start, end, held = self._part(key, issue)
        if held is not None:
            return self._bundle_book(b, part, start, end, held)
        nxt = self.shelf.next_in_series(key)
        lists = []
        if self.lists is not None and not b["annual"]:
            for n in self.lists.next_after(b["issue_id"]):
                got = self.shelf.keys_issues([n["next"]["issue_id"]])
                if got:
                    lists.append({"name": n["name"], "list_id": n["list_id"], "key": got[0]["key"],
                                  "label": got[0]["label"]})
        return {"key": b["key"], "label": b["label"], "comic_id": b["comic_id"], "issue_id": b["issue_id"],
                "annual": b["annual"], "pages": len(self.reader.pages(b["path"])),
                "state": self.state.get(b["comic_id"], b["issue_id"], b["annual"]),
                "next_series": {"key": nxt["key"], "label": nxt["label"]} if nxt else None, "next_lists": lists}

    def _bundle_book(self, b, part, start, end, held) -> dict:
        if part["next"] is not None:
            nxt = {"key": b["key"], "issue": part["next"]["issue_id"], "label": part["next"]["label"]}
        else:  # after the bundle: the series' next issue with a file that the bundle doesn't hold
            later = self.shelf.after_bundle(b["key"])
            nxt = {"key": later["key"], "label": later["label"]} if later else None
        return {"key": b["key"], "label": part["label"], "comic_id": b["comic_id"], "issue_id": part["issue_id"],
                "annual": part["annual"], "pages": end - start, "part": [start, end],
                "state": self.state.get(b["comic_id"], part["issue_id"], part["annual"]),
                "next_series": nxt, "next_lists": []}

    def page(self, key, n, issue=None):
        """Page n (from 0) of the file, or with issue, of that issue's pages in a bundle."""
        if issue in (None, ""):
            return self.reader.page(self._book(key)["path"], n)
        b, _, start, end, _ = self._part(key, issue)
        if not isinstance(n, int) or not 0 <= n < end - start:
            raise ReadError(404, "There's no page %s" % n)
        return self.reader.page(b["path"], start + n)

    def wide(self, key, issue=None) -> list:
        """The double pages of the file, or with issue, of that issue's pages in a bundle."""
        b, _, start, end, _ = self._part(key, issue)
        return [n - start for n in self.reader.wide(b["path"]) if start <= n < end]

    def path(self, key) -> str:
        return self._book(key)["path"]

    def position(self, key, page, issue=None) -> dict:
        b, part, start, end, _ = self._part(key, issue)
        return self.state.save(b["comic_id"], part["issue_id"], part["annual"], page, end - start)
