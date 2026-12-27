"""Find variant cover files that aren't tied to an issue yet, and work out where each belongs.

Read-only: this walks folders and reads names and sizes, never a file's contents. Moving what it finds is the
Filer's job (Filer.collect_variants), so the moves are journalled and can be undone.
"""
import contextlib
import logging
import os
import re
import threading
import time

import filing
import library_index
import matcher
import variants

log = logging.getLogger(__name__)
COMIC_EXTS = (".cbz", ".cbr", ".cb7", ".zip", ".rar")
_YEAR_AT_END = re.compile(r"\s*\((\d{4})\)\s*$")
_VOLUME_FOLDER = re.compile(r"^v\d{4}$", re.I)


def folders(saved, roots, extra=()) -> list:
    """Where to look: the folders saved in Settings, else the library's own and `extra`, each once."""
    out = []
    for d in saved or [*roots, *extra]:
        if all(os.path.normcase(d) != os.path.normcase(x) for x in out):
            out.append(d)
    return out


def _year(value):
    try:
        return int(str(value)[:4])
    except (TypeError, ValueError):
        return None


def pick_series(name: str, year, series: list):
    """(comic_id, None) for the catalogue series called `name`, or (None, why not). Several of that name: the one
    whose start year is the latest not after `year`; no year, or a tie, is left unmatched rather than guessed."""
    want = matcher.normalise_series(name or "")
    if not want:
        return None, "no series name in the file or its folder"
    cands = [s for s in series if matcher.normalise_series(s.get("name") or "") == want]
    if not cands:
        return None, "no series called %s" % name
    if len(cands) == 1:
        y = _year(cands[0].get("year"))
        if year is not None and y is not None and y > year:  # a file from before the series began isn't it
            return None, "no series called %s started by %d" % (name, year)
        return cands[0]["comic_id"], None
    many = "%d series called %s" % (len(cands), name)
    if year is None:
        return None, many
    started = [(y, s) for s in cands for y in [_year(s.get("year"))] if y is not None and y <= year]
    if not started:
        return None, many
    latest = max(y for y, _ in started)
    top = [s for y, s in started if y == latest]
    if len(top) > 1:
        return None, "%d series called %s" % (len(top), name)
    return top[0]["comic_id"], None


def _folder_hint(path: str):
    """(series name, year) from the folder a file sits in: past a variant subfolder and a V2021-style run folder,
    with a trailing "(2021)" taken as the year."""
    d = os.path.dirname(path)
    if variants.is_variant_folder(os.path.basename(d)):
        d = os.path.dirname(d)
    name = os.path.basename(d)
    if _VOLUME_FOLDER.match(name):
        year, name = int(name[1:]), os.path.basename(os.path.dirname(d))
    else:
        m = _YEAR_AT_END.search(name)
        year = int(m.group(1)) if m else None
        name = _YEAR_AT_END.sub("", name)
    return name, year


def _walk(folders):
    """(path, size) of each comic file under the folders, once each; plus {path, reason} for folders not found."""
    seen, files, missing = set(), [], []
    for folder in folders:
        if not os.path.isdir(folder):
            missing.append(dict(path=folder, reason="folder not found"))
            continue
        for d, _, names in os.walk(folder):
            for n in names:
                if not n.lower().endswith(COMIC_EXTS):
                    continue
                p = os.path.join(d, n)
                k = library_index._key(p)
                if k in seen:
                    continue
                seen.add(k)
                try:
                    files.append((p, os.path.getsize(p)))
                except OSError:
                    continue
    return files, missing


def find(folders, cat, lib) -> dict:
    """{matched: [{key, path, size, comic_id, issue_id, annual, series, number, label, target}],
    unmatched: [{path, reason}]} for variant files under `folders` that aren't tied to an issue."""
    info = cat.comics_info()
    rows_series, rows_issues, assigned = cat.index_inputs()
    idx = library_index.SeriesIndex.build(rows_series, rows_issues, assigned)
    location = {r[0]: r[2] for r in rows_series}
    series = [dict(comic_id=cid, name=s["name"], year=s["year"]) for cid, s in info.items()]
    number = {(r[0], r[1], 1 if r[2] else 0): r[3] for r in rows_issues}
    with getattr(lib, "lock", None) or contextlib.nullcontext():  # a library pass may be changing the rows
        rows = getattr(lib, "rows", None)
        tied = {k for k, r in (rows if rows is not None else {}).items() if r.get("issue_id")}

    files, unmatched = _walk(folders)
    matched = []
    for path, size in files:
        name = os.path.basename(path)
        in_folder = variants.is_variant_folder(os.path.basename(os.path.dirname(path)))
        if not (in_folder or variants.is_variant(name, size)):
            continue
        key = library_index._key(path)
        if key in tied:
            continue
        p = matcher.parse_filename(library_index._as_comic(name))
        hint_name, hint_year = _folder_hint(path)
        year = p.year if p and p.year else hint_year
        cid, why = pick_series(p.series, year, series) if p and p.series else (None, None)
        if cid is None:
            cid, why2 = pick_series(hint_name, hint_year or year, series)
            why = why or why2
        if cid is None:
            unmatched.append(dict(path=path, reason=why))
            continue
        if not location.get(cid):
            unmatched.append(dict(path=path, reason="series has no folder yet"))
            continue
        _, iid, annual, how, why = library_index.match_in_series(name, cid, idx)
        if how == "trade":  # "any file in a one-book trade's folder is that book" never holds for a variant cover
            iid, why = None, "the series is a one-book trade; a variant cover isn't the book"
        if iid is None:
            unmatched.append(dict(path=path, reason=why))
            continue
        target = os.path.join(location[cid], filing.VARIANTS, name)
        if library_index._key(target) == key:
            continue  # already where it belongs: the next library pass ties it
        matched.append(dict(key=key, path=path, size=size, comic_id=cid, issue_id=iid, annual=annual,
                            series=info[cid]["name"], number=number.get((cid, iid, annual)),
                            label=variants.label(name) or "variant", target=target))
    return dict(matched=matched, unmatched=unmatched)


class Count:
    """How many variant covers are waiting to be collected, for the dashboard. Finding them walks every variant folder
    (most of a minute on a big collection), so the last count is kept, and taken again once a day."""
    KEY, EVERY, START_AFTER = "variants_to_collect", 86400, 600

    def __init__(self, cat, find_all, wall=time.time, sleep=time.sleep):
        self.cat, self.find_all, self.wall, self.sleep = cat, find_all, wall, sleep

    def get(self):
        """{count, at}, or None before the first look."""
        return self.cat.settings_get(self.KEY, None)

    def saw(self, n: int):
        self.cat.settings_set(self.KEY, {"count": max(0, int(n)), "at": self.wall()})

    def due(self) -> bool:
        was = self.get()
        return was is None or self.wall() - was["at"] >= self.EVERY

    def run_if_due(self):
        if self.due():
            self.saw(len(self.find_all()["matched"]))

    def start(self):
        threading.Thread(target=self._loop, daemon=True, name="variant-count").start()

    def _loop(self):
        self.sleep(self.START_AFTER)
        while True:
            try:
                self.run_if_due()
            except Exception:  # noqa: BLE001 - never stop the thread
                log.exception("counting the variant covers to collect failed")
            self.sleep(3600)
