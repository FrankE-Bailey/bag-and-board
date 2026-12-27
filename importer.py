"""Import: turn library folders that no series explains into series, by guessing each one's ComicVine volume.

Pure guessing and scoring first (guess, score, preview, confidence), then Importer: a background worker that guesses
every new unmatched folder after each library pass, imports the sure ones by itself, and imports, undoes and copies
in ("Import from...") on request. Nothing here opens a comic file for writing: a series added is catalogue rows,
and Import from... copies files byte for byte.
"""
import collections
import hashlib
import json
import logging
import os
import re
import threading
import time

import comicvine
import matcher
import trades
from catalogue import CatalogueError
from journal import _same_bytes
from library_index import SeriesIndex, _as_comic, _folder_of, _key, _parse, is_comic, match_in_series, skip_dir
from unmatched import ApplyError, _norm, folder_identity, folder_plan

log = logging.getLogger(__name__)

_SCENE = re.compile(r"\[[^\]]*\]|\((?:digital|webrip|c2c|f|ctc|\d{4}|[^)]*-empire|[^)]*scans?)\)", re.I)
_VOL = re.compile(r"\b(?:vol(?:ume)?\.?\s*\d+|v\d{1,4})\s*$", re.I)
_COLLECTED = ("trade", "gn", "hc")
# a file's series name with its book number or edition taken off, so "Planetary Vol 2 TPB" counts as Planetary
_BOOK_TAIL = re.compile(r"\s+(?:vol(?:ume)?\.?\s*\d+|v\d{1,3}|book\s*\d+|tpb|hc|gn|omnibus)\b.*$", re.I)
# folder names that say what's in them, not which series: the folder above names the series
_GENERIC = {"trade paperbacks", "trades", "tpb", "tpbs", "collected", "collections", "collected editions",
            "hardcovers", "hc", "graphic novels", "gn", "omnibus", "annuals", "specials", "one-shots", "one shots",
            "oneshots", "extras", "misc", "other", "others", "new", "unsorted", "various", "issues", "singles"}

SURE_SCORE, SURE_LEAD, SURE_SHARE, LIKELY_SCORE = 80, 15, 0.8, 60
BUSY_WAIT = 600.0  # ComicVine over budget: the queue waits this long
RETRY_AFTER = 86400.0  # a failed guess is tried again after a day (or at once when the folder changes)
CANDIDATES = 8
_ISSUE_CACHE = 200


def clean_name(name: str) -> str:
    """A folder's name as a series name: scene tags, "(2016)", "V2016" and "Vol 2" taken off."""
    s = _SCENE.sub(" ", name or "")
    s = _VOL.sub(" ", s.strip())
    return re.sub(r"\s+", " ", s).strip(" -_.")


def fingerprint(files: list) -> str:
    """What a folder holds, as far as a guess cares: its files' names and sizes, in any order."""
    items = sorted("%s|%s" % (os.path.basename(f["path"]).lower(), f.get("size")) for f in files)
    return hashlib.sha1("\n".join(items).encode("utf-8")).hexdigest()


def guess(folder: str, files: list) -> dict:
    """What a folder probably is: {"name", "year", "highest", "count", "collected", "above"}.

    name: the series name most files carry, when more than half agree; else the folder's own name, cleaned.
    year: the earliest year in the file names, else the folder's. above: the folder names over it, lowercased, for
    matching a publisher."""
    own, folder_year, _ = folder_identity(folder)
    parts = [p for p in re.split(r"[\\/]+", folder) if p and not re.fullmatch(r"[A-Za-z]:", p)]
    if clean_name(own).lower() in _GENERIC and len(parts) > 1:
        own, folder_year2, _ = folder_identity(os.path.dirname(folder.rstrip("\\/")))
        folder_year = folder_year or folder_year2
    raw, years, numbers, trade_marks = collections.Counter(), [], [], 0
    for f in files:
        base = os.path.basename(f["path"])
        p = _parse(base)
        if p and p.series:
            raw[_BOOK_TAIL.sub("", p.series.strip()).strip() or p.series.strip()] += 1
        if p and p.year:
            years.append(int(p.year))
        if p and p.issue:
            try:
                numbers.append(int(float(p.issue)))
            except ValueError:
                pass
        t = matcher.parse_trade(_as_comic(base))
        if t and t.marked:
            trade_marks += 1
    by_norm = collections.Counter()
    for name, n in raw.items():
        by_norm[_norm(name)] += n
    name = clean_name(own)
    if by_norm:
        top, n = by_norm.most_common(1)[0]
        if files and n * 2 > len(files):
            name = max((r for r in raw if _norm(r) == top), key=lambda r: raw[r])
    year = str(min(years)) if years else folder_year
    return {"name": name, "year": year, "highest": max(numbers) if numbers else 0, "count": len(files),
            "collected": bool(files) and trade_marks * 2 > len(files), "above": {p.lower() for p in parts[:-1]}}


