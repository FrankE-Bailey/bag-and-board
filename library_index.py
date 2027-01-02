"""The library index: every comic file under the library roots, matched to its issue and described.

Files are matched (in order) by a manual assignment, by the filename the catalogue recorded for an issue of the
folder's series, then by the folder's series plus the issue number in the name. Nothing here touches the files.
"""
import collections
import json
import logging
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

import activity
import config
import languages
import matcher
import store
import variants
from catalogue import CatalogueError
from library import is_scan, page_height

log = logging.getLogger(__name__)


_FOREIGN = "foreign-language edition"


def _num_key(number):
    """Issue numbers in reading order: 1, 1.5, 2, 10, then anything that isn't a number."""
    try:
        return (0, float(number), "")
    except (TypeError, ValueError):
        return (1, 0.0, str(number))
_GONE = object()  # a file that vanished between the walk and its measuring

COMIC_EXT = (".cbr", ".cbz", ".cb7", ".pdf", ".zip", ".rar")
_PARSE_EXT = {".zip": ".cbz", ".rar": ".cbr"}  # the matcher only knows comic extensions
_ANNUAL = re.compile(r"\bannual\b", re.I)
# "001.MU", "616A", "7B": a number with a letter suffix is its own issue, never the plain number
_SUFFIXED = re.compile(r"(?:^|[\s#])(\d+)(?:\.([A-Za-z]+)|(?!st\b|nd\b|rd\b|th\b)([A-Za-z]{1,2}))(?=\s|$)")
_BRACKETS = re.compile(r"[\(\[][^\)\]]*[\)\]]")
SKIP_FOLDERS = {"$recycle.bin", "system volume information"}  # and any folder named ".x" or "$x"


def skip_dir(name: str) -> bool:
    """Folders the index never walks: system ones, and any named ".x" or "$x"."""
    return name.lower() in SKIP_FOLDERS or name.startswith((".", "$"))
_NOT_GROUP = {"digital", "c2c", "noads", "webrip", "hybrid", "hd", "f", "fixed", "cover only"}


def _key(path: str) -> str:
    return os.path.normcase(os.path.normpath(path))


def _score(f) -> int:
    """Which copy of a duplicate is worth keeping: the pick points for its name plus 1 per 100 px of page."""
    p = matcher.parse_filename(os.path.basename(f["path"]))
    return (matcher.pick_points(p, config.SCORING_DEFAULTS) if p else 0) + (f["height"] or 0) // 100


def is_comic(name: str) -> bool:
    return name.lower().endswith(COMIC_EXT)


def _year(*dates):
    out = []
    for d in dates:
        if d and len(d) >= 4 and d[:4].isdigit() and d[:4] != "0000":
            out.append(int(d[:4]))
    return out


def _in_variants_folder(path: str) -> bool:
    return variants.is_variant_folder(os.path.basename(os.path.dirname(path)))


def _folder_of(path: str) -> str:
    """The folder a file belongs to for matching: a variants folder's files belong to its parent."""
    folder = os.path.dirname(path)
    return os.path.dirname(folder) if _in_variants_folder(path) else folder


def _as_comic(name: str) -> str:
    stem, ext = os.path.splitext(name)
    return stem + _PARSE_EXT.get(ext.lower(), ext)


def _parse(name: str):
    return matcher.parse_filename(_as_comic(name))


