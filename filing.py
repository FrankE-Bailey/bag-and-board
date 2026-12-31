"""Filing a finished download: unpack it, check it, confirm it's the issue, decide what to do, then name and place
it in the library, with every move journalled so it can be undone.

A download that can't be filed stays in staging\\<IssueID>\\ with a ".held" file saying why; nothing files a held
folder by itself."""
import filecmp
import io
import logging
import os
import re
import subprocess
import threading
import uuid
import xml.etree.ElementTree as ET
import zipfile
import zlib
from dataclasses import dataclass, field

import activity
import sniff
import journal as journal_mod
import library
import library_index
import filetypes
import matcher
import naming
import pdf
import trades
import variants

ONLY = "cover only"  # how release groups mark a file that holds a cover and no comic

log = logging.getLogger(__name__)
HOLD_MARK = ".held"
VARIANT_SUB = re.compile(r"\.v[0-9a-f]{8}$")  # staging\\<issue id>.v<8 hex>: a variant cover's own folder
VARIANT_MARK = ".variant"  # in a staging folder: a variant cover from a search, filed into Variants (holds its label)
COMIC_EXT = tuple("." + e for e in matcher.EXTENSIONS)  # .cbr .cbz .cb7 .pdf
VARIANTS = "Variants"  # a series folder's subfolder for variant covers
MAX_PATH = 240  # a target path this long or longer is held: Windows tools choke near 260
MAX_INFO = 1 << 20  # a ComicInfo.xml bigger than this is ignored
UNRAR_TIMEOUT = 600
# a rar set's volumes: x.rar + x.r00, x.r01 ... or x.part1.rar, x.part2.rar ...
_PART = re.compile(r"^(?P<stem>.+)\.part(?P<n>\d+)\.rar$", re.I)
_OLD_STYLE = re.compile(r"^(?P<stem>.+)\.(?:rar|r\d{2,3})$", re.I)


class FilingError(Exception):
    """Why a download can't be filed, said for Frank. kind: "damaged" (the file itself), "duplicate" (you have it),
    "unreadable" (a kind of comic the app can't open, or that is switched off), "mismatch" (its name isn't the issue's) or "problem" (anything
    that may pass)."""
    def __init__(self, msg, kind="problem"):
        super().__init__(msg)
        self.kind = kind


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
    return [n for n in names if (_is_comic(n) or n in vols or n.lower().endswith(".zip"))
            and os.path.isfile(os.path.join(folder, n))]


def _comics(folder):
    return [os.path.join(folder, n) for n in sorted(os.listdir(folder))
            if _is_comic(n) and os.path.isfile(os.path.join(folder, n))]