def _year_gap(a, b):
    try:
        return abs(int(a) - int(b))
    except (TypeError, ValueError):
        return None


def score(vol: dict, g: dict) -> int:
    """How well a ComicVine volume fits a folder's guess: name 40, start year 35 (30 within a year), enough issues 15,
    publisher among the folders above 10, collected-or-not agreeing 5."""
    s = 0
    if _norm(vol.get("name") or "") == _norm(g["name"]):
        s += 40
    gap = _year_gap(vol.get("start_year"), g.get("year"))
    if gap == 0:
        s += 35
    elif gap == 1:
        s += 30
    if (vol.get("issues") or 0) >= (g.get("highest") or 0):
        s += 15
    pub = (vol.get("publisher") or "").strip().lower()
    if pub and any(pub == a or pub in a or a in pub for a in g.get("above") or () if len(a) > 2):
        s += 10
    fmt = trades.guess_format(vol.get("name"), vol.get("deck"), vol.get("issues"))
    if (fmt in _COLLECTED) == bool(g.get("collected")):
        s += 5
    return s


def preview(vol: dict, issues: list, files: list) -> int:
    """How many of the folder's files match one of the volume's issues, as the library index would match them, and
    carry the volume's name: a folder of several series never matches all its files to one of them."""
    cid = "cv:%s" % vol["volume_id"]
    fmt = trades.guess_format(vol.get("name"), vol.get("deck"), vol.get("issues") or len(issues),
                              [i.get("name") for i in issues])
    rows = [(cid, i["issue_id"], 0, i.get("number"), i.get("cover_date"), i.get("store_date"), None) for i in issues]
    idx = SeriesIndex.build([(cid, vol.get("name"), None, fmt)], rows, {})
    want = _norm(vol.get("name") or "")
    n = 0
    for f in files:
        base = os.path.basename(f["path"])
        if not is_comic(base) or match_in_series(base, cid, idx)[1] is None:
            continue
        # the number alone isn't enough: Marvel Zombies 2 #3 is not Marvel Zombies #3
        p = _parse(base)
        named = (p.series or "").strip() if p else ""
        if named and want in (_norm(named), _norm(_BOOK_TAIL.sub("", named).strip())):
            n += 1
    return n


def confidence(ranked: list, count: int) -> str:
    """sure, likely or unsure, from the candidates' (score, files matched), best first, and the folder's file count:
    sure is a score of 80 or more, 15 ahead of the next, matching 80 % of the files."""
    if not ranked:
        return "unsure"
    top, matched = ranked[0]
    lead = top - ranked[1][0] if len(ranked) > 1 else top
    if top >= SURE_SCORE and lead >= SURE_LEAD and count and matched >= SURE_SHARE * count:
        return "sure"
    return "likely" if top >= LIKELY_SCORE else "unsure"