@dataclass
class SeriesIndex:
    by_folder: dict = field(default_factory=dict)      # _key(series folder) -> comic_id
    by_recorded_name: dict = field(default_factory=dict)  # (comic_id, filename.lower()) -> (issue_id, annual)
    by_number: dict = field(default_factory=dict)      # (comic_id, annual, number) -> [(issue_id, [years])]
    annual_series: set = field(default_factory=set)    # series whose own name says Annual
    collected: dict = field(default_factory=dict)      # comic_id of a trade, GN or HC series -> its main issue ids
    assignments: dict = field(default_factory=dict)    # _key(path) -> (comic_id, issue_id, annual)
    names: dict = field(default_factory=dict)          # comic_id -> series name
    languages: dict = field(default_factory=dict)      # comic_id -> the one its files must be in, where it has its own
    known: set = field(default_factory=set)            # (comic_id, issue_id, annual) of every issue

    @classmethod
    def build(cls, rows_series, rows_issues, assignments):
        idx = cls()
        for row in rows_series:
            cid, name, location = row[:3]
            idx.names[cid] = name or ""
            idx.languages[cid] = row[4] if len(row) > 4 else None
            if len(row) > 3 and row[3] in ("trade", "gn", "hc"):
                idx.collected[cid] = []
            if location:
                idx.by_folder[_key(location)] = cid
            if name and _ANNUAL.search(name):
                idx.annual_series.add(cid)
        known = idx.known
        for cid, iid, annual, number, issue_date, release_date, location in rows_issues:
            annual = 1 if annual else 0
            known.add((cid, iid, annual))
            if not annual and cid in idx.collected:
                idx.collected[cid].append(iid)
            if location:
                idx.by_recorded_name[(cid, os.path.basename(location.replace("\\", "/")).lower())] = (iid, annual)
            if number is not None and str(number).strip():
                k = (cid, annual, matcher.normalise_issue(str(number)))
                idx.by_number.setdefault(k, []).append((iid, _year(issue_date, release_date)))
        # a hand match to an issue the catalogue no longer has is dropped: the file is matched afresh
        idx.assignments = {k: v for k, v in assignments.items() if (v[0], v[1], 1 if v[2] else 0) in known}
        return idx


def _twin_key(r):
    """A variant cover's identity: its issue, its label without spaces and punctuation, and its size."""
    return (r["comic_id"], r["issue_id"], r["annual"], re.sub(r"[^a-z0-9]+", "", (r["variant"] or "").lower()),
            r.get("size"))


def _variant_twins(rows) -> dict:
    """The variant covers held more than once: twin key -> their rows (two or more)."""
    out = collections.defaultdict(list)
    for r in rows:
        if r["issue_id"] and r["variant"] and r.get("size"):
            out[_twin_key(r)].append(r)
    return {k: v for k, v in out.items() if len(v) > 1}


def _trade_volume(path: str):
    """A one-book trade's own volume number from its file name ("... v05 - Lost In The Plot"), or None."""
    t = matcher.parse_trade(_as_comic(os.path.basename(path)))
    return int(t.number) if t and t.marked and t.number and t.number.isdigit() else None


def match_file(path: str, idx: SeriesIndex):
    """(comic_id, issue_id, annual, how, reason): how is 'assigned', 'recorded' or 'number'; reason says why not."""
    a = idx.assignments.get(_key(path))
    if a:
        return a[0], a[1], 1 if a[2] else 0, "assigned", None
    cid = idx.by_folder.get(_key(_folder_of(path)))
    if cid is None:
        return None, None, None, None, "folder isn't a series"
    return match_in_series(os.path.basename(path), cid, idx)


def match_in_series(name: str, cid: str, idx: SeriesIndex):
    """(comic_id, issue_id, annual, how, reason) for a file of this name in series cid: its recorded name, a
    one-book trade, then its issue number (and year, between issues sharing a number)."""
    foreign = matcher.foreign_edition(name)
    if foreign and languages.refused(name, idx.languages.get(cid)) and not matcher.foreign_edition(idx.names.get(cid, "")):
        return None, None, None, None, _FOREIGN + " (%s), not this series" % foreign
    story = matcher.one_story(name)
    if story:
        return None, None, None, None, "only one story from the issue (%s), not the whole comic" % story
    hit = idx.by_recorded_name.get((cid, name.lower()))
    if hit:
        return cid, hit[0], hit[1], "recorded", None
    p = _parse(name)
    number = p.issue if p else None
    mains = idx.collected.get(cid)
    if mains is not None and len(mains) == 1 and not _ANNUAL.search(name) and is_comic(name):
        # a one-book trade's folder holds that book: whatever its file is called
        return cid, mains[0], 0, "trade", None
    if mains:
        t = matcher.parse_trade(_as_comic(name))
        if t and t.marked and t.number:
            number = t.number
    sx = None
    for m in _SUFFIXED.finditer(_BRACKETS.sub(" ", os.path.splitext(name)[0].replace("_", " "))):
        sx = m
    if sx and (number is None or matcher.normalise_issue(sx.group(1)) == number):
        number = str(int(sx.group(1))) + ("." + sx.group(2) if sx.group(2) else sx.group(3)).lower()
    if number is None:
        return None, None, None, None, "no issue number in the name"
    annual = 1 if _ANNUAL.search(name) and cid not in idx.annual_series else 0
    what = ("annual #%s" if annual else "#%s") % number
    cands = idx.by_number.get((cid, annual, number), [])
    if not cands:
        return None, None, None, None, "no %s in this series" % what
    if len(cands) > 1:
        if not p or p.year is None:
            return None, None, None, None, "%s matches %d issues" % (what, len(cands))
        dist = sorted((min((abs(y - p.year) for y in years), default=10 ** 6), iid) for iid, years in cands)
        if dist[0][0] == dist[1][0]:
            return None, None, None, None, "%s matches %d issues" % (what, len(cands))
        return cid, dist[0][1], annual, "number", None
    return cid, cands[0][0], annual, "number", None


