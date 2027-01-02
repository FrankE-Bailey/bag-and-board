"""Plan how to match a whole unmatched library folder to a series: which series, what to do, file-to-issue pairs.

Pure functions over the series index and the catalogue's series, and UnmatchedFolders, which applies a plan.
Nothing here opens, moves or renames a file: matching is metadata in the database only.
"""
import collections
import os
import re
import threading
import unicodedata

import comicvine
import matcher
import store
import trades
from editing import EditError
from library_index import SeriesIndex, _folder_of, _key, _parse, match_in_series

_VFOLDER = re.compile(r"^v(\d{4})$", re.I)
_PAREN_YEAR = re.compile(r"^(.*?)\s*\((\d{4})\)\s*$")
_RANK = {"high": 0, "medium": 1, "low": 2}
_NOT_A_SERIES = "folder isn't a series"


def _norm(name: str) -> str:
    """matcher.normalise_series with accents folded first: a folder named "Aragones" matches ComicVine's accented e."""
    flat = unicodedata.normalize("NFKD", name or "")
    return matcher.normalise_series("".join(ch for ch in flat if not unicodedata.combining(ch)))


def folder_identity(folder: str):
    """(name, year, publisher) a folder path implies: ".../Publisher/Name/V2015" or ".../Publisher/Name (2015)"."""
    parts = [p for p in re.split(r"[\\/]+", folder) if p and not re.fullmatch(r"[A-Za-z]:", p)]
    last = parts.pop() if parts else ""
    year = None
    m = _VFOLDER.match(last)
    if m and parts:
        year, last = m.group(1), parts.pop()
    else:
        m = _PAREN_YEAR.match(last)
        if m and m.group(1):
            last, year = m.group(1), m.group(2)
    return last, year, (parts[-1] if parts else None)


def _distance(a, b) -> int:
    try:
        return abs(int(a) - int(b))
    except (TypeError, ValueError):
        return 10 ** 6


def _candidates(norm: str, folder: str, year, publisher, series: dict) -> list:
    """Series named like this, best first: its folder, same year, same publisher, nearest year."""
    found = [c for c, s in series.items() if _norm(s["name"]) == norm]

    def rank(c):
        s = series[c]
        return (_key(s["location"]) != _key(folder) if s.get("location") else True,
                year is None or s.get("year") != year,
                (s.get("publisher") or "").casefold() != (publisher or "").casefold(),
                _distance(s.get("year"), year), c)
    return sorted(found, key=rank)


def _majority_name(files: list):
    names = collections.Counter()
    for f in files:
        p = _parse(os.path.basename(f["path"]))
        if p and p.series:
            names[_norm(p.series)] += 1
    return names.most_common(1)[0][0] if names else None


def _choose(folder, name, year, publisher, files, idx, series, comic_id):
    if comic_id in series:
        return comic_id
    owner = idx.by_folder.get(_key(folder))
    if owner in series:
        return owner
    for norm in (_norm(name), _majority_name(files)):
        found = _candidates(norm, folder, year, publisher, series) if norm else []
        if found:
            return found[0]
    return None


def _pairs(files: list, cid: str, idx) -> list:
    out = []
    for f in files:
        _, iid, annual, _how, reason = match_in_series(os.path.basename(f["path"]), cid, idx)
        if iid is None:
            out.append({"path": f["path"], "size": f["size"], "reason": reason})
            continue
        p = _parse(os.path.basename(f["path"]))
        out.append({"path": f["path"], "size": f["size"], "issue_id": iid, "annual": annual,
                    "number": p.issue if p else None, "conflict": False})
    seen = collections.Counter((x["issue_id"], x["annual"]) for x in out if "issue_id" in x)
    for x in out:
        if "issue_id" in x:
            x["conflict"] = seen[(x["issue_id"], x["annual"])] > 1
    return out


def _inside(folder: str, location: str) -> bool:
    """A folder below (not at) a series' own folder."""
    a, b = _key(folder), _key(location)
    try:
        return a != b and os.path.commonpath([a, b]) == b
    except ValueError:  # other drives
        return False