class ImportError_(Exception):
    """An import refused, with the HTTP status to answer and a message for Frank."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status, self.message = status, message


def _inside(path: str, roots) -> bool:
    k = _key(path)
    for r in roots or ():
        try:
            if os.path.commonpath([k, _key(r)]) == _key(r):
                return True
        except ValueError:  # another drive
            continue
    return False


def _is_root(path: str, roots) -> bool:
    k = _key(path)
    return any(k == _key(r) for r in roots or ())


def downloading(items, comic_id) -> bool:
    """Whether a download of the series is still on its way into the library: until it is filed, not just finished."""
    return any(i.get("comic_id") == comic_id and not i.get("filed") and i.get("state") != "failed" for i in items)


def _on_network(path: str) -> bool:
    """A network share (or a drive letter mapped to one): Windows has no Recycle Bin there and deletes for good."""
    p = os.path.abspath(path)
    if p.startswith("\\\\") or p.startswith("//"):
        return True
    if os.name != "nt":
        return False
    try:
        import ctypes
        return ctypes.windll.kernel32.GetDriveTypeW(os.path.splitdrive(p)[0] + "\\") == 4  # DRIVE_REMOTE
    except (AttributeError, OSError):
        return True  # can't tell: treat it as a share, so nothing is deleted for good


def _same_dir(a: str, b: str) -> bool:
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False


class Importer:
    """Guesses each new unmatched folder's ComicVine volume in the background and imports the sure ones."""

    def __init__(self, cat, cv, library, journal, folders, roots_fn, feed, busy_fn=None, auto_fn=None,
                 clock=time.time):
        self.cat, self.cv, self.library, self.journal, self.folders = cat, cv, library, journal, folders
        self.roots_fn, self.feed, self.clock = roots_fn, feed, clock
        self.busy_fn = busy_fn or (lambda cid: False)
        self.auto_fn = auto_fn or (lambda: True)
        self._queue = collections.OrderedDict()  # key -> (folder, files, external)
        self._lock = threading.Lock()
        self._import_lock = threading.RLock()
        self._wake = threading.Event()
        self._busy_until = 0.0
        self._checking = None
        self._issues = collections.OrderedDict()  # volume_id -> its issues, for previews
        self._scans = {}  # _key(root) -> {"root", "folders": {key: (folder, files)}}
        self._copied = {}  # key of a folder copied in -> {"batch", "complete"}
        self._said = None

    # --- finding folders -----------------------------------------------------
    def _add_folders(self):
        """The library's unmatched folders that no catalogue series explains: key -> (folder, files)."""
        idx, series = self.folders._series()
        out = {}
        for key, (folder, files) in self.folders._grouped().items():
            if folder_plan(folder, files, idx, series)["action"] == "add":
                out[key] = (folder, files)
        return out

    def after_pass(self):
        """Queue every library folder that's new, changed, failed a day ago or still waiting to be imported."""
        try:
            found = self._add_folders()
            cached = self.cat.import_guesses()
        except CatalogueError as e:
            log.warning("import: couldn't read the catalogue: %s", e)
            return
        for key, (folder, files) in found.items():
            self._consider(key, folder, files, cached.get(key), external=False)
        self._wake.set()

    def _save_guess(self, key, folder, fp, state, g, now, error):
        """Save a guess; a folder whose import was undone stays undone (never imported by itself again)."""
        with self._import_lock:
            was = self.cat.import_guess(key)
            if was is not None and was["state"] == "undone":
                state, error = "undone", None
                g = g if g is not None else was["guess"]
            self.cat.save_import_guess(key, folder, fp, state, g, now, error)
        return state

    def _consider(self, key, folder, files, cached, external):
        if cached and cached["fingerprint"] == fingerprint(files):
            st = cached["state"]
            if st == "undone":
                return
            if st == "error" and self.clock() - cached["checked_at"] < RETRY_AFTER:
                return
            if st == "waiting" and not comicvine.ready(self.cv):
                return
            if st == "done" and (external or not self._auto_ok(folder, cached["guess"])):
                return
        with self._lock:
            self._queue[key] = (folder, files, external)

    def _auto_ok(self, folder, g) -> bool:
        if not g or g.get("confidence") != "sure" or not g.get("best") or not self.auto_fn():
            return False
        roots = self.roots_fn()
        if not _inside(folder, roots) or _is_root(folder, roots):
            return False
        return g["best"] not in self.cat.comics_info()

    # --- the worker ----------------------------------------------------------
    def start(self):
        threading.Thread(target=self._loop, daemon=True, name="importer").start()

    def wake(self):
        self._wake.set()

    def _loop(self):
        while True:
            self._wake.wait(BUSY_WAIT)
            self._wake.clear()
            try:
                while self.step():
                    pass
            except Exception:
                log.exception("import worker failed")

    def step(self) -> bool:
        """Guess (and maybe import) the next queued folder. False when there's nothing to do now."""
        if self.clock() < self._busy_until:
            return False
        with self._lock:
            if not self._queue:
                return False
            key, (folder, files, external) = self._queue.popitem(last=False)
            self._checking = folder
        try:
            return self._one(key, folder, files, external)
        finally:
            self._checking = None

    def _one(self, key, folder, files, external) -> bool:
        fp, now = fingerprint(files), self.clock()
        cached = self.cat.import_guess(key)
        if cached and cached["fingerprint"] == fp and cached["state"] == "done" and cached["guess"]:
            g = cached["guess"]
        else:
            if not comicvine.ready(self.cv):
                self._save_guess(key, folder, fp, "waiting", None, now, None)
                return True
            try:
                g = self._guess(folder, files)
            except (comicvine.ComicVineBusy, comicvine.ComicVineUnreachable):  # try again later, not a failure
                with self._lock:
                    self._queue[key] = (folder, files, external)
                    self._queue.move_to_end(key, last=False)
                self._busy_until = now + BUSY_WAIT
                return False
            except comicvine.ComicVineError as e:
                self._save_guess(key, folder, fp, "error", None, now, str(e))
                return True
            if self._save_guess(key, folder, fp, "done", g, now, None) == "undone":
                return True
        if not external and self._auto_ok(folder, g):
            try:
                self.import_folder(folder, g["best"], None, want_missing=False, auto=True, guess=g)
            except ImportError_ as e:
                self._say("Couldn't import %s: %s" % (folder, e.message))
        return True

    def _say(self, msg):
        if msg != self._said:
            self._said = msg
            self.feed.add("catalogue", msg, level="error")

    def _volume_issues(self, vid):
        if vid not in self._issues:
            self._issues[vid] = self.cv.volume_issues(vid, priority="import")
            while len(self._issues) > _ISSUE_CACHE:
                self._issues.popitem(last=False)
        return self._issues[vid]

    def _guess(self, folder, files) -> dict:
        g = guess(folder, files)
        results = self.cv.search_volumes(g["name"], priority="import") if g["name"] else []
        have = self.cat.comics_info()
        ranked = sorted(enumerate(results), key=lambda t: (-score(t[1], g), t[0]))[:CANDIDATES]
        cands = [dict(r, score=score(r, g), in_catalogue=r["volume_id"] in have, matched=None,
                      format=trades.guess_format(r.get("name"), r.get("deck"), r.get("issues")))
                 for _, r in ranked]
        if cands:
            cands[0]["matched"] = preview(cands[0], self._volume_issues(cands[0]["volume_id"]), files)
            if len(cands) > 1 and cands[0]["score"] - cands[1]["score"] < SURE_LEAD:
                cands[1]["matched"] = preview(cands[1], self._volume_issues(cands[1]["volume_id"]), files)
                if cands[1]["matched"] > cands[0]["matched"]:
                    cands[0], cands[1] = cands[1], cands[0]
        conf = confidence([(c["score"], c["matched"] or 0) for c in cands], len(files))
        best = cands[0] if cands else None
        return {"name": g["name"], "year": g["year"], "count": len(files), "highest": g["highest"],
                "candidates": cands, "best": best["volume_id"] if best else None,
                "score": best["score"] if best else 0, "matched": (best["matched"] or 0) if best else 0,
                "confidence": conf}

    # --- answers -------------------------------------------------------------
    def guess_for(self, folder: str):
        """A folder's guess with its state, or None before it was looked at."""
        g = self.cat.import_guess(_key(folder))
        if g is None:
            return None
        return dict(g["guess"] or {}, state=g["state"], error=g["error"])

    def status(self) -> dict:
        recent = [{"id": b["id"], "title": b["title"], "at": b["at"], "undone_at": b["undone_at"]}
                  for b in self.journal.batches(200) if b["kind"] == "import"][:20]
        with self._lock:
            queued = len(self._queue)
        return {"auto": bool(self.auto_fn()), "queue": queued, "checking": self._checking,
                "no_key": not comicvine.ready(self.cv), "busy": self.clock() < self._busy_until, "recent": recent}

    # --- importing -----------------------------------------------------------
    def import_folder(self, folder, volume_id, fmt=None, want_missing=False, auto=False, guess=None) -> dict:
        """Add a ComicVine volume as the series of a library folder, where it is; journalled, so it can be undone.
        {"message", "batch", "matched", "left"}; None when an automatic import finds the folder's import undone."""
        if _is_root(folder, self.roots_fn()):
            raise ImportError_(400, "That's a library folder itself; a series needs a folder of its own")
        with self._import_lock:
            if auto:
                was = self.cat.import_guess(_key(folder))
                if was is not None and was["state"] == "undone":
                    return None
            if volume_id in self.cat.comics_info():
                raise ImportError_(409, "That series is already in the catalogue")
            try:
                self.folders._refuse_used(folder)
            except ApplyError as e:
                raise ImportError_(e.status, e.message)
            try:
                trades.add_from_cv(self.cv, self.cat, tuple(self.roots_fn() or ()), volume_id, fmt, None,
                                   priority="import" if auto else "user", folder=folder,
                                   issue_status="Wanted" if want_missing else "Skipped")
            except trades.AddError as e:
                raise ImportError_(e.status, str(e))
            done = self.library.rematch(folder)
            self.library.wake()
            label = self.cat.series_label(volume_id)
            batch = self.journal.batch("import", "Imported %s from %s" % (label, folder))
            self.journal.imported(batch, volume_id, folder)
        left = len(done["left"])
        msg = "Imported %s%s from %s: %d file%s matched%s" % (
            label, " automatically" if auto else "", folder, done["matched"], "" if done["matched"] == 1 else "s",
            ", %d left to match by hand" % left if left else "")
        self.feed.add("catalogue", msg + (" (undo in Filing history)" if auto else ""))
        return {"message": msg, "batch": batch, "matched": done["matched"], "left": done["left"]}

    def import_sure(self, want_missing=False) -> dict:
        """Import every sure library folder whose volume isn't in the catalogue yet."""
        out = {"imported": 0, "messages": [], "errors": []}
        cached = self.cat.import_guesses()
        for key, (folder, files) in self._add_folders().items():
            c = cached.get(key)
            if not c or c["state"] != "done" or c["fingerprint"] != fingerprint(files):
                continue
            g = c["guess"] or {}
            if (g.get("confidence") != "sure" or not g.get("best") or not _inside(folder, self.roots_fn())
                    or _is_root(folder, self.roots_fn())):
                continue
            if g["best"] in self.cat.comics_info():
                continue
            try:
                r = self.import_folder(folder, g["best"], None, want_missing=bool(want_missing))
            except ImportError_ as e:
                out["errors"].append("%s: %s" % (folder, e.message))
                continue
            out["imported"] += 1
            out["messages"].append(r["message"])
        return out

    # --- undo ----------------------------------------------------------------
    def check_undo(self, batch_id, entries):
        """Why an import batch can't be undone yet, or None."""
        imports = [json.loads(e["src"]) for e in entries if e["op"] == "import"]
        if not imports:
            return None
        at = self.journal.at(batch_id) or 0.0
        for d in imports:
            try:
                label = self.cat.series_label(d["comic_id"])
            except CatalogueError:
                label = d["comic_id"]
            if self.busy_fn(d["comic_id"]):
                return "An issue of %s is being downloaded; undo the import once it's done" % label
            try:
                now_in = self.cat.comic_location(d["comic_id"])
            except CatalogueError:
                now_in = None
            if any(self.journal.filed_into(f, at) for f in {d["folder"], now_in} if f):
                return ("Files have been filed into %s since it was imported; undo those filings first "
                        "(Filing history)" % label)
        return None

    def unimport(self, data) -> list:
        """Take an imported series out again; its files stay and show as unmatched. Problems, said for Frank."""
        cid, folder = data["comic_id"], data["folder"]
        with self._import_lock:
            try:
                self.cat.remove_series(cid)
            except CatalogueError as e:
                return ["Couldn't remove the series %s: %s" % (cid, e)]
            if folder:  # a series that never had a folder (one from Mylar) has no files to match again
                self.library.rematch(folder)
            self.library.wake()
            if not folder:
                return []
            key = _key(folder)
            g = self.cat.import_guess(key)
            # never imported by itself again (Frank can still import it by hand)
            self.cat.save_import_guess(key, g["folder"] if g else folder, g["fingerprint"] if g else "", "undone",
                                       g["guess"] if g else None, self.clock(), None)
        return []

    def unimport_many(self, datas) -> list:
        """Take many imported series out at once (an Import from Mylar undone): one transaction, then one library
        pass matches their files again, instead of a re-match per folder."""
        with self._import_lock:
            folders = {_key(d["folder"]): d["folder"] for d in datas if d.get("folder")}
            try:
                self.cat.remove_series_many([d["comic_id"] for d in datas], sorted(folders.items()), self.clock())
            except CatalogueError as e:
                return ["Couldn't remove the series: %s" % e]
            self.library.wake()
        return []

    # --- Import from... ------------------------------------------------------
    def scan(self, path) -> dict:
        """Look through a folder tree outside the library; each folder holding comics is guessed in the background."""
        if not isinstance(path, str) or not path.strip() or not os.path.isdir(path.strip()):
            raise ImportError_(400, "That isn't a folder this computer can open")
        root = os.path.normpath(path.strip())
        roots = tuple(self.roots_fn() or ())
        if _inside(root, roots) or any(_inside(r, [root]) for r in roots):
            raise ImportError_(400, "That folder is in the library already: its folders are on this page")
        up = root  # the same folder by another name (a share's network path for a mapped drive)
        while True:
            if any(_same_dir(up, r) for r in roots):
                raise ImportError_(400, "That folder is in the library already: its folders are on this page")
            nxt = os.path.dirname(up)
            if nxt == up:
                break
            up = nxt
        found = {}
        for folder, dirs, names in os.walk(root):
            dirs[:] = [d for d in dirs if not skip_dir(d)]
            if any(_same_dir(folder, r) for r in roots):
                raise ImportError_(400, "%s holds the library; pick a folder outside it" % root)
            for n in names:
                if is_comic(n):
                    p = os.path.join(folder, n)
                    try:
                        size = os.path.getsize(p)
                    except OSError:
                        continue
                    home = _folder_of(p)
                    found.setdefault(_key(home), (home, []))[1].append({"path": p, "size": size})
        self._scans[_key(root)] = {"root": root, "folders": found}
        cached = self.cat.import_guesses()
        for key, (folder, files) in found.items():
            self._consider(key, folder, files, cached.get(key), external=True)
        self._wake.set()
        return self.scan_result(root)

    def scan_result(self, path) -> dict:
        s = self._scans.get(_key(os.path.normpath(path)))
        if s is None:
            raise ImportError_(404, "Look through that folder first")
        out = []
        for key, (folder, files) in sorted(s["folders"].items(), key=lambda kv: kv[1][0].lower()):
            out.append({"folder": folder, "count": len(files), "names": [os.path.basename(f["path"]) for f in files[:5]],
                        "guess": self.guess_for(folder), "copied": self._copied.get(key)})
        with self._lock:
            queued = len(self._queue)
        return {"root": s["root"], "folders": out, "queue": queued}

    def _scanned_files(self, folder):
        k = _key(folder)
        for s in self._scans.values():
            if k in s["folders"]:
                return s["folders"][k][1]
        raise ImportError_(404, "Look through that folder first")

    def copy_in(self, folder, volume_id, fmt=None, want_missing=False) -> dict:
        """Copy a scanned folder's comics into the library's folder for the volume (each checked byte for byte;
        nothing overwritten; originals left), and add the series there. Journalled as one import."""
        files = self._scanned_files(folder)
        with self._import_lock:
            if volume_id in self.cat.comics_info():
                raise ImportError_(409, "That series is already in the catalogue")
            roots = tuple(self.roots_fn() or ())
            if not roots:
                raise ImportError_(503, "There's no library folder to copy into")
            try:
                vol = self.cv.volume(volume_id, priority="user")
            except comicvine.ComicVineBusy as e:
                raise ImportError_(503, str(e))
            except comicvine.ComicVineError as e:
                raise ImportError_(502, str(e))
            target = trades.new_folder(self.cat, roots[0], vol, volume_id, fmt or trades.guess_format(
                vol.get("name") or volume_id, vol.get("deck"), vol.get("issues")))
            try:
                self.folders._refuse_used(target)
            except ApplyError as e:
                raise ImportError_(e.status, e.message)
            batch = self.journal.batch("import", "Imported %s (%s) from %s" % (
                vol.get("name") or volume_id, vol.get("start_year") or "?", folder))
            copied, skipped = 0, []
            for f in files:
                dst = os.path.join(target, os.path.basename(f["path"]))
                try:
                    self.journal.copy(batch, f["path"], dst)
                    copied += 1
                except FileExistsError:
                    skipped.append("%s: the library already has a file of that name" % os.path.basename(f["path"]))
                except OSError as e:
                    skipped.append("%s: %s" % (os.path.basename(f["path"]), e))
            if not copied:
                self.journal.undo(batch)
                raise ImportError_(409, "Nothing was copied: " + "; ".join(skipped[:3]))
            try:
                trades.add_from_cv(self.cv, self.cat, roots, volume_id, fmt, None, folder=target,
                                   issue_status="Wanted" if want_missing else "Skipped")
            except trades.AddError as e:
                self.journal.undo(batch)  # the copies go again; the originals never moved
                raise ImportError_(e.status, str(e))
            self.journal.imported(batch, volume_id, target)
            self._copied[_key(folder)] = {"batch": batch, "complete": not skipped}
        self.library.wake()
        msg = "Copied %d file%s of %s into %s%s" % (copied, "" if copied == 1 else "s", folder, target,
                                                    "; %d not copied" % len(skipped) if skipped else "")
        self.feed.add("catalogue", msg)
        return {"message": msg, "batch": batch, "copied": copied, "skipped": skipped, "target": target}

    def originals(self, batch) -> dict:
        """Send an Import from... batch's originals to the Recycle Bin, once every one of them was copied."""
        entries = self.journal.entries(batch)
        copies = [(e["src"], e["dst"]) for e in entries if e["op"] == "copy"]
        if not copies:
            raise ImportError_(404, "No copies in that import")
        if any(e["op"] == "recycle" for e in entries):
            raise ImportError_(409, "Its originals were sent to the Recycle Bin already")
        if any(b["id"] == batch and b["undone_at"] for b in self.journal.batches(500)):
            raise ImportError_(409, "That import was undone")
        if any(_on_network(src) for src, _ in copies):
            raise ImportError_(409, "The originals are on a network share, where Windows has no Recycle Bin and "
                                    "would delete them for good; delete them yourself once you've checked the copies")
        for src, dst in copies:
            if not os.path.isfile(src) or not os.path.isfile(dst) or not _same_bytes(src, dst):
                raise ImportError_(409, "%s isn't fully copied; its originals stay" % os.path.basename(src))
        folder = os.path.dirname(copies[0][0])
        srcs = {_key(s) for s, _ in copies}
        left = [n for n in os.listdir(folder) if is_comic(n) and _key(os.path.join(folder, n)) not in srcs]
        if left:
            raise ImportError_(409, "%d file%s in %s weren't copied; its originals stay" % (
                len(left), "" if len(left) == 1 else "s", folder))
        done = 0
        for src, _ in copies:
            try:
                self.journal.recycle(batch, src)
            except Exception as e:  # noqa: BLE001 - the Recycle Bin's own failures: say which, keep the rest
                raise ImportError_(502, "Sent %d to the Recycle Bin, then %s failed: %s" % (
                    done, os.path.basename(src), e))
            done += 1
        self.feed.add("catalogue", "Sent %d original%s from %s to the Recycle Bin" % (
            done, "" if done == 1 else "s", folder))
        return {"recycled": done}
