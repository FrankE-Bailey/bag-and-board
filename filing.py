"""Filing a finished download: unpack it, check it, confirm it's the issue, decide what to do, then name and place
it in the library, with every move journalled so it can be undone.

A download that can't be filed stays in staging\\<IssueID>\\ with a ".held" file saying why; nothing files a held
folder by itself."""
import filecmp
import logging
import os
import re
import subprocess
import threading
import time
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass, field

import activity
import comicinfo
import convert
import journal as journal_mod
import library
import library_index
import matcher
import naming
import trades

log = logging.getLogger(__name__)
HOLD_MARK = ".held"
COMIC_EXT = tuple("." + e for e in matcher.EXTENSIONS)  # .cbr .cbz .cb7 .pdf
VARIANTS = "Variants"  # a series folder's subfolder for variant covers
MAX_PATH = 240  # a target path this long or longer is held: Windows tools choke near 260
MAX_INFO = 1 << 20  # a ComicInfo.xml bigger than this is ignored
UNRAR_TIMEOUT = 600
# a rar set's volumes: x.rar + x.r00, x.r01 ... or x.part1.rar, x.part2.rar ...
_PART = re.compile(r"^(?P<stem>.+)\.part(?P<n>\d+)\.rar$", re.I)
_OLD_STYLE = re.compile(r"^(?P<stem>.+)\.(?:rar|r\d{2,3})$", re.I)


class FilingError(Exception):
    """Why a download can't be filed, said for Frank."""


@dataclass
class Checked:
    height: int | None
    kind: str  # digital | scan | unknown
    info: dict | None  # ComicInfo.xml's Series, Number, Volume and Year, when the archive has one


def _is_comic(name):
    return name.lower().endswith(COMIC_EXT)


def _rar_sets(names):
    """{stem: [volume names]} for the rar sets among names, each list with its first volume first."""
    sets = {}
    for n in names:
        m = _PART.match(n) or _OLD_STYLE.match(n)
        if m:
            sets.setdefault(m.group("stem"), []).append(n)

    def order(n):
        m = _PART.match(n)
        if m:
            return int(m.group("n"))
        return -1 if n.lower().endswith(".rar") else int(re.search(r"(\d+)$", n).group(1))
    return {stem: sorted(v, key=order) for stem, v in sets.items()}


def staged(folder: str) -> list:
    """Names of the comic files and rar-set volumes in a staging folder."""
    try:
        names = sorted(os.listdir(folder))
    except OSError:
        return []
    vols = {n for v in _rar_sets(names).values() for n in v}
    return [n for n in names if (_is_comic(n) or n in vols) and os.path.isfile(os.path.join(folder, n))]


def _comics(folder):
    return [os.path.join(folder, n) for n in sorted(os.listdir(folder))
            if _is_comic(n) and os.path.isfile(os.path.join(folder, n))]