def folder_plan(folder: str, files: list, idx, series: dict, comic_id=None) -> dict:
    """How to match this folder: its series (or none), the action, each file's issue, and how sure we are."""
    name, year, publisher = folder_identity(folder)
    plan = {"folder": folder, "name": name, "year": year, "publisher": publisher, "count": len(files),
            "action": "add", "confidence": "low", "suggestion": None, "pairs": [], "paired": 0, "pinned_from": None}
    cid = _choose(folder, name, year, publisher, files, idx, series, comic_id)
    if cid is None:
        for f in files:
            p = _parse(os.path.basename(f["path"]))
            plan["pairs"].append({"path": f["path"], "size": f["size"], "number": p.issue if p else None})
        return plan
    s = series[cid]
    plan["suggestion"] = {"comic_id": cid, "name": s["name"], "year": s.get("year"),
                          "publisher": s.get("publisher"), "location": s.get("location")}
    plan["pairs"] = _pairs(files, cid, idx)
    plan["paired"] = sum(1 for x in plan["pairs"] if "issue_id" in x)
    here = bool(s.get("location")) and _key(s["location"]) == _key(folder)
    if not here and s.get("location") and _inside(folder, s["location"]):
        plan["action"] = "files"  # linking would move the series into its own subfolder
    elif not here:
        plan["action"], plan["pinned_from"] = "link", s.get("location")
    elif all(f["reason"] == _NOT_A_SERIES for f in files):
        plan["action"] = "rematch"
    else:
        plan["action"] = "files"
    sure = (_norm(s["name"]) == _norm(name) and year is not None
            and s.get("year") == year and files and plan["paired"] >= 0.8 * len(files))
    plan["confidence"] = "high" if sure else "medium"
    return plan


def order_plans(plans: list) -> list:
    """Surest first, then the biggest folders, then by path."""
    return sorted(plans, key=lambda p: (_RANK[p["confidence"]], -p["count"], p["folder"].lower()))


def _publisher_match(a, b) -> bool:
    a, b = (a or "").casefold().strip(), (b or "").casefold().strip()
    return bool(a and b and (a in b or b in a))


def best_volume(results: list, name: str, year, publisher):
    """volume_id of the likeliest ComicVine result for a folder: same name (required), then same start year, same
    publisher, more issues; ties keep ComicVine's order. None when no result is named like the folder."""
    norm = _norm(name)
    found = [r for r in results if norm and _norm(r.get("name") or "") == norm]
    if not found:
        return None

    def rank(r):
        return (year is not None and str(r.get("start_year")) == str(year),
                _publisher_match(r.get("publisher"), publisher), r.get("issues") or 0)
    return max(found, key=rank)["volume_id"]


def _guess_summary(g):
    """What the page shows of a folder's import guess: no candidate list (the cv answer has that)."""
    if g is None:
        return None
    guess = g["guess"] or {}
    best = next((c for c in guess.get("candidates") or () if c["volume_id"] == guess.get("best")), None)
    return {"state": g["state"], "error": g["error"], "confidence": guess.get("confidence"),
            "score": guess.get("score"), "matched": guess.get("matched"), "count": guess.get("count"),
            "best": best}


ACTIONS = ("rematch", "link", "add", "files")
NO_KEY = "Searching ComicVine needs a ComicVine key (Settings \u2192 Library)"


class ApplyError(Exception):
    """A folder's plan not applied, with the HTTP status to answer and a message for Frank."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status, self.message = status, message


def _label(folder: str) -> str:
    name, year, _ = folder_identity(folder)
    return "%s (%s)" % (name, year) if year else name


def _assign(library, path, cid, iid, annual):
    """A hand match; the index's refusal is a 409 naming the file."""
    try:
        library.assign(path, cid, iid, annual)
    except ValueError as e:
        raise ApplyError(409, "%s: %s" % (path, e))


