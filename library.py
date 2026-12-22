"""Library check for Upgrade mode: which downloaded issues are scans, judged by the size of their pages.

DC and Marvel digital pages are about 1988 x 3056; the scans in the library are about 950 x 1450. One page from
the middle of each file is measured (the cover and back-page ads can be any size), and the result is cached by
path, size and modification time, so later passes only open files that changed."""
import json
import logging
import os
import re
import shutil
import struct
import subprocess
import threading
import time
import zipfile

import activity

log = logging.getLogger(__name__)
DIGITAL_HEIGHT = 2000  # pages at least this tall count as digital
IMAGE = re.compile(r"\.(jpe?g|png|webp|gif|bmp)$", re.I)
UNRAR = next((p for p in (shutil.which("unrar"), r"D:\Programs\WinRAR\unrar.exe", r"C:\Program Files\WinRAR\UnRAR.exe")
              if p and os.path.isfile(p)), None)
HEAD = 1 << 16  # bytes of a page read to find its size


def is_scan(height) -> bool:
    return height is not None and height < DIGITAL_HEIGHT


def _size(b: bytes):
    """(width, height) from the start of a JPEG, PNG or WebP file, else None."""
    if b[:8] == b"\x89PNG\r\n\x1a\n" and len(b) >= 24:
        return struct.unpack(">II", b[16:24])
    if b[:4] == b"RIFF" and b[8:12] == b"WEBP" and len(b) >= 30:
        kind = b[12:16]
        if kind == b"VP8X":
            return (int.from_bytes(b[24:27], "little") + 1, int.from_bytes(b[27:30], "little") + 1)
        if kind == b"VP8 ":
            w, h = struct.unpack("<HH", b[26:30])
            return (w & 0x3FFF, h & 0x3FFF)
        if kind == b"VP8L":
            v = int.from_bytes(b[21:25], "little")
            return ((v & 0x3FFF) + 1, ((v >> 14) & 0x3FFF) + 1)
        return None
    if b[:2] != b"\xff\xd8":
        return None
    i = 2
    while i + 9 < len(b):
        if b[i] != 0xFF:
            i += 1
            continue
        m = b[i + 1]
        if m == 0xFF:
            i += 1
            continue
        if m in (0x01, 0xD8) or 0xD0 <= m <= 0xD7:  # markers without a length
            i += 2
            continue
        if m in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
            h, w = struct.unpack(">HH", b[i + 5:i + 9])
            return (w, h)
        i += 2 + struct.unpack(">H", b[i + 2:i + 4])[0]
    return None