def _group(tags):
    for t in reversed(tags):
        low = t.lower()
        if low.startswith("digital-"):
            return t[len("digital-"):] or None
        if low not in _NOT_GROUP:
            return t
    return None


def describe(path: str, size, height) -> dict:
    """tags, release group, kind ('digital' | 'scan' | 'unknown') and variant label (None: not a variant)."""
    name = os.path.basename(path)
    p = _parse(name)
    tags = list(p.tags) if p else []
    if matcher.is_digital(_as_comic(name)) or (height and not is_scan(height)):
        kind = "digital"
    elif height and is_scan(height):
        kind = "scan"
    else:
        kind = "unknown"
    variant = None
    if _in_variants_folder(path) or variants.is_variant(name, size):
        variant = variants.label(name) or "variant"
    return dict(tags=tags, grp=_group(tags), kind=kind, variant=variant)


def _made(st):
    """When a file was made on this drive; where the system doesn't say, when it was last changed."""
    return getattr(st, "st_birthtime", st.st_ctime if os.name == "nt" else st.st_mtime)


class LibraryIndex:
    """Walks the library roots, keeps one row per comic file in app.db, and answers from those rows.

    Also stands in for the old LibraryScan: scans(), note(), status() and start() keep their shapes."""

    def __init__(self, cat, roots=(), json_cache=None, measure=None, feed=None, every: float = 6 * 3600,
                 workers: int = 2, walk=os.walk, clock=time.time, annuals_on: bool = True):
        self.cat, self.roots, self.json_cache = cat, tuple(roots), json_cache
        self.annuals_on = annuals_on  # Upgrade mode lists annuals only when annuals are on
        self.measure = measure or page_height
        self.feed = feed or activity.FEED
        self.every, self.workers, self.walk, self.clock = every, workers, walk, clock
        self.lock = threading.RLock()       # self.rows and the progress fields
        self.edit_lock = threading.RLock()  # one writer of app.db's files at a time: a pass's swap, note, assign
        self.pass_lock = threading.Lock()
        self._wake = threading.Event()  # wake(): the sleeping loop starts its next pass at once
        self.state, self.done, self.total, self.finished_at, self.error = "idle", 0, 0, None, None
        self._edits = None  # while a pass runs: changes made meanwhile, applied again to its result
        self._listeners = []  # on_pass(fn): called after each finished pass
        self._stats, self._issues, self._version = None, None, 0  # _version goes up with every change of self.rows
        self._cache = None
        try:
            self.rows = {r["key"]: r for r in cat.files()}  # the last pass, so answers are right from the start
        except CatalogueError as e:
            log.warning("library index not loaded: %s", e)
            self.rows = {}

    # --- roots -----------------------------------------------------------
    def default_roots(self) -> list:
        """The deepest folder holding every series folder (one per drive)."""
        series = self.cat.index_inputs()[0]
        by_drive = collections.defaultdict(list)
        for _, _, loc, *_ in series:
            if loc:
                n = os.path.normpath(loc)
                by_drive[os.path.splitdrive(n)[0].lower()].append(n)
        out = []
        for locs in by_drive.values():
            try:
                out.append(os.path.commonpath(locs))
            except ValueError:
                out.extend(sorted(set(locs)))
        return out

    def roots_now(self) -> tuple:
        """config.ini's roots (else the deepest folder holding every series folder), plus folders saved in the
        app (Import from Mylar adds Mylar's library folder there) that aren't inside one of those already."""
        out = list(self.roots or store.remembered(getattr(self.cat, "path", None), "default_roots", self.default_roots))
        try:
            saved = self.cat.settings_get("library_roots", []) or []
        except CatalogueError:
            saved = []
        for r in saved:
            if not isinstance(r, str) or not r.strip():
                continue
            k = _key(r)
            if not any(k == _key(x) or k.startswith(_key(x).rstrip("\\/") + os.sep) for x in out):
                out.append(r)
        return tuple(out)

    # --- a pass ------------------------------------------------------------
    def start(self):
        threading.Thread(target=self._loop, daemon=True, name="library-index").start()

    def run_once(self):
        with self.pass_lock:
            try:
                self._pass()
            finally:
                with self.lock:
                    self._edits = None

    def _pass(self):
        try:
            series, issues, assigned = self.cat.index_inputs()
            roots = self.roots_now()
        except CatalogueError as e:
            return self._fail("couldn't read the catalogue: %s" % e)
        if not roots:
            return self._fail("no library folder: no series has a folder yet")
        idx = SeriesIndex.build(series, issues, assigned)
        with self.lock:
            self.state, self.done, self.total, self.error, self._edits = "running", 0, 0, None, []
        paths, errors, skipped = {}, [], []
        for root in roots:
            if not os.path.isdir(root):
                errors.append("%s can't be reached" % root)
                break

            def onerror(e, root=root):
                # a locked folder below the root is skipped (its files keep their last rows); anything else,
                # like the drive going to sleep, stops the pass
                f = getattr(e, "filename", None)
                if isinstance(e, PermissionError) and f and _key(f) != _key(root):
                    skipped.append(f)
                else:
                    errors.append(e)
            for folder, dirs, names in self.walk(root, onerror=onerror):
                if errors:
                    break
                dirs[:] = [d for d in dirs if not skip_dir(d)]
                for n in names:
                    if is_comic(n):
                        p = os.path.join(folder, n)
                        paths.setdefault(_key(p), p)
            if errors:
                break
        if errors:
            return self._fail("couldn't read the library: %s" % errors[0])
        entries, made = [], {}
        for key, p in paths.items():
            try:
                st = os.stat(p)
            except OSError:
                if not os.path.isdir(os.path.dirname(p)):
                    return self._fail("%s stopped answering during the pass; kept the last index" % os.path.dirname(p))
                continue
            entries.append((key, p, st.st_size, int(st.st_mtime)))
            made[key] = _made(st)
        with self.lock:
            self.total = len(entries)
            old = dict(self.rows)
        heights, need = {}, []
        for key, p, size, mtime in entries:
            r = old.get(key)
            c = self._json().get(key)
            if r and r["size"] == size and r["mtime"] == mtime:
                heights[key] = r["height"]
            elif c and c[0] == size and c[1] == mtime:
                heights[key] = c[2]
            else:
                need.append((key, p))
        with self.lock:
            self.done = len(heights)
        if need:
            with ThreadPoolExecutor(self.workers, thread_name_prefix="library-measure") as ex:
                for (key, _), h in zip(need, ex.map(lambda kp: self._measure(kp[1]), need)):
                    heights[key] = h
                    with self.lock:
                        self.done += 1
        # a file that vanished after the walk is only believed gone if its folder (and the root) still answers:
        # a drive that dropped out mid-pass must not record the library as emptied
        for root in roots:
            if not os.path.isdir(root):
                return self._fail("%s stopped answering during the pass; kept the last index" % root)
        for key, p, _, _ in entries:
            if heights.get(key) is _GONE and not os.path.isdir(os.path.dirname(p)):
                return self._fail("%s stopped answering during the pass; kept the last index" % os.path.dirname(p))
        now = self.clock()
        rows = {}
        for key, p, size, mtime in entries:
            h = heights.get(key)
            if h is _GONE:
                continue
            match, r = match_file(p, idx), old.get(key)
            if (match[4] or "").startswith(_FOREIGN) and r and (r["comic_id"], r["issue_id"], r["annual"]) in idx.known:
                # already here as that issue: a language no longer wanted isn't searched for, but what's held stays
                match = r["comic_id"], r["issue_id"], r["annual"], r["how"], None
            rows[key] = self._row(p, key, size, mtime, h, match, now)
        if skipped:
            locked = tuple(_key(f) + os.sep for f in skipped)
            for k, r in old.items():
                if k not in rows and k.startswith(locked):
                    rows[k] = r
            self.feed.add("library", "Library: couldn't open %d folder%s; kept their files from the last pass"
                          % (len(skipped), "" if len(skipped) == 1 else "s"), skipped[:20], level="error")
        with self.edit_lock:
            with self.lock:
                for op, x in self._edits or []:
                    if op == "put":
                        rows[x["key"]] = x
                    elif op == "drop":
                        rows.pop(x, None)
                    else:  # an upgrade replaced this issue's file: its copies that are gone go too
                        rows = {k: r for k, r in rows.items() if k == x[2] or (r["comic_id"], r["issue_id"]) != x[:2]
                                or os.path.exists(r["path"])}
            try:
                self.cat.replace_files(list(rows.values()), now, self._first_dates(made, now))
                vols = [(r["comic_id"], r["issue_id"], v) for r in rows.values()
                        if r.get("how") == "trade" and not r.get("variant")
                        for v in [_trade_volume(r["path"])] if v]
                if vols:
                    self.cat.fill_trade_volumes(vols)
            except CatalogueError as e:
                return self._fail("couldn't save the library index: %s" % e)
            with self.lock:
                self.rows = rows
                self._changed()
                self.state, self.finished_at = "done", now
        for fn in list(self._listeners):
            try:
                fn()
            except Exception:
                log.exception("a library pass listener failed")
        st = self.status()
        self.feed.add("library", "Library: {:,} files — {:,} matched, {:,} unmatched, {:,} scans, {:,} duplicates".format(
            st["files"], st["matched"], st["unmatched"], st["scans"], st["duplicates"]))

    def _first_dates(self, made, now):
        """The dates for issues that were here before dates were kept: when the app filed it, else when its file was made.
        None once that's done: from then on an issue is dated when it comes in."""
        filed = self.cat.filed_times()
        if filed is None:
            return None
        out = {k: min(t, now) for k, t in made.items()}
        for path, at in filed:
            k = _key(path)
            if k in out:
                out[k] = at
        return out

    def _row(self, p, key, size, mtime, h, match, now):
        cid, iid, annual, how, reason = match
        d = describe(p, size, h)
        return dict(key=key, path=p, size=size, mtime=mtime, height=h, comic_id=cid, issue_id=iid, annual=annual,
                    how=how, reason=reason, tags=d["tags"], grp=d["grp"], kind=d["kind"], variant=d["variant"],
                    seen_at=now)

    def _measure(self, path):
        try:
            return self.measure(path)
        except Exception:  # noqa: BLE001 - an unreadable file is recorded unmeasured, a vanished one dropped
            return None if os.path.exists(path) else _GONE

    def _json(self) -> dict:
        """The old library check's page heights (data/library-cache.json), so nothing is measured twice."""
        if self._cache is None:
            self._cache = {}
            if self.json_cache:
                try:
                    with open(self.json_cache, encoding="utf-8") as f:
                        self._cache = {_key(k): v for k, v in json.load(f).items()}
                except (OSError, ValueError, AttributeError):
                    pass
        return self._cache

    def _fail(self, msg):
        with self.lock:
            self.state, self.error = "error", msg
        self.feed.add("library", "Library index failed: %s" % msg, level="error")

    def on_pass(self, fn):
        """fn() is called after every pass that finished (the importer guesses new folders then)."""
        self._listeners.append(fn)

    def wake(self):
        """Start the next pass now (after a series' folder or name was edited), or right after the running one."""
        self._wake.set()

    def _loop(self):
        while True:
            self._wake.clear()  # cleared before the pass, so a wake during it still brings the next one
            try:
                self.run_once()
            except Exception:
                log.exception("library index failed")
                with self.lock:
                    self.state = "error"
            self._wake.wait(self.every)

    # --- changes between passes ----------------------------------------------
    def _changed(self):
        """Under lock: self.rows isn't what it was, so nothing counted from it holds."""
        self._stats = self._issues = None
        self._version += 1

    def _put(self, row, drop=(), replaced=False):
        """Under edit_lock: one file's row saved now, and again over the running pass's result."""
        self.cat.upsert_file(row)
        if drop:
            self.cat.delete_files(drop)
        with self.lock:
            self.rows[row["key"]] = row
            for k in drop:
                self.rows.pop(k, None)
            self._changed()
            if self._edits is not None:
                self._edits.append(("put", row))
                self._edits.extend(("drop", k) for k in drop)
                if replaced:
                    self._edits.append(("gone", (row["comic_id"], row["issue_id"], row["key"])))

    def forget(self, keys):
        """Files just sent away on purpose (a series removed with its files): their rows go now, not at the next pass."""
        keys = list(keys)
        if not keys:
            return
        with self.edit_lock:
            self.cat.delete_files(keys)
            with self.lock:
                for k in keys:
                    self.rows.pop(k, None)
                self._changed()
                if self._edits is not None:
                    self._edits.extend(("drop", k) for k in keys)

    def note(self, issue_id: str, path: str, height, comic_id=None, annual=None):
        """An upgrade just replaced an issue's file: record the new one, and forget its copies that are gone.
        comic_id/annual say which copy of the issue it was (one IssueID can be in two series)."""
        try:
            k = (comic_id, 1 if annual else 0) if comic_id is not None else self.cat.issue_key(issue_id)
            if k is None:
                return
            cid, annual = k
            st = os.stat(path)
            key = _key(path)
            with self.edit_lock:
                self.cat.set_assignment(key, cid, issue_id, annual)
                with self.lock:
                    drop = [rk for rk, r in self.rows.items() if rk != key and r["issue_id"] == issue_id
                            and r["comic_id"] == cid and not os.path.exists(r["path"])]
                row = self._row(path, key, st.st_size, int(st.st_mtime), height,
                                (cid, issue_id, annual, "assigned", None), self.clock())
                self._put(row, drop, replaced=True)
                self.cat.set_issue_file_name(cid, issue_id, annual, os.path.basename(path))
        except (OSError, CatalogueError) as e:
            log.warning("upgraded file not recorded in the library index: %s", e)

    def assign(self, path: str, comic_id: str, issue_id: str, annual=False):
        """Match a file to an issue by hand; kept for every later pass."""
        key = _key(path)
        annual = 1 if annual else 0
        with self.edit_lock:
            with self.lock:
                r = self.rows.get(key)
            if r is None:
                raise ValueError("%s isn't in the library index" % path)
            if not self.cat.has_issue(comic_id, issue_id, annual):
                raise ValueError("issue %s isn't in that series" % issue_id)
            self.cat.set_assignment(key, comic_id, issue_id, annual)
            self._put(dict(r, comic_id=comic_id, issue_id=issue_id, annual=annual, how="assigned", reason=None))

    def rematch(self, folder: str) -> dict:
        """Match again the indexed files in one folder (and its variant-cover subfolder), now: for a folder
        just given to a series. {"matched": n, "left": [{"path", "reason"}, ...]}."""
        want = _key(folder)
        with self.edit_lock:
            idx = SeriesIndex.build(*self.cat.index_inputs())
            with self.lock:
                rows = [r for r in self.rows.values() if _key(_folder_of(r["path"])) == want]
            matched, left = 0, []
            for r in rows:
                cid, iid, annual, how, reason = match_file(r["path"], idx)
                self._put(dict(r, comic_id=cid, issue_id=iid, annual=annual, how=how, reason=reason))
                if iid:
                    matched += 1
                else:
                    left.append({"path": r["path"], "reason": reason})
        return {"matched": matched, "left": left}

    # --- answers -------------------------------------------------------------
    def row(self, key: str):
        """One indexed file's row, by its key, or None."""
        with self.lock:
            r = self.rows.get(key)
            return dict(r) if r else None

    def _kept(self, key, work):
        """work()'s list, remembered until a file or the database changes (store.remembered)."""
        with self.lock:
            key = ("library", self._version, self.annuals_on) + key
        path = getattr(self.cat, "path", None)
        return store.remembered(path, key, work) if path else work()

    def rows_for(self, comic_id=None) -> list:
        """Every indexed file's row, or one series' (comic_id)."""
        with self.lock:
            return [dict(r) for r in self.rows.values() if comic_id is None or r["comic_id"] == comic_id]

    def sample_file(self):
        """A matched file that isn't a variant, one with tags when there is one: what the naming preview renames."""
        with self.lock:
            rows = sorted((r for r in self.rows.values() if r["issue_id"] and not r["variant"]),
                          key=lambda r: (not r["tags"], r["path"].lower()))
        return dict(rows[0]) if rows else None

    def files_for(self, comic_id: str, issue_id: str, annual) -> list:
        """An issue's files that aren't variants, as {path, kind, height}: what filing compares a download with."""
        return [dict(path=r["path"], kind=r["kind"], height=r["height"])
                for r in self._by_issue().get((comic_id, issue_id, 1 if annual else 0), ())]

    def _by_issue(self):
        """(comic_id, issue_id, annual) -> its matched files that aren't variants. Kept until a file changes: not to be
        changed."""
        with self.lock:
            if self._issues is None:
                out = {}
                for r in self.rows.values():
                    if r["issue_id"] and not r["variant"]:
                        out.setdefault((r["comic_id"], r["issue_id"], r["annual"]), []).append(r)
                self._issues = out
            return self._issues

    def status(self) -> dict:
        with self.lock:
            if self._stats is None:
                rows = list(self.rows.values())
                full = [r for r in rows if r["issue_id"] and not r["variant"]]
                per = collections.Counter((r["comic_id"], r["issue_id"], r["annual"]) for r in full)
                kinds = collections.Counter(r["kind"] for r in full)
                self._stats = dict(files=len(rows), matched=sum(1 for r in rows if r["issue_id"]),
                                   unmatched=sum(1 for r in rows if not r["issue_id"]),
                                   scans=kinds["scan"], digital=kinds["digital"], unknown=kinds["unknown"],
                                   variants=sum(1 for r in rows if r["issue_id"] and r["variant"]),
                                   duplicates=sum(1 for n in per.values() if n > 1)
                                   + len(_variant_twins(rows)))
            out = dict(self._stats, state=self.state, done=self.done, total=self.total,
                       finished_at=self.finished_at, error=self.error)
        try:
            out["upgradable"] = len(self.scans())  # what Upgrade mode lists
        except CatalogueError:
            out["upgradable"] = None
        return out

    def scans(self, comic_id=None) -> list:
        """Issues whose every copy is a scan: Upgrade mode's list. path/height are the tallest copy's.
        The files say what's here, not the recorded status: a comic the app filed keeps its Wanted or Skipped. Never
        an Ignored issue or a deleted annual, and annuals only with annuals on."""
        return [dict(i) for i in self._kept(('scans', comic_id), lambda: self._scans(comic_id))]

    def _scans(self, comic_id):
        info = self.cat.issue_info()
        out = []
        for (cid, iid, annual), files in self._by_issue().items():
            if comic_id is not None and cid != comic_id:
                continue
            if not all(f["kind"] == "scan" for f in files) or (cid, iid, annual) not in info:
                continue
            i = info[(cid, iid, annual)]
            if i["status"] == "Ignored" or i["deleted"] or (annual and not self.annuals_on):
                continue
            best = max(files, key=lambda f: (f["height"] or 0, f["size"] or 0))
            i = info[(cid, iid, annual)]
            out.append(dict(issue_id=iid, comic_id=cid, series=i["series"], number=i["number"], year=i["year"],
                            annual=bool(annual), status=i["status"], path=best["path"], height=best["height"]))
        return sorted(out, key=lambda x: (x["comic_id"], x["annual"], x["path"].lower()))

    def held(self, comic_id=None) -> list:
        """Issues with at least one copy that isn't a variant: what a variant search looks for covers of.
        Annuals only with annuals on, never a deleted issue."""
        return [dict(i) for i in self._kept(('held', comic_id), lambda: self._held(comic_id))]

    def _held(self, comic_id):
        info = self.cat.issue_info()
        out = []
        for (cid, iid, annual) in self._by_issue():
            if (comic_id is not None and cid != comic_id) or (cid, iid, annual) not in info:
                continue
            i = info[(cid, iid, annual)]
            if i["deleted"] or (annual and not self.annuals_on):
                continue
            out.append(dict(issue_id=iid, comic_id=cid, series=i["series"], number=i["number"], year=i["year"],
                            annual=bool(annual), status=i["status"]))
        return sorted(out, key=lambda x: (x["comic_id"], x["annual"], _num_key(x["number"])))

    def duplicates(self) -> list:
        """Issues with more than one copy, and variant covers held twice (variant: the cover's label)."""
        return [dict(i) for i in self._kept(('duplicates',), lambda: self._duplicates())]

    def _duplicates(self):
        info = self.cat.issue_info()
        out = []
        with self.lock:
            twins = _variant_twins(list(self.rows.values()))
        groups = [(k, files, None) for k, files in self._by_issue().items()]
        groups += [(k[:3], files, max((f["variant"] for f in files), key=len)) for k, files in twins.items()]
        for (cid, iid, annual), files, label in groups:
            if len(files) < 2:
                continue
            i = info.get((cid, iid, annual), {})
            shown = [dict(key=f["key"], path=f["path"], kind=f["kind"], height=f["height"], grp=f["grp"], size=f["size"],
                          tags=f["tags"] or [], score=_score(f)) for f in sorted(files, key=lambda f: f["path"].lower())]
            best = max(shown, key=lambda f: (f["score"], f["size"] or 0))
            out.append(dict(comic_id=cid, issue_id=iid, annual=bool(annual), series=i.get("series"),
                            number=i.get("number"), files=shown, best=best["path"], variant=label))
        return sorted(out, key=lambda d: ((d["series"] or "").lower(), d["annual"], d["files"][0]["path"].lower()))

    def copies_of(self, key: str) -> list:
        """The copies a "keep this one" on the Duplicates page weighs: the issue's other copies, or for a variant
        cover the other copies of that same cover. This file included; [] when it isn't matched."""
        with self.lock:
            row = self.rows.get(key)
            if row is None or not row["issue_id"]:
                return []
            if not row["variant"]:
                return [dict(r) for r in self.rows.values() if r["issue_id"] and not r["variant"]
                        and (r["comic_id"], r["issue_id"], r["annual"]) == (row["comic_id"], row["issue_id"], row["annual"])]
            k = _twin_key(row)
            return [dict(r) for r in self.rows.values() if r["issue_id"] and r["variant"] and _twin_key(r) == k]

    def known(self, path):
        """The indexed path for path (same file, any spelling), or None: only these are served or opened."""
        if not path or not isinstance(path, str):
            return None
        with self.lock:
            r = self.rows.get(_key(path))
        return r["path"] if r else None

    def variants(self, comic_id=None) -> list:
        info = self.cat.issue_info()
        with self.lock:
            rows = [r for r in self.rows.values() if r["issue_id"] and r["variant"]
                    and (comic_id is None or r["comic_id"] == comic_id)]
        return [dict(key=r["key"], path=r["path"], comic_id=r["comic_id"], issue_id=r["issue_id"],
                     number=info.get((r["comic_id"], r["issue_id"], r["annual"]), {}).get("number"), label=r["variant"],
                     annual=1 if r["annual"] else 0, size=r.get("size"))
                for r in sorted(rows, key=lambda r: r["path"].lower())]

    def unmatched(self) -> list:
        with self.lock:
            rows = [r for r in self.rows.values() if not r["issue_id"]]
        return [dict(path=r["path"], reason=r["reason"], size=r["size"])
                for r in sorted(rows, key=lambda r: r["path"].lower())]