def _unrar(run, args):
    return run(args, capture_output=True, timeout=UNRAR_TIMEOUT, stdin=subprocess.DEVNULL,
               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def _rar_test(run, unrar, path):
    """unrar's test, page by page: (cut short, the pages it lists, those of them that passed)."""
    text = lambda r: "".join(s.decode("utf-8", "replace") if isinstance(s, bytes) else s or "" for s in (r.stdout, r.stderr))
    said = text(_unrar(run, [unrar, "t", "-p-", path]))
    passed = [re.sub(r"[\s\x08\d%]*OK\s*$", "", line)[len("Testing"):].strip()  # a line without its OK doesn't end in .jpg
              for line in said.splitlines() if line.startswith("Testing ")]
    pages = [n for n in _listing(run, unrar, path, faulty=True) if library.IMAGE.search(n)]
    passed = [n for n in passed if library.IMAGE.search(n)]
    cut = "Unexpected end" in said and not (len(passed) == len(pages) and (
        "service block: recovery record" in said or library.pages_all_there(path)))
    return cut, pages, passed


def _pages_sound(run, unrar, path):
    """After unrar's test gave a checksum error: whether every page passed all the same. Old scans can have a bad extra
    block beside their pages, or only the repair data after them clipped; the comic itself is whole. One cut short
    where another page may have been isn't."""
    cut, pages, passed = _rar_test(run, unrar, path)
    return not cut and bool(pages) and len(passed) == len(pages)


def _listing(run, unrar, path, faulty=False):
    """The names in an archive; `faulty`: one that failed unrar's test still lists them (1 is a warning: it's clipped)."""
    r = _unrar(run, [unrar, "lb", path])
    if r.returncode != 0 and not (faulty and r.returncode in (1, 3)):
        raise FilingError("%s can't be opened (unrar said %d)" % (os.path.basename(path), r.returncode))
    out = r.stdout.decode("utf-8", "replace") if isinstance(r.stdout, bytes) else (r.stdout or "")
    return [line.strip() for line in out.splitlines() if line.strip()]


def _unzip(folder, name, recycle):
    """A .zip in staging: one holding comics (a pack) has them copied out byte for byte and is recycled; one
    holding only pages is a comic, renamed .cbz."""
    from easynews import safe_name  # late: a small helper, not a dependency on the source
    path = os.path.join(folder, name)
    try:
        with zipfile.ZipFile(path) as z:
            infos = [i for i in z.infolist() if not i.is_dir()]
            comics = [i for i in infos if _is_comic(i.filename)]
            if comics:
                if any(i.flag_bits & 1 for i in comics):
                    raise FilingError("%s is password-protected" % name)
                outs = [os.path.join(folder, safe_name(i.filename.replace("\\", "/").rsplit("/", 1)[-1])) for i in comics]
                clash = next((o for o in outs if os.path.exists(o)), None) or \
                    next((o for n, o in enumerate(outs) if o in outs[:n]), None)
                if clash:
                    raise FilingError("%s holds %s, which is already in staging" % (name, os.path.basename(clash)))
                for i, out in zip(comics, outs):
                    with z.open(i) as src, open(out + ".part", "wb") as dst:
                        while True:
                            chunk = src.read(1 << 20)
                            if not chunk:
                                break
                            dst.write(chunk)
                    os.replace(out + ".part", out)
                pages = False
            else:
                pages = any(library.IMAGE.search(i.filename) for i in infos)
    except (zipfile.BadZipFile, zipfile.LargeZipFile, RuntimeError, NotImplementedError) as e:
        raise FilingError("%s can't be opened (%s)" % (name, type(e).__name__)) from None
    if comics:
        recycle(path)
    elif pages:
        target = os.path.join(folder, name[:-4] + ".cbz")
        if os.path.exists(target):
            raise FilingError("%s and %s.cbz are both in staging" % (name, name[:-4]))
        os.rename(path, target)
    else:
        raise FilingError("%s holds no comic" % name)


def unpack(folder: str, unrar=library.UNRAR, run=subprocess.run, recycle=None) -> list:
    """Unpack any rar sets and zips in a staging folder; returns the comic files now in it. A set or zip holding
    comics has them extracted and is recycled; a single .rar or .zip holding only pages is a comic, renamed .cbr
    or .cbz. A comic's own bytes are never changed."""
    names = sorted(os.listdir(folder))
    sets = _rar_sets(names)
    zips = [n for n in names if n.lower().endswith(".zip") and os.path.isfile(os.path.join(folder, n))]
    if (sets or zips) and recycle is None:
        from downloads import recycle  # late: downloads imports this module
    for name in zips:
        _unzip(folder, name, recycle)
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
    no = filetypes.cant_open(name)
    if no:
        raise FilingError("%s is %s" % (name, no), "unreadable")
    try:
        size = os.path.getsize(path)
    except OSError as e:
        raise FilingError("%s can't be read: %s" % (name, e)) from None
    if size == 0:
        raise FilingError("%s is empty" % name, "damaged")
    ext = os.path.splitext(name)[1].lower()
    if ext in (".cbz", ".cbr"):
        ext = sniff.EXT.get(sniff.sniff(path), ext)  # a ZIP named .cbr is checked as a ZIP
    info = None
    if ext == ".cbz":
        try:
            with zipfile.ZipFile(path) as z:
                if any(i.header_offset < 0 for i in z.infolist()):  # its beginning is gone
                    raise FilingError("%s is damaged" % name, "damaged")
                if z.testzip() is not None:
                    raise FilingError("%s is damaged" % name, "damaged")
                names = z.namelist()
                if not any(library.IMAGE.search(n) for n in names):
                    raise FilingError("%s holds no pages" % name)
                ci = [n for n in names if os.path.basename(n).lower() == "comicinfo.xml"]
                if ci and z.getinfo(ci[0]).file_size <= MAX_INFO:
                    info = _info(z.read(ci[0]))
        except OSError as e:
            raise FilingError("%s can't be opened: %s" % (name, e)) from None
        except (zipfile.BadZipFile, zlib.error, RuntimeError, EOFError, ValueError) as e:
            raise FilingError("%s can't be opened: %s" % (name, e), "damaged") from None
    elif ext == ".cbr":
        if not unrar:
            raise FilingError("unrar isn't installed, so %s can't be checked" % name)
        r = _unrar(run, [unrar, "t", "-p-", "-inul", path])
        faulty = r.returncode == 3 and _pages_sound(run, unrar, path)
        if r.returncode != 0 and not faulty:
            # 6 can't open, 7 bad command, 8 no memory, 255 stopped: unrar's trouble, not the file's
            raise FilingError("%s is damaged (unrar's test said %d)" % (name, r.returncode),
                              "problem" if r.returncode in (6, 7, 8, 255) else "damaged")
        names = _listing(run, unrar, path, faulty)
        if not any(library.IMAGE.search(n) for n in names):
            raise FilingError("%s holds no pages" % name)
        ci = [n for n in names if os.path.basename(n.replace("\\", "/")).lower() == "comicinfo.xml"]
        if ci:
            info = _info(library._unrar_whole(path, ci[0]))
    elif ext == ".pdf":
        try:
            wrong = pdf.wrong_with(path)
        except (OSError, pdf.PdfError) as e:
            raise FilingError("%s can't be opened: %s" % (name, e)) from None
        if wrong:
            raise FilingError("%s is damaged: %s" % (name, wrong), "damaged")
    height = measure(path)
    kind = library_index.describe(path, size, height)["kind"]
    return Checked(height, kind, info)


def _bad_pages(pages, good):
    """ "page 2 of 4 is bad", given the archive's page names and those that passed; None when every page did."""
    from reader import page_names  # late: only for the words
    order = page_names([p.replace("\\", "/") for p in pages])
    good = {g.replace("\\", "/") for g in good}
    bad = [str(n) for n, p in enumerate(order, 1) if p not in good]
    if not order:
        return "there are no pages in it"
    if not bad:
        return None
    if len(bad) == 1:
        return "page %s of %d is bad" % (bad[0], len(order))
    if len(bad) > 4:
        return "%d of %d pages are bad" % (len(bad), len(order))
    return "pages %s and %s of %d are bad" % (", ".join(bad[:-1]), bad[-1], len(order))


def wrong_with(path: str, unrar=library.UNRAR, run=subprocess.run):
    """What's wrong with a comic, in words, or None when it's whole. A damaged one is read twice: once to know, once to
    say how. Raises FilingError when it can't be told (the drive, unrar), which isn't the file's fault."""
    try:
        check(path, measure=lambda p: None, unrar=unrar, run=run)
        return None
    except FilingError as e:
        if e.kind != "damaged":
            raise
    if os.path.getsize(path) == 0:
        return "it's empty"
    if pdf.is_pdf(path):
        return pdf.wrong_with(path)
    if sniff.EXT.get(sniff.sniff(path), os.path.splitext(path)[1].lower()) == ".cbz":
        try:
            with zipfile.ZipFile(path) as z:
                infos = [i for i in z.infolist() if library.IMAGE.search(i.filename)]
                if any(i.flag_bits & 1 for i in infos):
                    return "it's password-protected"
                good = []
                for i in infos:
                    try:
                        with z.open(i) as f:
                            while f.read(1 << 20):
                                pass
                        good.append(i.filename)
                    except (zipfile.BadZipFile, zlib.error, RuntimeError, EOFError, ValueError, OSError, NotImplementedError):
                        pass
            return _bad_pages([i.filename for i in infos], good)
        except (zipfile.BadZipFile, RuntimeError, EOFError, ValueError):
            return "it's cut short, or not a whole archive"
    code = _unrar(run, [unrar, "t", "-p-", "-inul", path]).returncode
    if code == 11:
        return "it's password-protected"
    cut, pages, passed = _rar_test(run, unrar, path)
    if cut:
        return "it's cut short: %d page%s can still be read" % (len(passed), "" if len(passed) == 1 else "s")
    return _bad_pages(pages, passed) if pages else "it can't be opened"


_SERIES_YEARS = re.compile(r"\s*\(\s*\d{4}\s*(?:-\s*(?:\d{4})?\s*)?\)\s*$")


def _parent_named(name, series, issue) -> bool:
    """True when `series` is the start of the issue's own series name, up to a colon ("Young Hellboy" for "Young
    Hellboy: The Hidden Land"), and the file's name has that whole name: mini-series are often tagged that way."""
    whole = issue["series"]
    starts = {matcher.normalise_series(whole[:m.start()]) for m in re.finditer(":", whole)}
    return matcher.normalise_series(series) in starts and matcher.judge(name, dict(issue, aliases=None), 0, 0)[0] is not None


def confirm(name: str, info, issue: dict):
    """None when the file is the issue, else why not. The matcher's hard rules (series, number, year, volume)
    judge the name; ComicInfo.xml, when there is one, must agree on the number and the series."""
    what = "%s #%s" % (issue["series"], issue["number"])
    bundle = None
    story = matcher.one_story(name) or matcher.one_story((info or {}).get("Number"))
    if story:
        return "it's only one story from the issue (%s), not the whole comic" % story
    if matcher.judge(name, issue, 0, 0)[0] is None:
        bundle = matcher.bundle_covers(name, issue)[1]  # one book of several issues, this one among them
        if bundle is None and matcher.rival(name, issue):
            return "going by its year, it's from another series called %s" % issue["series"]
        if bundle is None:
            return "the name doesn't match %s" % what
    # a trade's ComicInfo.xml often names the parent series and the volume number: its name decides
    one_book = (issue.get("format") or "issues") in ("trade", "gn", "hc") and int(issue.get("count") or 2) == 1
    if info and not one_book:  # a numbered trade's Number is its volume: still a useful check
        number = re.sub(r"\(?\s*of\s+\d+\s*\)?\s*$", "", info.get("Number") or "", flags=re.I).strip()  # "01 (of 04)"
        if number and not bundle and matcher.normalise_issue(number) != matcher.normalise_issue(issue["number"]):
            return "ComicInfo.xml says #%s" % info["Number"]
        series = _SERIES_YEARS.sub("", info.get("Series") or "")  # "Batman (1986-)": the series' years, not its name
        if series and matcher.normalise_series(series) not in {matcher.normalise_series(n) for n in matcher.series_names(issue)}:
            if not (number and not bundle and _parent_named(name, series, issue)):  # its number agrees, checked above
                return "ComicInfo.xml says the series is %s, not %s" % (info["Series"], issue["series"])
    return None


def decide(new: Checked, variant: bool, have: list, upgrade_from=None):
    """(action, old path, reason): file a new issue or a variant; repair when every copy there is damaged (any sound one
    is better); upgrade when a digital copy replaces scans; else
    it's not better than what's there. `have` is the issue's non-variant files as {path, kind, height}."""
    if variant:
        return "variant", None, "a variant cover"
    if not have:
        return "file", None, "a new issue"
    damaged = [h for h in have if h.get("damaged")]
    if len(damaged) == len(have):
        return "repair", max(damaged, key=lambda h: h["height"] or 0)["path"], "a sound copy replacing a damaged one"
    have = [h for h in have if not h.get("damaged")]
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
    kind: str = "problem"  # a held file's FilingError.kind


class _Held(Exception):
    pass


class IdenticalSweep:
    """After each library pass (when Settings allow it): identical copies go to the Recycle Bin, said in Activity.
    One sweep at a time, off the index's thread: it reads whole files."""

    def __init__(self, filer, enabled_fn, feed=None, threaded=True):
        self.filer, self.enabled_fn, self.feed, self.threaded = filer, enabled_fn, feed or activity.FEED, threaded
        self._busy = threading.Lock()

    def after_pass(self):
        try:
            if not self.enabled_fn():
                return
        except Exception:  # noqa: BLE001 - an unreadable setting means off
            return
        if not self._busy.acquire(blocking=False):
            return
        if self.threaded:
            threading.Thread(target=self._run, name="identical-copies", daemon=True).start()
        else:
            self._run()

    def _run(self):
        try:
            r = self.filer.resolve_identical()
            if r["recycled"]:
                self.feed.add("library", "Removed %d identical cop%s of %d issue%s or cover%s to the Recycle Bin "
                              "(undo it in Filing history)" % (r["recycled"], "y" if r["recycled"] == 1 else "ies",
                                                               r["groups"], "" if r["groups"] == 1 else "s",
                                                               "" if r["groups"] == 1 else "s"))
            for p in r["problems"]:
                self.feed.add("library", p, level="warn")
        except Exception:  # noqa: BLE001 - a failed sweep waits for the next pass
            log.exception("identical copies: the sweep failed")
        finally:
            self._busy.release()


def _single_pages(folder: str) -> dict:
    """(size, checksum) of the page of each one-page .cbz in folder -> its file name."""
    out = {}
    try:
        names = os.listdir(folder)
    except OSError:
        return out
    for n in names:
        if n.lower().endswith(".cbz"):
            try:
                with zipfile.ZipFile(os.path.join(folder, n)) as z:
                    pages = [i for i in z.infolist() if library.IMAGE.search(i.filename)]
            except (OSError, zipfile.BadZipFile):
                continue
            if len(pages) == 1:
                out[(pages[0].file_size, pages[0].CRC)] = n
    return out


class Filer:
    """Files finished downloads into the library, and does the other things that
    move library files: the rename tool, keeping one duplicate and moving a variant. One lock serialises them all."""

    def __init__(self, cat, lib, journal, staging: str, template, feed=None, recycle=None,
                 measure=library.page_height):
        self.cat, self.lib, self.journal, self.staging = cat, lib, journal, staging
        self.template = template
        self.feed = feed or activity.FEED
        self._recycle, self.measure = recycle, measure
        self.damaged = None  # set by the server: whether a library file is damaged (damage.LibraryCheck.is_damaged)
        self.lock = threading.Lock()

    def recycle(self, path):
        if self._recycle is not None:
            return self._recycle(path)
        from downloads import recycle  # late: downloads imports this module
        return recycle(path)

    def _say(self, what, msg, level="info", event=None):
        self.feed.add("download", "%s: %s" % (what, msg), level=level, event=event)

    def _where(self, folder):
        for root in self.lib.roots_now():
            try:
                rel = os.path.relpath(folder, root)
            except ValueError:
                continue
            if not rel.startswith(".."):
                return rel
        return folder

    def _series_folder(self, info):
        if info.get("location"):
            return info["location"]
        roots = self.lib.roots_now()
        if not roots:
            raise FilingError("there's no library folder to file a new series into")
        return naming.series_folder(roots[0], info.get("publisher"), info.get("series_name") or info["series"],
                                    info.get("start_year"))

    def file(self, issue_id: str, comic_id: str, annual: bool, upgrade_from=None, source: str = "",
             sub: str = None) -> Outcome:
        """File everything in staging\\<issue_id> (or staging\\<sub>, a variant's own folder). A file that can't be
        filed is held there with the reason. A folder holding the variant mark is filed into Variants."""
        with self.lock:
            sub = os.path.join(self.staging, sub or issue_id)
            forced = os.path.exists(os.path.join(sub, VARIANT_MARK))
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
                comics = [sniff.fix_extension(p) for p in unpack(sub, recycle=self.recycle)]
                if not comics:
                    raise FilingError("there's no comic file in the staging folder")
            except Exception as e:  # noqa: BLE001 - unrar and the Recycle Bin are subprocesses: hold, never stall
                return self._hold(sub, what, [str(e) or type(e).__name__])
            for path in comics:
                try:
                    state, msg, target = self._one(path, info, comic_id, issue_id, annual, upgrade_from, source,
                                                   new_batch, forced)
                except FilingError as e:
                    held.append(str(e))
                    continue
                (filed if state == "filed" else binned).append((msg, target))
                self._say(what, msg, event="filed" if state == "filed" else None)
            if held:
                out = self._hold(sub, what, held)
                out.paths = [t for _, t in filed]
                return out
            self._tidy(sub)
            if filed:
                return Outcome("filed", "; ".join(m for m, _ in filed + binned), [t for _, t in filed])
            return Outcome("binned", "; ".join(m for m, _ in binned), [])

    def file_loose(self, path: str, comic_id: str, issue_id: str, annual: bool, source: str = "drop folder",
                   trust: bool = False) -> Outcome:
        """File one comic from outside staging (the drop folder) as this issue: moved and renamed like a download,
        undoable from Filing history. A file that isn't better than the copy you have, or is the same file, stays
        where it is ("held", with the reason): it is yours, so nothing here sends it to the Recycle Bin. trust: you
        matched it by hand, so its name and ComicInfo.xml aren't checked against the issue."""
        with self.lock:
            info = self.cat.filing_info(comic_id, issue_id, 1 if annual else 0)
            if info is None:
                return Outcome("held", "the issue isn't in the catalogue", [])
            what = "%s #%s" % (info["series"], info["number"])
            batch = []

            def new_batch():
                if not batch:
                    batch.append(self.journal.batch("file", "Filed %s from the drop folder" % what))
                return batch[0]
            try:
                _state, msg, target = self._one(path, info, comic_id, issue_id, annual, None, source, new_batch,
                                                keep=True, trust=trust)
            except FilingError as e:
                return Outcome("held", str(e), [], e.kind)
            self._say(what, msg, event="filed")
            return Outcome("filed", msg, [target])

    def copies(self, comic_id: str, issue_id: str, annual: bool) -> str:
        """The copies of an issue on disk, as text that changes when one comes, goes or is replaced."""
        paths = {h["path"] for h in self.lib.files_for(comic_id, issue_id, 1 if annual else 0)}
        paths |= {r["path"] for r in self.lib.rows_for(comic_id)
                  if r["issue_id"] == issue_id and bool(r["annual"]) == bool(annual)}
        out = []
        for p in sorted(paths):
            try:
                st = os.stat(p)
                out.append("%s|%d|%d" % (p, st.st_size, int(st.st_mtime)))
            except OSError:
                pass
        return "\n".join(out)

    def set_aside(self, paths: list, folder: str) -> tuple:
        """Move files into folder, under their own names, as one undoable batch: ([paths moved], [problems])."""
        moved, problems, batch = [], [], None
        with self.lock:
            for path in paths:
                stem, ext = os.path.splitext(os.path.basename(path))
                target, n = os.path.join(folder, stem + ext), 2
                while os.path.exists(target):
                    target, n = os.path.join(folder, "%s (%d)%s" % (stem, n, ext)), n + 1
                if batch is None:
                    batch = self.journal.batch("aside", "Set %s aside from the drop folder" % (
                        os.path.basename(path) if len(paths) == 1 else "%d files" % len(paths)))
                try:
                    self.journal.move(batch, path, target)
                    moved.append(path)
                except OSError as e:
                    problems.append("%s: %s" % (os.path.basename(path), e.strerror or e))
        return moved, problems

    def _hold(self, sub, what, reasons):
        why = "; ".join(reasons)
        try:
            os.makedirs(sub, exist_ok=True)
            with open(os.path.join(sub, HOLD_MARK), "w", encoding="utf-8") as f:
                f.write(why)
        except OSError as e:
            log.warning("couldn't write the hold mark in %s: %s", sub, e)
        self._say(what, "held in staging: %s" % why, "error", event="failed")
        return Outcome("held", why, [])

    def _tidy(self, sub):
        """Leftovers (.nfo, .sfv, the upgrade mark) go to the Recycle Bin, then the empty staging folder goes."""
        try:
            for n in os.listdir(sub):
                self.recycle(os.path.join(sub, n))
            os.rmdir(sub)
        except Exception as e:  # noqa: BLE001 - leftovers in staging never undo a filing
            log.info("staging folder %s left: %s", sub, e)

    def _one(self, path, info, comic_id, issue_id, annual, upgrade_from, source, batch, forced=False, keep=False,
             trust=False):
        """keep: a file that isn't wanted (not better, or already filed) is left where it is, not binned.
        trust: matched by hand, so the name isn't checked against the issue."""
        name = os.path.basename(path)
        no = None if keep or trust else filetypes.refused(name)  # switched off: only what a search brought
        if no:
            raise FilingError("%s is %s" % (name, no), "unreadable")
        chk = check(path, measure=self.measure)
        why = None if trust else confirm(name, chk.info, info)
        if why:
            raise FilingError("%s: %s" % (name, why), "mismatch")
        size = os.path.getsize(path)
        d = library_index.describe(path, size, chk.height)
        # only copies still on disk: the index can lag behind an undo or a file moved by hand
        have = [h for h in self.lib.files_for(comic_id, issue_id, 1 if annual else 0) if os.path.exists(h["path"])]
        a_variant = forced or d["variant"] is not None
        if self.damaged is not None and not a_variant:
            have = [dict(h, damaged=self.damaged(h["path"])) for h in have]
        action, old, reason = decide(chk, a_variant, have, upgrade_from)
        if action == "not better":
            if keep:
                raise FilingError("%s: not better than what you have (%s)" % (name, reason), "duplicate")
            self._bin(batch, path, name)
            return "binned", "not better than what you have (%s); the download is in the Recycle Bin" % reason, None
        if action == "variant":
            twin = self._same_cover(path, comic_id, issue_id, annual, size)
            if twin:
                if keep:
                    raise FilingError("%s: you already have this cover as %s" % (name, os.path.basename(twin)),
                                      "duplicate")
                self._bin(batch, path, name)
                return "binned", "you already have this cover (%s); the download is in the Recycle Bin" \
                    % os.path.basename(twin), None
        tvol = matcher.judge(name, info, 0, 0)[1] if not annual else None  # read from the name as downloaded
        series, number = trades.file_series(info, tvol or info.get("trade_volume"))
        bundle = None
        if action != "variant" and not annual and matcher.judge(name, info, 0, 0)[0] is None:
            bundle = matcher.bundle_covers(name, info)[1]
        if bundle:
            number = "%03d-%03d" % bundle
        values = dict(series=series, number=number, year=info["year"], cover_date=info["cover_date"],
                      tags=d["tags"], group=d["grp"], height=chk.height, source=source, size=size)
        ext = os.path.splitext(path)[1]
        if ext.lower() in (".cbz", ".cbr"):
            ext = sniff.EXT.get(sniff.sniff(path), ext)  # named for what it is; its contents never change
        folder = self._series_folder(info)
        if action == "variant":
            folder = os.path.join(folder, VARIANTS)
        # too long a path drops the release tags (a variant keeps its label), then shortens the series
        labels = [d["variant"]] if d["variant"] else []
        new_name = naming.fit(self.template(), values, ext, folder, MAX_PATH, labels)
        target = os.path.join(folder, new_name)
        if len(target) >= MAX_PATH:
            raise FilingError("%s: path too long (%d characters): %s" % (name, len(target), target))
        if action == "variant" and new_name != naming.render(self.template(), values, ext):
            # a shortened name can meet another variant that lost different tags: number it, never overwrite
            n = 2
            while os.path.isfile(target) and not filecmp.cmp(path, target, shallow=False):
                new_name = naming.fit(self.template(), values, ext, folder, MAX_PATH, labels, suffix=" (%d)" % n)
                target = os.path.join(folder, new_name)
                if len(target) >= MAX_PATH:
                    raise FilingError("%s: path too long (%d characters): %s" % (name, len(target), target))
                n += 1
        if os.path.exists(target):
            if os.path.isfile(target) and filecmp.cmp(path, target, shallow=False):
                if keep:
                    raise FilingError("%s: already filed as %s" % (name, new_name), "duplicate")
                self._bin(batch, path, name)
                return "binned", "already filed as %s; the download is in the Recycle Bin" % new_name, None
            if not (action == "repair" and os.path.normcase(target) == os.path.normcase(old)
                    and not self.cat.bundle_of(library_index._key(old))):
                raise FilingError("%s: %s is already in %s" % (name, new_name, self._where(folder)))
            return self._repair_in_place(path, old, target, chk, batch, comic_id, issue_id, annual, tvol)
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
        if tvol:
            self.cat.set_trade_volume(comic_id, issue_id, tvol)
        if bundle:
            try:  # the other issues it holds are had too
                got = self.cat.set_bundle(library_index._key(target), "%d-%d" % bundle)["covers"]
                extra = " (a bundle: #%s)" % ", #".join(got) + extra
            except Exception as e:  # noqa: BLE001 - the file is filed: the range can be given by hand
                log.exception("bundle range of %s not recorded", target)
                extra = "; which issues it holds couldn't be recorded (%s)" % e + extra
        old_is = "damaged" if action == "repair" else "scan"
        if action in ("upgrade", "repair") and old and self.cat.bundle_of(library_index._key(old)):
            return "filed", "filed as %s; the %s %s stays, as it holds other issues too%s" % (
                new_name, old_is, os.path.basename(old), extra), target
        if action == "repair" and os.path.exists(old):
            try:
                self.journal.recycle(batch(), old)
            except Exception as e:  # noqa: BLE001 - the Recycle Bin call is a subprocess
                return "filed", "filed %s, but the damaged %s couldn't go to the Recycle Bin (%s): it shows under " \
                    "Duplicates%s" % (new_name, os.path.basename(old), e, extra), target
            self.lib.forget([library_index._key(old)])
            return "filed", "replaced the damaged %s with %s%s" % (os.path.basename(old), new_name, extra), target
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

    def _repair_in_place(self, path, old, target, chk, batch, comic_id, issue_id, annual, tvol):
        """A sound copy whose name is the damaged one's: it goes in beside it under a name of its own, then the damaged one
        to the Recycle Bin, then it takes the name. So the library is never without either, and Windows can put the old
        one back where it was."""
        name = os.path.basename(path)
        beside = os.path.join(os.path.dirname(target), "new-%s%s" % (uuid.uuid4().hex[:8], os.path.splitext(target)[1]))
        extra = ""
        try:
            self.journal.move(batch(), path, beside)
        except journal_mod.SourceKept as e:
            extra = "; the staging copy couldn't be removed (%s)" % e.strerror
        except OSError as e:
            raise FilingError("%s: couldn't move it into %s: %s" % (name, self._where(os.path.dirname(target)), e)) from None
        try:
            self.journal.recycle(batch(), old)
        except Exception as e:  # noqa: BLE001 - the Recycle Bin call is a subprocess
            if os.path.exists(path):  # the staging copy that couldn't be removed is still there: this one is spare
                os.remove(beside)
            else:
                self.journal.move(batch(), beside, path)
            raise FilingError("%s: the damaged copy couldn't go to the Recycle Bin (%s), so nothing was replaced"
                              % (name, e)) from None
        try:
            self.journal.move(batch(), beside, target)
        except OSError as e:
            extra += "; it's named %s, as it couldn't be renamed (%s)" % (os.path.basename(beside), e)
            target = beside
        self.lib.note(issue_id, target, chk.height, comic_id, annual)
        if tvol:
            self.cat.set_trade_volume(comic_id, issue_id, tvol)
        return "filed", "replaced the damaged %s with a sound copy%s" % (os.path.basename(old), extra), target

    def _same_cover(self, path, comic_id, issue_id, annual, size):
        """A variant cover of this issue already in the library with the same bytes (its name may differ), or None."""
        for r in self.lib.rows_for(comic_id):
            if (r.get("variant") and r["issue_id"] == issue_id and bool(r["annual"]) == bool(annual)
                    and r.get("size") == size and os.path.isfile(r["path"])):
                try:
                    if filecmp.cmp(path, r["path"], shallow=False):
                        return r["path"]
                except OSError:
                    continue
        return None

    def _bin(self, batch, path, name):
        try:
            self.journal.recycle(batch(), path)
        except Exception as e:  # noqa: BLE001 - the Recycle Bin call is a subprocess
            raise FilingError("%s: couldn't move it to the Recycle Bin: %s" % (name, e)) from None

    # --- library tools ----------------------------------------------------
    def _rename_target(self, row):
        """The name the template gives an indexed file, or None when its issue isn't in the catalogue."""
        info = self.cat.filing_info(row["comic_id"], row["issue_id"], row["annual"])
        if info is None:
            return None
        # a trade's volume from its own name when the catalogue has none: renaming never drops "Vol. 05"
        vol = info.get("trade_volume") or (None if row["annual"] else
                                           matcher.judge(os.path.basename(row["path"]), info, 0, 0)[1])
        series, number = trades.file_series(info, vol)
        pack = matcher.parse_pack(os.path.basename(row["path"]))
        if pack and self.cat.bundle_of(row["key"]) == "%d-%d" % (pack.first, pack.last):
            number = "%03d-%03d" % (pack.first, pack.last)  # a bundle named for its range keeps it
        values = dict(series=series, number=number, year=info["year"], cover_date=info["cover_date"],
                      tags=row.get("tags") or [], group=row.get("grp"), height=row.get("height"), source="",
                      size=row.get("size"))
        # fitted to its folder as filing fits it, so a name shortened at filing isn't offered back at full length
        return naming.fit(self.template(), values, os.path.splitext(row["path"])[1], os.path.dirname(row["path"]),
                          MAX_PATH)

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
            batch, problems, renamed = None, [], 0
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
            if renamed:
                self.feed.add("library", "Renamed %d file%s" % (renamed, "" if renamed == 1 else "s"))
            return dict(renamed=renamed, problems=problems, batch=batch)

    def keep_duplicate(self, key: str) -> dict:
        """Keep one copy of an issue: its other copies (not variants) go to the Recycle Bin. For a variant cover held
        twice, only the other copies of that same cover go."""
        with self.lock:
            row = self.lib.row(key)
            if row is None or not row.get("issue_id"):
                raise ValueError("%s isn't in the library index" % key)
            if not os.path.isfile(row["path"]):
                raise ValueError("%s isn't there any more: the library list is out of date" % os.path.basename(row["path"]))
            others = [h for h in self.lib.copies_of(key)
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
            if not row.get("variant"):  # a variant stays where the index has it
                self.lib.note(row["issue_id"], row["path"], row.get("height"), row["comic_id"], row["annual"])
            else:
                self.lib.forget([h["key"] for h in others if h.get("key") and not os.path.exists(h["path"])])
            return dict(recycled=n, problems=problems, batch=batch)

    def resolve_identical(self) -> dict:
        """Copies of one issue, or of one variant cover, that are byte for byte the same: the best-named stays and
        the rest go to the Recycle Bin, in one undoable batch. Copies an undone duplicate batch brought back are
        left alone. Compared outside the lock (it reads whole files); each file is checked again before it goes."""
        spared = self._spared()
        groups = {}
        for r in self.lib.rows_for():
            if r.get("issue_id") and r.get("size"):
                k = library_index._twin_key(r) if r.get("variant") else \
                    (r["comic_id"], r["issue_id"], r["annual"], None, r["size"])
                groups.setdefault(k, []).append(r)
        plans = []
        for rows in groups.values():
            rows = [r for r in rows if os.path.isfile(r["path"])]
            if len(rows) < 2 or any(os.path.normcase(r["path"]) in spared for r in rows):
                continue
            rows.sort(key=self._keep_first)
            keep, same = rows[0], []
            for r in rows[1:]:
                try:
                    if filecmp.cmp(keep["path"], r["path"], shallow=False):
                        same.append(r)
                except OSError:
                    continue
            if same:
                plans.append((keep, same))
        batch, problems, n, gone = None, [], 0, []
        with self.lock:
            for keep, same in plans:
                for r in same:
                    if not (os.path.isfile(keep["path"]) and os.path.isfile(r["path"])):
                        continue
                    if batch is None:
                        batch = self.journal.batch("duplicate", "Removed identical copies")
                    try:
                        self.journal.recycle(batch, r["path"])
                        n += 1
                        gone.append(r["key"])
                    except Exception as e:  # noqa: BLE001 - the Recycle Bin call is a subprocess
                        problems.append("couldn't move %s to the Recycle Bin: %s" % (os.path.basename(r["path"]), e))
            self.lib.forget(gone)
        return dict(groups=len(plans) if n else 0, recycled=n, problems=problems, batch=batch)

    def _keep_first(self, r):
        """Which of identical copies stays: the best score, then the one already named by the template, then the
        fuller name ("40,000 -" over "40000", "Erik M." over "Erik M")."""
        name = os.path.basename(r["path"])
        try:
            templated = not r.get("variant") and self._rename_target(r) == name
        except Exception:  # noqa: BLE001 - a name the template can't make is simply not templated
            templated = False
        return (-library_index._score(r), not templated, -len(name), name.lower())

    def _spared(self) -> set:
        """Files an undone duplicate batch sent to the Recycle Bin: Frank wanted them, so they stay."""
        return {os.path.normcase(e["src"]) for b in self.journal.batches(limit=1000)
                if b["kind"] == "duplicate" and b["undone_at"] for e in b["entries"] if e["op"] == "recycle"}

    def move_variant(self, key: str) -> dict:
        """Move a variant cover into its folder's Variants subfolder."""
        with self.lock:
            row = self.lib.row(key)
            if row is None or not row.get("variant"):
                raise ValueError("%s isn't a variant in the library index" % key)
            folder = os.path.dirname(row["path"])
            if variants.is_variant_folder(os.path.basename(folder)):
                raise ValueError("%s is already in a Variants folder" % os.path.basename(row["path"]))
            target = os.path.join(folder, VARIANTS, os.path.basename(row["path"]))
            if os.path.exists(target):
                raise ValueError("%s is already in %s" % (os.path.basename(target), self._where(os.path.dirname(target))))
            batch = self.journal.batch("variant", "Moved %s to Variants" % os.path.basename(row["path"]))
            self.journal.move(batch, row["path"], target)
            if row.get("issue_id"):
                self.lib.note(row["issue_id"], target, row.get("height"), row["comic_id"], row["annual"])
            return dict(path=target, batch=batch)

    def save_covers(self, row: dict, items: list, room=None) -> dict:
        """Write covers taken from a comic (row: its index row) into its series' Variants folder, each a one-page .cbz,
        as one undoable batch. items: {data, ext, label, height}. A cover already there is skipped.
        {saved, skipped: [why], failed: how many couldn't be written, batch, name: the last one's file}. row's path is None
        for a picture a person added. room: whether a folder's drive has space for them."""
        with self.lock:
            info = self.cat.filing_info(row["comic_id"], row["issue_id"], row["annual"])
            if info is None:
                raise ValueError("The issue isn't in the catalogue")
            what = "%s #%s" % (info["series"], info["number"])
            series, number = trades.file_series(info, info.get("trade_volume"))
            folder = os.path.join(self._series_folder(info), VARIANTS)
            if room is not None and not room(folder):
                raise ValueError("There isn't enough free space on the library's drive")
            held, named = _single_pages(folder), None
            tags = [ONLY] + (["digital"] if row.get("kind") == "digital" else [])
            saved, failed, skipped, batch = 0, 0, [], None
            for it in items:
                mark = (len(it["data"]), zlib.crc32(it["data"]))
                if mark in held:
                    skipped.append("%s is already there as %s" % (it["label"], held[mark]))
                    continue
                values = dict(series=series, number=number, year=info["year"], cover_date=info["cover_date"],
                              tags=[it["label"]] + tags, group=None, height=it["height"], source="", size=len(it["data"]))
                n, name = 1, naming.fit(self.template(), values, ".cbz", folder, MAX_PATH, [it["label"], ONLY])
                while os.path.exists(os.path.join(folder, name)):
                    n += 1
                    name = naming.fit(self.template(), values, ".cbz", folder, MAX_PATH, [it["label"], ONLY], suffix=" (%d)" % n)
                target = os.path.join(folder, name)
                buf = io.BytesIO()
                with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as z:
                    z.writestr("0001" + it["ext"], it["data"])
                if batch is None:
                    batch = self.journal.batch("covers", ("Saved extra covers of %s" if row["path"] else "Added a cover of %s") % what)
                try:
                    if len(target) >= MAX_PATH:
                        raise OSError("path too long")
                    self.journal.create(batch, target, buf.getvalue(), row["path"] or journal_mod.ADDED)
                except OSError as e:
                    failed += 1
                    skipped.append("%s: %s" % (it["label"], e.strerror or e))
                    continue
                saved += 1
                held[mark] = named = name
                self.lib.note(row["issue_id"], target, it["height"], row["comic_id"], row["annual"])
            if saved:
                self._say(what, "saved %d extra cover%s from the comic" % (saved, "" if saved == 1 else "s")
                          if row["path"] else "added a variant cover: %s" % named)
            return dict(saved=saved, skipped=skipped, failed=failed, batch=batch if saved else None, name=named)

    def collect_variants(self, items: list) -> dict:
        """Move found variant covers (variant_collect.find's matched rows) into their series' Variants folders, as
        one undoable batch. A file already there byte for byte: this copy goes to the Recycle Bin. A different
        file of that name, or a file gone since the preview: skipped and said why."""
        with self.lock:
            plan, skipped = [], []
            for it in items:
                src, dst = it["path"], it["target"]
                if not os.path.isfile(src):
                    skipped.append(dict(path=src, reason="no longer there"))
                elif os.path.exists(dst):
                    if os.path.isfile(dst) and filecmp.cmp(src, dst, shallow=False):
                        plan.append(("recycle", it))
                    else:
                        skipped.append(dict(path=src, reason="a different file is already there"))
                else:
                    plan.append(("move", it))
            moved = recycled = 0
            batch = None
            if plan:
                batch = self.journal.batch("variant", "Collected %d variant cover%s"
                                           % (len(plan), "" if len(plan) == 1 else "s"))
            for op, it in plan:
                try:
                    if op == "recycle":
                        self.journal.recycle(batch, it["path"])
                        recycled += 1
                        continue
                    self.journal.move(batch, it["path"], it["target"])
                except OSError as e:
                    skipped.append(dict(path=it["path"], reason=str(e.strerror or e)))
                    continue
                moved += 1
                self.lib.note(it["issue_id"], it["target"], None, it["comic_id"], it["annual"])
            if batch:
                self._say("Variants", "collected %d, %d already there, %d skipped" % (moved, recycled, len(skipped)))
            return dict(moved=moved, recycled=recycled, skipped=skipped, batch=batch)

    def undo(self, batch_id: str) -> list:
        """Undo a journal batch. A filing undone puts the download back in staging, held, so it isn't filed again
        by itself."""
        with self.lock:
            kind = self.journal.kind_of(batch_id)
            problems = self.journal.undo(batch_id)
            if kind == "file":
                for e in self.journal.entries(batch_id):
                    sub = os.path.dirname(e["src"] or "")
                    if e["op"] == "move" and os.path.isfile(e["src"]) and os.path.isdir(sub):
                        with open(os.path.join(sub, HOLD_MARK), "w", encoding="utf-8") as f:
                            f.write("undone")
                        if VARIANT_SUB.search(os.path.basename(sub)):  # a variant's own folder stays one
                            label = library_index.describe(e["dst"] or "", 0, None)["variant"] or "variant"
                            with open(os.path.join(sub, VARIANT_MARK), "w", encoding="utf-8") as f:
                                f.write(label)
            self._reindex_after_undo(batch_id)
            return problems

    def _reindex_after_undo(self, batch_id: str):
        """An undo moves files the index knows: the paths now gone leave it at once, so the series page shows the
        issue missing again, and a file put back inside the library brings the next pass forward to match it."""
        paths = {p for e in self.journal.entries(batch_id) for p in (e["src"], e["dst"]) if p}
        self.lib.forget(sorted({library_index._key(p) for p in paths if not os.path.exists(p)}))
        roots = [library_index._key(r) for r in self.lib.roots_now()]
        if any(os.path.isfile(p) and any(library_index._key(p).startswith(os.path.join(r, "")) for r in roots)
               for p in paths):
            self.lib.wake()
