"""Filing a finished download: unpack it, check it, confirm it's the issue, decide what to do, then name and place
it in the library, with every move journalled so it can be undone.

A download that can't be filed stays in staging\\<IssueID>\\ with a ".held" file saying why; nothing files a held
folder by itself."""
import logging
import os
import re
import subprocess
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass

import library
import library_index
import matcher

log = logging.getLogger(__name__)
HOLD_MARK = ".held"
COMIC_EXT = tuple("." + e for e in matcher.EXTENSIONS)  # .cbr .cbz .cb7 .pdf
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
    if matcher.score(matcher.parse_filename(name), issue["series"], issue["number"], issue.get("year"), 0, 0,
                     issue.get("volume")) is None:
        return "the name doesn't match %s" % what
    if info:
        if info.get("Number") and matcher.normalise_issue(info["Number"]) != matcher.normalise_issue(issue["number"]):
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