def _unrar(run, args):
    return run(args, capture_output=True, timeout=UNRAR_TIMEOUT, stdin=subprocess.DEVNULL,
               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def _listing(run, unrar, path):
    r = _unrar(run, [unrar, "lb", path])
    if r.returncode != 0:
        raise FilingError("%s can't be opened (unrar said %d)" % (os.path.basename(path), r.returncode))
    out = r.stdout.decode("utf-8", "replace") if isinstance(r.stdout, bytes) else (r.stdout or "")
    return [line.strip() for line in out.splitlines() if line.strip()]


def unpack(folder: str, unrar=library.UNRAR, run=subprocess.run, recycle=None) -> list:
    """Unpack any rar sets in a staging folder; returns the comic files now in it. A set holding comics has them
    extracted and its volumes recycled; a single .rar holding only pages is a comic, renamed .cbr."""
    sets = _rar_sets(sorted(os.listdir(folder)))
    if sets and recycle is None:
        from downloads import recycle  # late: downloads imports this module
    for stem, vols in sets.items():
        first = os.path.join(folder, vols[0])
        if not unrar:
            raise FilingError("unrar isn't installed, so %s can't be unpacked" % vols[0])
        inside = _listing(run, unrar, first)
        if any(_is_comic(n) for n in inside):
            r = _unrar(run, [unrar, "e", "-o-", "-p-", "-inul", first] + ["*" + e for e in COMIC_EXT] + [folder + os.sep])
            if r.returncode != 0:
                raise FilingError("unpacking %s failed (unrar said %d)" % (vols[0], r.returncode))
            for v in vols:
                recycle(os.path.join(folder, v))
        elif any(library.IMAGE.search(n) for n in inside) and len(vols) == 1:
            target = os.path.join(folder, stem + ".cbr")
            if os.path.exists(target):
                raise FilingError("%s and %s.cbr are both in staging" % (vols[0], stem))
            os.rename(first, target)
        else:
            raise FilingError("%s holds no comic" % vols[0])
    return _comics(folder)


def _info(data):
    if not data or len(data) > MAX_INFO:
        return None
    try:
        root = ET.fromstring(data)
    except ET.ParseError:
        return None
    return {k: ((root.findtext(k) or "").strip() or None) for k in ("Series", "Number", "Volume", "Year")}


def check(path: str, measure=library.page_height, unrar=library.UNRAR, run=subprocess.run) -> Checked:
    """The archive must open and hold pages; its page height and ComicInfo.xml are read. Raises FilingError."""
    name = os.path.basename(path)
    try:
        size = os.path.getsize(path)
    except OSError as e:
        raise FilingError("%s can't be read: %s" % (name, e)) from None
    if size == 0:
        raise FilingError("%s is empty" % name)
    ext = os.path.splitext(name)[1].lower()
    info = None
    if ext == ".cbz":
        try:
            with zipfile.ZipFile(path) as z:
                if z.testzip() is not None:
                    raise FilingError("%s is damaged" % name)
                names = z.namelist()
                if not any(library.IMAGE.search(n) for n in names):
                    raise FilingError("%s holds no pages" % name)
                ci = [n for n in names if os.path.basename(n).lower() == "comicinfo.xml"]
                if ci and z.getinfo(ci[0]).file_size <= MAX_INFO:
                    info = _info(z.read(ci[0]))
        except (zipfile.BadZipFile, OSError, RuntimeError, EOFError, ValueError) as e:
            raise FilingError("%s can't be opened: %s" % (name, e)) from None
    elif ext == ".cbr":
        if not unrar:
            raise FilingError("unrar isn't installed, so %s can't be checked" % name)
        r = _unrar(run, [unrar, "t", "-p-", "-inul", path])
        if r.returncode != 0:
            raise FilingError("%s is damaged (unrar's test said %d)" % (name, r.returncode))
        names = _listing(run, unrar, path)
        if not any(library.IMAGE.search(n) for n in names):
            raise FilingError("%s holds no pages" % name)
        ci = [n for n in names if os.path.basename(n.replace("\\", "/")).lower() == "comicinfo.xml"]
        if ci:
            info = _info(library._unrar_whole(path, ci[0]))
    height = measure(path) if ext in (".cbz", ".cbr") else None
    kind = library_index.describe(path, size, height)["kind"]
    return Checked(height, kind, info)


def confirm(name: str, info, issue: dict):
    """None when the file is the issue, else why not. The matcher's hard rules (series, number, year, volume)
    judge the name; ComicInfo.xml, when there is one, must agree on the number and the series."""
    what = "%s #%s" % (issue["series"], issue["number"])
    if matcher.judge(name, issue, 0, 0)[0] is None:
        return "the name doesn't match %s" % what
    # a trade's ComicInfo.xml often names the parent series and the volume number: its name decides
    one_book = (issue.get("format") or "issues") in ("trade", "gn", "hc") and int(issue.get("count") or 2) == 1
    if info and not one_book:  # a numbered trade's Number is its volume: still a useful check
        number = re.sub(r"\(?\s*of\s+\d+\s*\)?\s*$", "", info.get("Number") or "", flags=re.I).strip()  # "01 (of 04)"
        if number and matcher.normalise_issue(number) != matcher.normalise_issue(issue["number"]):
            return "ComicInfo.xml says #%s" % info["Number"]
        if info.get("Series") and matcher.normalise_series(info["Series"]) != matcher.normalise_series(issue["series"]):
            return "ComicInfo.xml says the series is %s, not %s" % (info["Series"], issue["series"])
    return None


def decide(new: Checked, variant: bool, have: list, upgrade_from=None):
    """(action, old path, reason): file a new issue or a variant; upgrade when a digital copy replaces scans; else
    it's not better than what's there. `have` is the issue's non-variant files as {path, kind, height}."""
    if variant:
        return "variant", None, "a variant cover"
    if not have:
        return "file", None, "a new issue"
    if any(h["kind"] == "digital" for h in have):
        return "not better", None, "you already have a digital copy"
    if new.kind == "digital":
        hinted = [h for h in have if upgrade_from and os.path.normcase(h["path"]) == os.path.normcase(upgrade_from)]
        old = hinted[0] if hinted else max(have, key=lambda h: h["height"] or 0)
        return "upgrade", old["path"], "digital replacing a scan"
    return "not better", None, "it isn't digital, and you already have a copy"


@dataclass
class Outcome:
    state: str  # filed | held | binned
    message: str
    paths: list = field(default_factory=list)


class _Held(Exception):
    pass


def _pages(path):
    """A CBZ's entries other than its ComicInfo.xml, as (name, crc, size); None for anything else."""
    try:
        with zipfile.ZipFile(path) as z:
            return sorted((i.filename, i.CRC, i.file_size) for i in z.infolist()
                          if i.filename.lower() != comicinfo.NAME.lower())
    except (zipfile.BadZipFile, OSError):
        return None


def _same(a, b) -> bool:
    """The same comic: byte for byte, or two CBZs with the same pages (a ComicInfo.xml of ours differs)."""
    pa = _pages(a)
    if pa is not None and pa == _pages(b):
        return True
    return filecmp.cmp(a, b, shallow=False)


class Filer:
    """Files finished downloads into the library (switchover positions 2 and 3), and does the other things that
    move library files: the rename tool, keeping one duplicate and moving a variant. One lock serialises them all."""

    def __init__(self, cat, lib, journal, staging: str, template, position, mylar=None, feed=None, recycle=None,
                 measure=library.page_height, convert=lambda: True, tag=lambda: True, tagger=None):
        self.cat, self.lib, self.journal, self.staging = cat, lib, journal, staging
        # at position 3 a CBR is filed as a CBZ and gets a ComicInfo.xml (spec 2a), each switchable in Settings
        self.converting, self.tagging, self.tagger = convert, tag, tagger
        self.template, self.position, self.mylar = template, position, mylar
        self.feed = feed or activity.FEED
        self._recycle, self.measure = recycle, measure
        self.lock = threading.Lock()

    def recycle(self, path):
        if self._recycle is not None:
            return self._recycle(path)
        from downloads import recycle  # late: downloads imports this module
        return recycle(path)

    def _say(self, what, msg, level="info"):
        self.feed.add("download", "%s: %s" % (what, msg), level=level)

    def _where(self, folder):
        for root in self.lib.roots_now():
            try:
                rel = os.path.relpath(folder, root)
            except ValueError:
                continue
            if not rel.startswith(".."):
                return rel
        return folder

    def _recheck(self, comic_id, what):
        if self.position() != 2 or self.mylar is None:
            return
        try:
            self.mylar.recheck_files(comic_id)
        except Exception as e:  # noqa: BLE001 - Mylar being down never undoes what was filed
            self._say(what, "filed, but asking Mylar to recheck the series failed: %s" % e, "error")

    def _series_folder(self, info):
        if info.get("location"):
            return info["location"]
        roots = self.lib.roots_now()
        if not roots:
            raise FilingError("there's no library folder to file a new series into")
        return naming.series_folder(roots[0], info.get("publisher"), info.get("series_name") or info["series"],
                                    info.get("start_year"))

    def file(self, issue_id: str, comic_id: str, annual: bool, upgrade_from=None, source: str = "") -> Outcome:
        """File everything in staging\\<issue_id>. A file that can't be filed is held there with the reason."""
        with self.lock:
            sub = os.path.join(self.staging, issue_id)
            info = self.cat.filing_info(comic_id, issue_id, 1 if annual else 0)
            what = ("%s #%s" % (info["series"], info["number"])) if info else "issue %s" % issue_id
            held, filed, binned, batch = [], [], [], []

            def new_batch():
                if not batch:
                    batch.append(self.journal.batch("file", "Filed %s" % what))
                return batch[0]
            try:
                if info is None:
                    raise FilingError("the issue isn't in the catalogue")
                comics = [convert.fix_extension(p) for p in unpack(sub, recycle=self.recycle)]
                if not comics:
                    raise FilingError("there's no comic file in the staging folder")
            except Exception as e:  # noqa: BLE001 - unrar and the Recycle Bin are subprocesses: hold, never stall
                return self._hold(sub, what, [str(e) or type(e).__name__])
            for path in comics:
                try:
                    state, msg, target = self._one(path, info, comic_id, issue_id, annual, upgrade_from, source,
                                                   new_batch)
                except FilingError as e:
                    held.append(str(e))
                    continue
                (filed if state == "filed" else binned).append((msg, target))
                self._say(what, msg)
            if filed:
                self._recheck(comic_id, what)
            if held:
                out = self._hold(sub, what, held)
                out.paths = [t for _, t in filed]
                return out
            self._tidy(sub)
            if filed:
                return Outcome("filed", "; ".join(m for m, _ in filed + binned), [t for _, t in filed])
            return Outcome("binned", "; ".join(m for m, _ in binned), [])

    def _hold(self, sub, what, reasons):
        why = "; ".join(reasons)
        try:
            os.makedirs(sub, exist_ok=True)
            with open(os.path.join(sub, HOLD_MARK), "w", encoding="utf-8") as f:
                f.write(why)
        except OSError as e:
            log.warning("couldn't write the hold mark in %s: %s", sub, e)
        self._say(what, "held in staging: %s" % why, "error")
        return Outcome("held", why, [])

    def _tidy(self, sub):
        """Leftovers (.nfo, .sfv, the upgrade mark) go to the Recycle Bin, then the empty staging folder goes."""
        try:
            for n in os.listdir(sub):
                self.recycle(os.path.join(sub, n))
            os.rmdir(sub)
        except Exception as e:  # noqa: BLE001 - leftovers in staging never undo a filing
            log.info("staging folder %s left: %s", sub, e)

    def _one(self, path, info, comic_id, issue_id, annual, upgrade_from, source, batch):
        name = os.path.basename(path)
        chk = check(path, measure=self.measure)
        why = confirm(name, chk.info, info)
        if why:
            raise FilingError("%s: %s" % (name, why))
        size = os.path.getsize(path)
        d = library_index.describe(path, size, chk.height)
        # only copies still on disk: the index can lag behind an undo or a file moved by hand
        have = [h for h in self.lib.files_for(comic_id, issue_id, 1 if annual else 0) if os.path.exists(h["path"])]
        action, old, reason = decide(chk, d["variant"] is not None, have, upgrade_from)
        if action == "not better":
            self._bin(batch, path, name)
            return "binned", "not better than what you have (%s); the download is in the Recycle Bin" % reason, None
        tvol = matcher.judge(name, info, 0, 0)[1] if not annual else None  # read from the name as downloaded
        path, notes, untagged = self._convert_and_tag(path, info, comic_id, issue_id, annual)
        size = os.path.getsize(path)  # the name, size and tags below follow the file as it is now (a CBZ, tagged)
        d = library_index.describe(path, size, chk.height)
        series, number = trades.file_series(info, tvol or info.get("trade_volume"))
        values = dict(series=series, number=number, year=info["year"], cover_date=info["cover_date"],
                      tags=d["tags"], group=d["grp"], height=chk.height, source=source, size=size)
        new_name = naming.render(self.template(), values, os.path.splitext(path)[1])
        folder = self._series_folder(info)
        if action == "variant":
            folder = os.path.join(folder, VARIANTS)
        target = os.path.join(folder, new_name)
        if len(target) >= MAX_PATH:
            raise FilingError("%s: path too long (%d characters): %s" % (name, len(target), target))
        if os.path.exists(target):
            if os.path.isfile(target) and _same(path, target):
                self._bin(batch, path, name)
                return "binned", "already filed as %s; the download is in the Recycle Bin" % new_name, None
            raise FilingError("%s: %s is already in %s" % (name, new_name, self._where(folder)))
        # the new copy goes in first; only then does the scan it replaces go to the Recycle Bin, so a failed move
        # never leaves the library without the issue
        extra = ""
        try:
            self.journal.move(batch(), path, target)
        except journal_mod.SourceKept as e:
            extra = "; the staging copy couldn't be removed (%s)" % e.strerror
        except OSError as e:
            raise FilingError("%s: couldn't move it into %s: %s" % (name, self._where(folder), e)) from None
        self.lib.note(issue_id, target, chk.height, comic_id, annual)
        if untagged:
            try:
                self.cat.tag_later_add(comic_id, issue_id, annual, target, time.time())
            except Exception as e:  # noqa: BLE001 - a missing tag never undoes a filing
                log.warning("couldn't note %s for tagging later: %s", target, e)
        extra = "".join("; " + n for n in notes) + extra
        if tvol:
            self.cat.set_trade_volume(comic_id, issue_id, tvol)
        if action == "upgrade" and old and os.path.exists(old):
            h = next((x["height"] for x in have if x["path"] == old), None)
            old_desc = "%s (scan%s)" % (os.path.basename(old), ", %d px" % h if h else "")
            try:
                self.journal.recycle(batch(), old)
            except Exception as e:  # noqa: BLE001 - the Recycle Bin call is a subprocess
                return "filed", "filed %s, but the scan %s couldn't go to the Recycle Bin (%s): it shows under " \
                    "Duplicates%s" % (new_name, old_desc, e, extra), target
            return "filed", "upgraded: replaced %s with %s%s" % (old_desc, new_name, extra), target
        return "filed", "filed as %s in %s%s" % (new_name, self._where(folder), extra), target

    def _convert_and_tag(self, path, info, comic_id, issue_id, annual):
        """(path now, notes for the message, whether its tags still wait for ComicVine). Position 3 only; a failure
        here never holds a file: it is filed as it came."""
        notes, untagged = [], False
        if self.position() < 3:
            return path, notes, untagged
        if path.lower().endswith(".cbr") and self.converting():
            try:
                cbz = convert.to_cbz(path, os.path.dirname(path))
            except convert.ConvertError as e:
                notes.append("kept as CBR: %s" % e)
            else:
                try:
                    self.recycle(path)  # the CBR never reached the library; only the CBZ goes on
                    path = cbz
                except Exception as e:  # noqa: BLE001 - the Recycle Bin call is a subprocess
                    os.remove(cbz)
                    notes.append("kept as CBR: the CBR couldn't be cleared from staging (%s)" % e)
        if path.lower().endswith(".cbz") and self.tagging() and self.tagger is not None:
            try:
                with zipfile.ZipFile(path) as z:
                    pages = sum(1 for n in z.namelist() if library.IMAGE.search(n))
                xml, full = self.tagger.xml(info, comic_id, issue_id, annual, pages, info.get("format") or "issues")
                comicinfo.write(path, xml)
                untagged = not full
            except Exception as e:  # noqa: BLE001 - tagging never stops a filing
                log.info("ComicInfo.xml not written to %s yet: %s", os.path.basename(path), e)
                untagged = True
        return path, notes, untagged

    def _bin(self, batch, path, name):
        try:
            self.journal.recycle(batch(), path)
        except Exception as e:  # noqa: BLE001 - the Recycle Bin call is a subprocess
            raise FilingError("%s: couldn't move it to the Recycle Bin: %s" % (name, e)) from None

    # --- library tools (positions 2 and 3) ----------------------------------
    def _rename_target(self, row):
        """The name the template gives an indexed file, or None when its issue isn't in the catalogue."""
        info = self.cat.filing_info(row["comic_id"], row["issue_id"], row["annual"])
        if info is None:
            return None
        # a trade's volume from its own name when the catalogue has none: renaming never drops "Vol. 05"
        vol = info.get("trade_volume") or (None if row["annual"] else
                                           matcher.judge(os.path.basename(row["path"]), info, 0, 0)[1])
        series, number = trades.file_series(info, vol)
        values = dict(series=series, number=number, year=info["year"], cover_date=info["cover_date"],
                      tags=row.get("tags") or [], group=row.get("grp"), height=row.get("height"), source="",
                      size=row.get("size"))
        return naming.render(self.template(), values, os.path.splitext(row["path"])[1])

    def rename_preview(self, comic_id=None) -> list:
        """Matched files that aren't variants and whose template name differs: {key, path, new_name}. Files stay in
        their folder; a file whose issue is unknown is left out."""
        out = []
        for row in sorted(self.lib.rows_for(comic_id), key=lambda r: r["path"].lower()):
            if not row.get("issue_id") or row.get("variant"):
                continue
            new = self._rename_target(row)
            if new and new != os.path.basename(row["path"]):
                out.append(dict(key=row["key"], path=row["path"], new_name=new))
        return out

    def rename_apply(self, keys: list) -> dict:
        with self.lock:
            batch, problems, renamed, series = None, [], 0, []
            for key in keys:
                row = self.lib.row(key)
                if row is None or not row.get("issue_id") or row.get("variant"):
                    problems.append("%s isn't in the library index" % key if row is None
                                    else "%s can't be renamed" % os.path.basename(row["path"]))
                    continue
                new = self._rename_target(row)
                if not new or new == os.path.basename(row["path"]):
                    continue
                target = os.path.join(os.path.dirname(row["path"]), new)
                if len(target) >= MAX_PATH:
                    problems.append("%s: path too long (%d characters)" % (new, len(target)))
                    continue
                if os.path.exists(target):
                    problems.append("%s is already in %s" % (new, self._where(os.path.dirname(target))))
                    continue
                if batch is None:
                    batch = self.journal.batch("rename", "Renamed files")
                try:
                    self.journal.move(batch, row["path"], target)
                except OSError as e:
                    problems.append("couldn't rename %s: %s" % (os.path.basename(row["path"]), e))
                    continue
                self.lib.note(row["issue_id"], target, row.get("height"), row["comic_id"], row["annual"])
                renamed += 1
                if row["comic_id"] not in series:
                    series.append(row["comic_id"])
            for cid in series:
                self._recheck(cid, "rename")
            if renamed:
                self.feed.add("library", "Renamed %d file%s" % (renamed, "" if renamed == 1 else "s"))
            return dict(renamed=renamed, problems=problems, batch=batch)

    def keep_duplicate(self, key: str) -> dict:
        """Keep one copy of an issue: its other copies (not variants) go to the Recycle Bin."""
        with self.lock:
            row = self.lib.row(key)
            if row is None or not row.get("issue_id"):
                raise ValueError("%s isn't in the library index" % key)
            if not os.path.isfile(row["path"]):
                raise ValueError("%s isn't there any more: the library list is out of date" % os.path.basename(row["path"]))
            others = [h for h in self.lib.files_for(row["comic_id"], row["issue_id"], row["annual"])
                      if os.path.normcase(h["path"]) != os.path.normcase(row["path"])]
            batch, problems, n = None, [], 0
            for h in others:
                if not os.path.exists(h["path"]):
                    continue
                if batch is None:
                    batch = self.journal.batch("duplicate", "Kept %s" % os.path.basename(row["path"]))
                try:
                    self.journal.recycle(batch, h["path"])
                    n += 1
                except Exception as e:  # noqa: BLE001 - the Recycle Bin call is a subprocess
                    problems.append("couldn't move %s to the Recycle Bin: %s" % (os.path.basename(h["path"]), e))
            self.lib.note(row["issue_id"], row["path"], row.get("height"), row["comic_id"], row["annual"])
            if n:
                self._recheck(row["comic_id"], "duplicates")
            return dict(recycled=n, problems=problems, batch=batch)

    def move_variant(self, key: str) -> dict:
        """Move a variant cover into its folder's Variants subfolder."""
        with self.lock:
            row = self.lib.row(key)
            if row is None or not row.get("variant"):
                raise ValueError("%s isn't a variant in the library index" % key)
            folder = os.path.dirname(row["path"])
            if os.path.basename(folder).lower() == VARIANTS.lower():
                raise ValueError("%s is already in a Variants folder" % os.path.basename(row["path"]))
            target = os.path.join(folder, VARIANTS, os.path.basename(row["path"]))
            if os.path.exists(target):
                raise ValueError("%s is already in %s" % (os.path.basename(target), self._where(os.path.dirname(target))))
            batch = self.journal.batch("variant", "Moved %s to Variants" % os.path.basename(row["path"]))
            self.journal.move(batch, row["path"], target)
            if row.get("issue_id"):
                self.lib.note(row["issue_id"], target, row.get("height"), row["comic_id"], row["annual"])
                self._recheck(row["comic_id"], "variants")
            return dict(path=target, batch=batch)

    def undo(self, batch_id: str) -> list:
        """Undo a journal batch. A filing undone puts the download back in staging, held, so it isn't filed again
        by itself."""
        with self.lock:
            kind = self.journal.kind_of(batch_id)
            problems = self.journal.undo(batch_id)
            if kind in ("convert", "tag") and hasattr(self.lib, "wake"):
                self.lib.wake()  # the Convert & tag counts follow the undo without waiting for the next index pass
            if kind == "file":
                for e in self.journal.entries(batch_id):
                    sub = os.path.dirname(e["src"] or "")
                    if e["op"] == "move" and os.path.isfile(e["src"]) and os.path.isdir(sub):
                        with open(os.path.join(sub, HOLD_MARK), "w", encoding="utf-8") as f:
                            f.write("undone")
            return problems