class UnmatchedFolders:
    """The Unmatched files page's folders: a plan for each, ComicVine's likely volumes, and one call to apply one."""

    def __init__(self, library, cat, editor, cv, roots_fn, feed=None):
        self.library, self.cat, self.editor, self._cv, self.roots_fn, self.feed = \
            library, cat, editor, cv, roots_fn, feed
        self._cv_cache = {}
        self.importer = None  # set by the server: adds go through it (journalled, undoable), and its guesses
        self._locks = collections.defaultdict(threading.Lock)
        self._locks_lock = threading.Lock()

    # --- reading ---------------------------------------------------------
    def _grouped(self) -> dict:
        """_key(series folder) -> (its spelling in the index, its unmatched files)."""
        out = {}
        for f in self.library.unmatched():
            folder = _folder_of(f["path"])
            out.setdefault(_key(folder), (folder, []))[1].append(f)
        return out

    def _series(self):
        rows = self.cat.index_inputs()
        info = self.cat.comics_info()
        series = {cid: {"name": i["name"], "year": i["year"], "publisher": i["publisher"], "location": None}
                  for cid, i in info.items()}
        for cid, _name, location, *_ in rows[0]:
            if cid in series:
                series[cid]["location"] = location
        return SeriesIndex.build(*rows), series

    def folders(self) -> dict:
        """One plan for every folder with unmatched files, surest first; each with its import guess, if any."""
        return store.remembered(getattr(self.cat, "path", None), ("folders", getattr(self.library, "_version", None)), self._folders)

    def _folders(self) -> dict:
        idx, series = self._series()
        guesses = self.cat.import_guesses()
        plans = []
        for key, (folder, files) in self._grouped().items():
            p = folder_plan(folder, files, idx, series)
            p["guess"] = _guess_summary(guesses.get(key))
            plans.append(p)
        return {"folders": order_plans(plans)}

    def plan(self, folder: str, comic_id: str) -> dict:
        """The plan for a folder with a series picked by hand."""
        folder, files = self._grouped().get(_key(folder), (folder, []))
        if not files:
            raise ValueError("Nothing left to match in that folder")
        idx, series = self._series()
        if comic_id not in series:
            raise LookupError("No such series")
        return folder_plan(folder, files, idx, series, comic_id)

    def cv(self, folder: str, name=None) -> dict:
        """ComicVine's volumes named like the folder (or `name`), and the likeliest; kept for the process's life."""
        if name is not None:
            name = name.strip()
            if len(name) < 2:
                raise ValueError("Search ComicVine for a name of 2 letters or more")
        if not comicvine.ready(self._cv):
            raise RuntimeError(NO_KEY)
        own, year, publisher = folder_identity(folder)
        if name is None:
            g = self.cat.import_guess(_key(folder))
            if g and g["state"] in ("done", "undone") and g["guess"] and g["guess"].get("candidates") is not None:
                have = self.cat.comics_info()
                results = [dict(c, in_catalogue=c["volume_id"] in have) for c in g["guess"]["candidates"]]
                return {"results": results, "best": g["guess"].get("best")}
        name = name or own
        k = (_key(folder), name.casefold())
        if k in self._cv_cache:
            return self._cv_cache[k]
        found = self._cv.search_volumes(name)
        have = self.cat.comics_info()
        results = [dict(r, in_catalogue=r["volume_id"] in have,
                        format=trades.guess_format(r.get("name"), r.get("deck"), r.get("issues"))) for r in found]
        out = self._cv_cache[k] = {"results": results, "best": best_volume(results, name, year, publisher)}
        return out

    # --- applying --------------------------------------------------------
    def apply(self, body: dict) -> dict:
        """Apply one plan to a folder: {ok, matched, left, batch, message}."""
        path, action = body.get("path"), body.get("action")
        if not isinstance(path, str) or not path.strip():
            raise ApplyError(400, "Expected a folder path")
        if action not in ACTIONS:
            raise ApplyError(400, "action is one of %s" % ", ".join(ACTIONS))
        with self._locks_lock:
            lock = self._locks[_key(path)]
        with lock:
            folder, files = self._grouped().get(_key(path), (path, []))
            if not files:
                raise ApplyError(409, "Nothing left to match in that folder")
            out = getattr(self, "_" + action)(folder, body)
            out["comic_id"] = self._series_of(folder, action, body)  # for the page's Open series button
            return out

    def _series_of(self, folder, action, body):
        """The series a folder was just matched to, or None when that isn't one series."""
        if action == "link":
            return body.get("comic_id")
        if action == "add":
            return body.get("volume_id")  # a series added from ComicVine is known by its volume id
        if action == "files":
            ids = {it.get("comic_id") for it in body.get("issues") or [] if isinstance(it, dict)}
            return ids.pop() if len(ids) == 1 else None
        for cid, _name, location, *_ in self.cat.index_inputs()[0]:
            if location and _key(location) == _key(folder):
                return cid
        return None

    @staticmethod
    def _reply(done, message, batch=None):
        return {"ok": True, "matched": done["matched"], "left": done["left"], "batch": batch, "message": message}

    @staticmethod
    def _tally(done) -> str:
        left = len(done["left"])
        return "%d matched%s" % (done["matched"], ", %d left" % left if left else "")

    def _rematch(self, folder, body):
        done = self.library.rematch(folder)
        return self._reply(done, "Re-matched %s: %s" % (_label(folder), self._tally(done)))

    def _link(self, folder, body):
        cid = body.get("comic_id")
        if self.editor is None:
            raise ApplyError(503, "Editing isn't set up")
        if not isinstance(cid, str) or not cid:
            raise ApplyError(400, "Expected a comic_id")
        if cid not in self.cat.comics_info():
            raise ApplyError(404, "No such series")
        self._refuse_used(folder, cid)
        here = _key(folder)
        # the series' matches elsewhere become hand matches first, so they stay matched once its folder moves here
        for r in self.library.rows_for(cid):
            if r["issue_id"] and r["how"] != "assigned" and _key(_folder_of(r["path"])) != here:
                _assign(self.library, r["path"], cid, r["issue_id"], r["annual"])
        try:
            out = self.editor.set_series(cid, {"location": folder})
        except EditError as e:
            raise ApplyError(e.status, str(e))
        done = self.library.rematch(folder)
        return self._reply(done, "Linked %s to %s: %s" % (_label(folder), self.cat.series_label(cid), self._tally(done)),
                           out["batch"])

    def _add(self, folder, body):
        vid, fmt = body.get("volume_id"), body.get("format")
        if not isinstance(vid, str) or not vid:
            raise ApplyError(400, "Expected a volume_id")
        self._refuse_used(folder)
        if self.importer is not None:
            from importer import ImportError_
            try:
                out = self.importer.import_folder(folder, vid, fmt, want_missing=bool(body.get("want_missing")))
            except ImportError_ as e:
                raise ApplyError(e.status, e.message)
            return {"ok": True, "matched": out["matched"], "left": out["left"], "batch": out["batch"],
                    "message": out["message"]}
        try:
            message = trades.add_from_cv(self._cv, self.cat, tuple(self.roots_fn() or ()), vid, fmt, self.feed,
                                         folder=folder)
        except trades.AddError as e:
            raise ApplyError(e.status, str(e))
        done = self.library.rematch(folder)
        self.library.wake()
        return self._reply(done, message)

    def _refuse_used(self, folder, cid=None):
        """One folder, one series (as the editor holds): 409 when a series other than `cid` uses this folder."""
        for other, _name, location, *_ in self.cat.index_inputs()[0]:
            if other != cid and location and _key(location) == _key(folder):
                raise ApplyError(409, "%s already uses that folder" % self.cat.series_label(other))

    def _files(self, folder, body):
        items = body.get("issues")
        if not isinstance(items, list) or not items:
            raise ApplyError(400, "Expected issues: [{path, comic_id, issue_id, annual}]")
        here, checked = _key(folder), []
        for it in items:
            if not isinstance(it, dict) or not all(isinstance(it.get(k), str) and it.get(k)
                                                   for k in ("path", "comic_id", "issue_id")):
                raise ApplyError(400, "Expected issues: [{path, comic_id, issue_id, annual}]")
            p, annual = it["path"], 1 if it.get("annual") else 0
            if self.library.row(_key(p)) is None:
                raise ApplyError(400, "%s: it isn't in the library index" % p)
            if _key(_folder_of(p)) != here:
                raise ApplyError(400, "%s: it isn't in that folder" % p)
            if not self.cat.has_issue(it["comic_id"], it["issue_id"], annual):
                raise ApplyError(400, "%s: issue %s isn't in that series" % (p, it["issue_id"]))
            checked.append((p, it["comic_id"], it["issue_id"], annual))
        for p, cid, iid, annual in checked:
            _assign(self.library, p, cid, iid, annual)
        left = [{"path": f["path"], "reason": f["reason"]} for f in self.library.unmatched()
                if _key(_folder_of(f["path"])) == here]
        done = {"matched": len(checked), "left": left}
        return self._reply(done, "Matched files in %s by hand: %s" % (_label(folder), self._tally(done)))