def _middle(names):
    pages = sorted(n for n in names if IMAGE.search(n) and not n.endswith("/"))
    return pages[len(pages) // 2] if pages else None


def _rar_pages(path):
    """The start of the middle page of a rar archive, read with unrar (stopped once enough has arrived)."""
    if not UNRAR:
        return []
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        names = subprocess.run([UNRAR, "lb", path], capture_output=True, timeout=60, creationflags=flags)
        page = _middle(names.stdout.decode("utf-8", "replace").splitlines())
        if not page:
            return []
        p = subprocess.Popen([UNRAR, "p", "-inul", path, page], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                             creationflags=flags)
        try:
            data = p.stdout.read(HEAD)
        finally:
            p.kill()
            p.wait()
        return [data]
    except (OSError, subprocess.SubprocessError):
        return []


def page_height(path: str, read_rar=None):
    """Height in pixels of a page from the middle of a .cbz/.cbr, or None if it can't be read."""
    if path.rpartition(".")[2].lower() not in ("cbz", "cbr", "zip", "rar"):
        return None
    try:
        with zipfile.ZipFile(path) as z:
            page = _middle(z.namelist())
            if not page:
                return None
            with z.open(page) as f:
                heads = [f.read(HEAD)]
    except zipfile.BadZipFile:
        heads = (read_rar or _rar_pages)(path)
    except (OSError, RuntimeError, ValueError, EOFError):  # missing, encrypted or damaged
        return None
    for h in heads:
        s = _size(h)
        if s:
            return s[1]
    return None


class LibraryScan:
    def __init__(self, list_issues, cache_path: str, measure=None, feed=None, every: float = 6 * 3600,
                 save_every: int = 200):
        self.list_issues, self.cache_path, self.every, self.save_every = list_issues, cache_path, every, save_every
        self.measure = measure or page_height
        self.feed = feed or activity.FEED
        self.lock = threading.Lock()
        self.results = {}  # issue_id -> the issue, with "height" (None: couldn't be measured)
        self.state, self.done, self.total, self.finished_at, self.error = "idle", 0, 0, None, None
        try:
            with open(cache_path, encoding="utf-8") as f:
                self.cache = json.load(f)  # normcased path -> [size, mtime, height]
        except (OSError, ValueError):
            self.cache = {}

    # --- public ----------------------------------------------------------
    def start(self):
        threading.Thread(target=self._loop, daemon=True, name="library-check").start()

    def run_once(self):
        try:
            issues = [i for i in self.list_issues() if i.get("path")]
        except Exception as e:
            with self.lock:
                self.state, self.error = "error", str(e)
            self.feed.add("library", "Library check couldn't read Mylar's issues: %s" % e, level="error")
            return
        with self.lock:
            self.state, self.done, self.total, self.error = "running", 0, len(issues), None
        self.feed.add("library", "Library check: measuring pages in %d downloaded issues" % len(issues))
        seen, dirty = set(), 0
        for n, iss in enumerate(issues):
            h, fresh = self._height(iss["path"])
            dirty += fresh
            with self.lock:
                self.results[iss["issue_id"]] = dict(iss, height=h)
                self.done = n + 1
            seen.add(iss["issue_id"])
            if dirty >= self.save_every:
                self._save()
                dirty = 0
        self._save()
        with self.lock:
            for gone in set(self.results) - seen:
                del self.results[gone]
            self.state, self.finished_at = "done", time.time()
        st = self.status()
        self.feed.add("library", "Library check done: %d scans, %d digital, %d couldn't be measured"
                      % (st["scans"], st["digital"], st["unknown"]))

    def scans(self, comic_id=None) -> list:
        with self.lock:
            return [dict(r) for r in self.results.values()
                    if is_scan(r["height"]) and (comic_id is None or r["comic_id"] == comic_id)]

    def note(self, issue_id: str, path: str, height):
        """A file was just replaced (an upgrade): record the new one without waiting for the next pass."""
        try:
            st = os.stat(path)
            self.cache[os.path.normcase(path)] = [st.st_size, int(st.st_mtime), height]
        except OSError:
            pass
        with self.lock:
            if issue_id in self.results:
                self.results[issue_id].update(path=path, height=height)

    def status(self) -> dict:
        with self.lock:
            hs = [r["height"] for r in self.results.values()]
            return dict(state=self.state, done=self.done, total=self.total, finished_at=self.finished_at,
                        error=self.error, scans=sum(1 for h in hs if is_scan(h)),
                        digital=sum(1 for h in hs if h is not None and not is_scan(h)),
                        unknown=sum(1 for h in hs if h is None))

    # --- internals -------------------------------------------------------
    def _height(self, path):
        """(height, whether it was measured now rather than taken from the cache)"""
        try:
            st = os.stat(path)
        except OSError:
            return None, False
        key = os.path.normcase(path)
        c = self.cache.get(key)
        if c and c[0] == st.st_size and c[1] == int(st.st_mtime):
            return c[2], False
        h = self.measure(path)
        self.cache[key] = [st.st_size, int(st.st_mtime), h]
        return h, True

    def _save(self):
        tmp = self.cache_path + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.cache, f)
            os.replace(tmp, self.cache_path)
        except OSError as e:
            log.warning("library cache not saved: %s", e)

    def _loop(self):
        while True:
            try:
                self.run_once()
            except Exception:
                log.exception("library check failed")
                with self.lock:
                    self.state = "error"
            time.sleep(self.every)
