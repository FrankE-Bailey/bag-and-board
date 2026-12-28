"""What the app shares on Soulseek: the comics in the folders picked in Settings, and nothing else in them.

Others see each folder under its own name, never the drive or the folders above it. Only a file found by the scan can
be sent, and files are only ever read."""
import os
import threading
import zlib

import slsk_wire as w
from sources import EXTENSIONS

MAX_FILES = 500_000


def problem(path, app_dir=None):
    """Why a folder can't be shared, or None."""
    if not isinstance(path, str) or not path.strip():
        return "a shared folder needs a path"
    path = path.strip()
    if not os.path.isabs(path):
        return "%s isn't a full path" % path
    full = os.path.normcase(os.path.realpath(path))
    if os.path.dirname(full) == full:
        return "%s is a whole drive: pick a folder on it" % path
    if not os.path.isdir(full):
        return "%s isn't a folder this app can see" % path
    if app_dir:
        app = os.path.normcase(os.path.realpath(app_dir))
        if full == app or app.startswith(full.rstrip("\\/") + os.sep) or full.startswith(app.rstrip("\\/") + os.sep):
            return "%s holds the app itself, with its saved logins" % path
    return None


class Shares:
    def __init__(self, roots=()):
        self.dirs = []  # (the folder as others see it, on disk, [(name, size)])
        self.index = {}  # lowercased path as others see it -> file on disk
        self.missing = []
        self._reply, self._lock = None, threading.Lock()
        seen = {}
        for root in roots:
            name = os.path.basename(os.path.normpath(root)) or "Comics"
            seen[name.lower()] = n = seen.get(name.lower(), 0) + 1
            if not os.path.isdir(root):
                self.missing.append(root)
                continue
            self._walk(root, name if n == 1 else "%s (%d)" % (name, n))
        self.dirs.sort(key=lambda d: d[0].lower())

    def _walk(self, root, alias):
        todo = [(root, alias)]
        while todo and len(self.index) < MAX_FILES:
            real, vpath = todo.pop()
            files = []
            try:
                with os.scandir(real) as entries:
                    for e in entries:
                        try:
                            if e.name.startswith(".") or e.is_symlink():
                                continue
                            if e.is_dir():
                                todo.append((e.path, vpath + "\\" + e.name))
                            elif e.name.rpartition(".")[2].lower() in EXTENSIONS and "." in e.name:
                                files.append((e.name, e.stat().st_size))
                        except OSError:
                            continue
            except OSError:
                continue
            if files:
                files.sort(key=lambda f: f[0].lower())
                self.dirs.append((vpath, real, files))
                for name, _ in files:
                    self.index[(vpath + "\\" + name).lower()] = os.path.join(real, name)

    def counts(self):
        return len(self.dirs), len(self.index)

    def lookup(self, vpath):
        """(file on disk, its size now) for a path as others see it, or None."""
        real = self.index.get(vpath.replace("/", "\\").lower())
        try:
            return (real, os.path.getsize(real)) if real else None
        except OSError:
            return None

    @staticmethod
    def _dir(vpath, files):
        return w.text(vpath) + w.u32(len(files)) + b"".join(w.file_entry(n, s) for n, s in files)

    def shares_reply(self) -> bytes:
        """Everything shared; made once, since a big library takes a moment."""
        with self._lock:
            if self._reply is None:
                body = w.u32(len(self.dirs)) + b"".join(self._dir(v, f) for v, _, f in self.dirs) + w.u32(0) + w.u32(0)
                self._reply = w.msg(w.SHARES_REPLY, zlib.compress(body))
            return self._reply

    def folder_reply(self, token, folder) -> bytes:
        want = folder.replace("/", "\\").rstrip("\\").lower()
        got = [d for d in self.dirs if d[0].lower() == want or d[0].lower().startswith(want + "\\")] if want else []
        body = w.u32(token) + w.text(folder) + w.u32(len(got)) + b"".join(self._dir(v, f) for v, _, f in got)
        return w.msg(w.FOLDER_REPLY, zlib.compress(body))
