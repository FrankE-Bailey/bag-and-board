"""A dev server for checking the page in a browser: the real routes on port 8096, over a copy of data/app.db.

AirDC++ and downloads are fakes. Searches run for real, but over fake DC, Easynews, usenet and GetComics
sources that answer with made-up releases (GetComics adds a pack of #1-12 for any series), and source settings are kept in the copy, so nothing here can reach
AirDC++, Easynews, an indexer or SABnzbd or touch the live database. No refresh, download or index
thread is started. Covers are real (fetched from
ComicVine) but cached in the scratch folder given.

    python tools/devserver.py <scratch folder> [port] [--filing]

Folder links on the Unmatched files page are applied over the copy's catalogue in either mode (undo only reverts this session's edits).

--filing: over a made-up library in the scratch folder. Backups go to <scratch>\backups. Two series of the copy are pointed at
scratch folders holding fake comics (one to rename, one duplicate, one variant), one fake download waits in scratch
staging to be filed, and the Recycle Bin is a scratch folder. Downloads are made up on the spot in scratch staging
(a GetComics pack is a zip of tiny comics, split into each issue's folder and filed). The real library, staging and Recycle Bin are never used.
"""
import os
import re
import shutil
import sqlite3
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

import access  # noqa: E402
import activity  # noqa: E402
import config  # noqa: E402
import filetypes  # noqa: E402
import languages  # noqa: E402
import server  # noqa: E402
import store  # noqa: E402
from catalogue import Catalogue  # noqa: E402
from comicvine import ComicVine  # noqa: E402
from covers import Covers  # noqa: E402
from library_index import LibraryIndex  # noqa: E402
from mylar_import import MylarImport  # noqa: E402
from search_job import JobRunner  # noqa: E402
from source_set import SourceSet  # noqa: E402
from sources import Batch, Hit, Progress, SourceError, folder_key  # noqa: E402

MB = 1 << 20
CANNED = {  # made-up releases per source: the same digital release on two sources shows how rules break the tie
    "dc": [("{q} (digital) (Zone-Empire).cbz", 31), ("{q} (c2c) (Scanner).cbr", 22)],
    "easynews": [("{q} (digital) (Zone-Empire).cbz", 31), ("{q} (digital-hybrid).cbr", 45)],
    "usenet": [("{q} (digital) (Minutemen-Thoth).cbz", 52)],
    "getcomics": [("{q} (digital) (Zone-Empire).zip", 33)],
    "torrents": [("{q} (digital) (Zone-Empire)", 31)],
    "soulseek": [("{q} (digital) (Zone-Empire).cbz", 31)],
}
PACK_RANGE = (1, 12)


class DevSource:
    """Answers every search with CANNED releases named after the pattern; a source with no login says so."""

    def __init__(self, name, settings):
        self.name, self.settings, self.n = name, settings, 0
        self.done = {}
        if name == "soulseek":
            self.info = lambda: dict(state="ok", listening=True, reached=False, scanning=False, folders=212, files=4310, missing=[],
                                     sending=1, waiting=3, blocked=[dict(id=0, user="made-up-user", why="their profile: pay 5 USDT first")])

    def _ready(self):
        if self.name in ("easynews", "soulseek"):
            return bool(self.settings.get("user") and self.settings.get("password"))
        if self.name == "usenet":
            return any(i.get("key") for i in self.settings.get("indexers", []))
        return True

    def search(self, pattern, limit, cancelled):
        if not self._ready():
            raise SourceError("auth", "dev %s: no login saved" % self.name)
        self.n += 1
        hits = [Hit(self.name, "%d-%d" % (self.n, k), name.format(q=pattern), mb * MB, sources=3 if self.name in ("dc", "torrents", "soulseek") else 0,
                    free_slots=1 if self.name in ("dc", "soulseek") else 0, key="%s-%d" % (pattern, k))
                for k, (name, mb) in enumerate(CANNED[self.name])]
        if pattern.endswith(" connecting") and self.name == "getcomics":  # pieces of a picture, one of them of no series here
            who = pattern[:-11].title()
            hits = [Hit(self.name, "%d-c%d" % (self.n, k), "%s (%s Connecting Variant) (Zone-Empire).cbz" % (n, who), MB, key="%s-c%d" % (pattern, k))
                    for k, n in enumerate(("Star Trek - Lower Decks 011 (2025)", "Star Trek - Lower Decks 012 (2025)", "Made-Up Comic 001 (2025)"))]
        series = re.sub(r"\s+#?\d+$", "", pattern)
        if self.name == "getcomics" and series != pattern:
            hits.append(Hit(self.name, "%d-pack" % self.n, "%s %03d-%03d (digital) (Zone-Empire).zip" % ((series,) + PACK_RANGE),
                            180 * MB, key="%s-pack" % series, pack=PACK_RANGE))
        return Batch(None, hits)

    def download(self, hit, target):
        """Made up at once in scratch staging: a pack is a zip of tiny comics, anything else one tiny comic."""
        import zipfile
        folder = target.rstrip("\\/")
        if self.name == "soulseek":  # never ends, so there's one to cancel
            self.done[folder_key(folder)] = Progress("downloading", 0.4)
            return
        if hit.pack:
            series = re.sub(r"\s+\d+-\d+.*$", "", hit.name)
            tmp = os.path.join(folder, "tmp.cbz")
            with zipfile.ZipFile(os.path.join(folder, hit.name), "w") as z:
                for n in range(hit.pack[0], hit.pack[1] + 1):
                    _cbz(tmp, 3056)
                    z.write(tmp, "%s %03d (digital) (Zone-Empire).cbz" % (series, n))
            os.remove(tmp)
        else:
            _cbz(os.path.join(folder, os.path.splitext(hit.name)[0] + ".cbz"), 3056)
        self.done[folder_key(folder)] = Progress("finished", 1.0)

    def progress(self):
        return dict(self.done)

    def forget(self, folder):
        self.done.pop(folder_key(folder), None)

    def release(self, handle):
        pass

    def status(self):
        return "ok" if self._ready() else "not configured"


class Air:
    def status(self):
        return "ok"

    def bundles(self):
        return []


class Downloads:
    def queue(self, job, picks):
        return [dict(rid=p, issue_id=None, ok=False, error="dev server: nothing is downloaded") for p in picks]

    def items(self):
        return []

    def sweep(self):
        return 0

    def cancel(self, issue_id):
        from downloads import CancelError
        raise CancelError("dev server: nothing is downloaded")

    def retry(self, issue_id):
        return False

    def in_pipeline(self, issue_id):
        return False

    def queue_hit(self, name, hit, iss, job_id=None, rid=None):
        return dict(rid=rid or hit.rid, issue_id=iss["issue_id"], ok=False, error="dev server: nothing is downloaded")


def _cbz(path, height):
    """A tiny but real comic: three PNG pages of the given height."""
    import struct
    import zipfile
    page = b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR" + struct.pack(">II", 1000, height) + b"\x08\x02\0\0\0"
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with zipfile.ZipFile(path, "w") as z:
        for i in range(3):
            z.writestr("p%02d.png" % i, page)


RAR_EXE = next((p for p in (shutil.which("rar"), r"D:\Programs\WinRAR\Rar.exe", r"C:\Program Files\WinRAR\Rar.exe")
                if p and os.path.isfile(p)), None)


def _cbr(path, height):
    """A tiny but real RAR comic (needs WinRAR's Rar.exe); a CBZ when there's no Rar.exe."""
    import subprocess
    import tempfile
    if RAR_EXE is None:
        return _cbz(os.path.splitext(path)[0] + ".cbz", height)
    with tempfile.TemporaryDirectory() as t:
        pages = os.path.join(t, "pages.zip")
        _cbz(pages, height)
        import zipfile
        with zipfile.ZipFile(pages) as z:
            z.extractall(os.path.join(t, "p"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        rar = os.path.join(t, "out.rar")
        subprocess.run([RAR_EXE, "a", "-ep1", "-inul", rar] + sorted(
            os.path.join(t, "p", n) for n in os.listdir(os.path.join(t, "p"))), check=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        shutil.move(rar, path)


def _fake_library(cat, scratch):
    """Point two series of the catalogue copy at scratch folders and fill them; returns (library root, staging)."""
    import naming
    lib_root, staging = os.path.join(scratch, "lib"), os.path.join(scratch, "staging")
    c = sqlite3.connect(cat.path)
    picks = c.execute("""select s.comic_id, s.name, s.year, s.publisher from series s
                         where (select count(*) from issues i where i.comic_id = s.comic_id and i.annual = 0
                                and i.number in ('1', '2', '3', '4')) = 4
                         order by s.name limit 2""").fetchall()
    c.execute("delete from files")
    c.execute("delete from assignments")
    made = []
    for cid, name, year, pub in picks:
        folder = naming.series_folder(lib_root, pub, name, year)
        c.execute("update series set location = ? where comic_id = ?", (folder, cid))
        iid = dict(c.execute("select number, issue_id from issues where comic_id = ? and annual = 0", (cid,)).fetchall())
        y = year or "2000"
        _cbz(os.path.join(folder, "%s 1.cbz" % name), 1450)                                   # to rename
        _cbz(os.path.join(folder, "%s 002 (%s).cbz" % (name, y)), 1450)                       # a duplicate pair
        _cbz(os.path.join(folder, "%s 002 (%s) (digital).cbz" % (name, y)), 3056)
        _cbz(os.path.join(folder, "%s 003 (%s) (VC - Somebody).cbz" % (name, y)), 3056)       # a loose variant
        _cbr(os.path.join(folder, "%s 003 (%s).cbr" % (name, y)), 1450)                       # a CBR copy
        # a download: a CBR for the first series, a RAR misnamed .cbz for the second (as Usenet often sends)
        dl_name = "%s 004 (%s) (digital) (Zone-Empire)" % (name, y)
        _cbr(os.path.join(staging, iid["4"], dl_name + (".cbr" if not made else ".cbz")), 3056)
        made.append(name)
    c.commit()
    c.close()
    print("fake library for: %s" % ", ".join(made), flush=True)
    return lib_root, staging


def main():
    args = [a for a in sys.argv[1:] if a != "--filing"]
    filing_mode = "--filing" in sys.argv[1:]
    scratch = os.path.abspath(args[0])
    port = int(args[1]) if len(args) > 1 else 8096
    os.makedirs(scratch, exist_ok=True)
    cfg = config.load()
    copy = os.path.join(scratch, "dev-app.db")
    src = sqlite3.connect("file:%s?mode=ro" % cfg.app_db.replace("\\", "/"), uri=True)
    dst = sqlite3.connect(copy)
    src.backup(dst)
    # the real source settings hold passwords and keys: never carry them into a scratch copy
    dst.execute("delete from meta where key in ('setting:sources', 'setting:comicvine_key', 'setting:notifications', "
                "'setting:metron_token', 'setting:drop_folder')")
    # the live filing history points at real library files: an Undo in the dev server must never move them
    dst.execute("delete from journal")
    dst.execute("delete from journal_batches")
    dst.commit()
    dst.execute("vacuum")  # so the deleted secrets don't linger in free pages
    dst.close()
    src.close()
    cat = Catalogue(copy)
    store.watch(copy)
    filer = journal = editor = backup = None
    import issue_details
    details = issue_details.Fetcher(cat, None)  # no ComicVine in the dev server: Settings says it needs a key
    if filing_mode:
        import shutil
        from downloads import DownloadManager
        from filing import Filer
        from journal import Journal
        for d in ("lib", "staging", "bin"):
            shutil.rmtree(os.path.join(scratch, d), ignore_errors=True)
        os.makedirs(os.path.join(scratch, "bin"))
        lib_root, staging = _fake_library(cat, scratch)
        n = [0]

        def to_bin(path):  # the dev Recycle Bin: a scratch folder
            n[0] += 1
            shutil.move(path, os.path.join(scratch, "bin", "%d-%s" % (n[0], os.path.basename(path))))
        lib = LibraryIndex(cat, (lib_root,), annuals_on=cfg.annuals_on)
        lib.run_once()
        journal = Journal(copy, recycle=to_bin, revert=lambda changes: editor.revert(changes))
        import threading
        from editing import Editor
        # editing over the scratch library; a folder edit re-matches it with one pass on a thread
        editor = Editor(cat, journal, lambda: (lib_root,),
                        lambda: threading.Thread(target=lib.run_once, daemon=True).start())
        filer = Filer(cat, lib, journal, staging, lambda: cat.settings_get("naming", __import__("naming").DEFAULT_TEMPLATE),
                      recycle=to_bin)
        # the index still lists the real library's other series: a dev copy never sweeps them
        filer.resolve_identical = lambda: dict(groups=0, recycled=0, batch=None,
                                               problems=["dev server: identical copies are only removed by the live app"])
        import backups
        backup = backups.Scheduler(copy, lambda: cat.settings_get("backup_dir", os.path.join(scratch, "backups")),
                                   activity.FEED)
    else:
        lib = LibraryIndex(cat, cfg.library_roots, annuals_on=cfg.annuals_on)  # last pass's rows; never walks
        from editing import Editor
        from journal import Journal

        def no_recycle(path):
            raise RuntimeError("the dev server never recycles real files")
        # folder links over the copy's catalogue only: Undo reverts this session's edits, no file is ever moved
        journal = Journal(copy, recycle=no_recycle, revert=lambda changes: editor.revert(changes))
        editor = Editor(cat, journal, lib.roots_now, lambda: None)  # roots as the live app has them
    cov = Covers(cat, os.path.join(scratch, "covers"))
    cv = ComicVine(cfg.comicvine_key) if cfg.comicvine_key else None
    srcs = SourceSet(cat, Air(), cfg, build=DevSource)
    runner = JobRunner(sources=srcs, rules=srcs.rules)
    runner.start()
    dl = Downloads()
    if filing_mode:
        # a real download watcher over scratch staging: the fake download there is filed as an orphan
        dl = DownloadManager(Air(), runner, staging, poll=3, store=cat, sources=srcs, filer=filer)
        dl.recycle = to_bin  # a split pack's leftovers go to the scratch Recycle Bin
        dl.start()
    # automatic search over the copy: never on its own (no thread), only Run now; its picks go nowhere
    import autosearch
    runner.autogate = autosearch.Gate(cat, dl, staging if filing_mode else scratch).queue
    auto = autosearch.AutoSearch(cat, runner, annuals_on=cfg.annuals_on, can_search=lambda: True, scans=lib.scans)
    exp, vpass = server.build_explore(cat, cv, details, copy)  # over the scratch copy; the pass is off until Start
    from reading_lists import ReadingLists
    lists = ReadingLists(copy, exp.cvdb)
    books = server.build_books(copy, lists)  # its unpack cache sits beside the scratch copy
    import datetime
    import releases as releases_mod
    mine = sorted(cat.catalogue_volume_ids())
    rel = releases_mod.Releases(cat, DevWeekCV(mine[0] if mine else None), activity.FEED, cfg.annuals_on)
    rel.early = DevTalkHard(mine[0] if mine else None)
    cat.settings_set("releases_talkhard", True)
    for week in (releases_mod.week_of(datetime.date.today().isoformat()),):
        rel.fetch(week)  # the made-up week, cached in the copy; no thread, so ComicVine is never asked
    # import over the copy: a made-up ComicVine, never automatic, and Import from... copies into a scratch library
    import importer as importer_mod
    from unmatched import UnmatchedFolders
    import_root = os.path.join(scratch, "import-lib")
    os.makedirs(import_root, exist_ok=True)
    dev_cv = DevImportCV()
    imp = importer_mod.Importer(cat, dev_cv, lib, journal, UnmatchedFolders(lib, cat, editor, dev_cv, lambda: (import_root,)),
                                lambda: (import_root,), activity.FEED, auto_fn=lambda: False)
    if journal is not None:
        journal.unimport, journal.check_undo = imp.unimport, imp.check_undo
    imp.after_pass()
    imp.start()
    from connecting import Connecting
    from extracovers import ExtraCovers
    from bundle_finder import BundleFinder
    from damage import LibraryCheck
    checker = LibraryCheck(cat.path, cat)  # off until it's started
    checker.start()
    if filer is not None:
        filer.damaged = checker.is_damaged
    from collected import Books
    from keys import Keys
    from swap import Swapper
    from swap_get import Getter
    from gcd import CoverNames
    from remover import SeriesRemover
    import drop as drop_mod
    from filing import Outcome

    class NoFiling:  # outside --filing mode a dev copy never moves a file into the real library
        def file_loose(self, *a, **kw):
            return Outcome("held", "dev server: run with --filing to file into the scratch library", [])

        def copies(self, *a):
            return ""

        def set_aside(self, paths, folder):
            return [], ["dev server: run with --filing to set files aside"]

        def save_covers(self, *a):
            raise ValueError("dev server: run with --filing to save covers")
    box = drop_mod.DropFolder(cat, filer or NoFiling(), lambda: cat.settings_get("drop_folder", "") or None,
                              activity.FEED)
    box.start()
    names = CoverNames(cat.path, cat)
    names.after = [Books(cat.path, cat).run_once, Keys(cat.path, cat).run_once]
    import metron
    pictures = metron.CoverPictures(cat.path, metron.Metron(lambda: cat.settings_get(metron.SETTING, "") or ""))
    extra = ExtraCovers(cat, lib, filer or NoFiling(), books.reader, journal)
    from cover_finder import CoverFinder
    extra.finder = CoverFinder(cat.path)  # its thread isn't started: reading the whole library's archives is the app's job
    extra.cover_names = names
    names.start()
    from pagecounts import PageCounter
    counter = PageCounter(copy, books.reader.count)
    counter.start()
    filetypes.use(lambda: cat.settings_get("file_types", None))
    languages.use(lambda: cat.settings_get("languages", None))
    swapper = Swapper(cat, lib, journal, (lambda: (lib_root,)) if filing_mode else lib.roots_now, lambda cid: False,
                      Books(cat.path, cat), editor, damaged=checker.is_damaged, feed=activity.FEED) if journal is not None else None
    srv = server.make_server(cfg, Air(), runner, dl, port=port, library=lib, catalogue=cat, covers=cov,
                             cv=cv, open_file=lambda p: activity.FEED.add("library", "dev server: would open %s" % p),
                             sources=srcs, filer=filer, journal=journal, editor=editor, backup=backup, details=details,
                             explore=exp, vpass=vpass, releases=rel, importer=imp, drop=box,
                             # removing: in --filing mode its files go to the scratch Recycle Bin; otherwise the
                             # journal's recycle refuses, so only the catalogue copy changes
                             remover=SeriesRemover(cat, lib, journal, (lambda: (lib_root,)) if filing_mode else lib.roots_now,
                                                   lambda cid: False, activity.FEED) if journal is not None else None,
                             swapper=swapper, swap_getter=Getter(cat, cv, editor, runner, swapper, lib.roots_now, activity.FEED) if swapper else None,
                             # Import from Mylar writes only the copy (keys and sources land in the copy's settings)
                             mylar=MylarImport(cat, journal, sources=srcs, library=lib, cv=None, feed=activity.FEED)
                             if journal is not None else None,
                             lists=lists, books=books, auto=auto, page_counter=counter,
                             extra=extra, bundle_finder=BundleFinder(cat.path), checker=checker, cover_names=names, metron_covers=pictures,
                             connecting=Connecting(cat, lib, runner),
                             # "bagbox" stands for another device: point a browser's name for it at 127.0.0.1
                             access=access.Access(cat), allowed_hosts=["bagbox"])
    print("dev server on http://127.0.0.1:%d (catalogue copy %s)" % (port, copy), flush=True)
    srv.serve_forever()


class DevImportCV:
    """A made-up ComicVine for Import: any name is a 60-issue volume from 2000 and a 6-issue one from 1990."""
    api_key = "dev"

    def _vols(self, name):
        import hashlib
        h = hashlib.sha1(name.lower().encode("utf-8")).hexdigest()[:8]
        return [{"volume_id": "dev-imp-%s-a" % h, "name": name, "start_year": "2000", "publisher": "Dev Comics",
                 "issues": 60, "cover_url": None, "deck": None},
                {"volume_id": "dev-imp-%s-b" % h, "name": name, "start_year": "1990", "publisher": "Other Press",
                 "issues": 6, "cover_url": None, "deck": None}]

    def search_volumes(self, name, limit=20, priority="user"):
        self._names = getattr(self, "_names", {})
        vols = self._vols(name)
        for v in vols:
            self._names[v["volume_id"]] = v
        return vols

    def volume(self, vid, priority="user"):
        return dict(self._names[vid])

    def volume_issues(self, vid, priority="user"):
        n = self._names[vid]["issues"]
        return [{"issue_id": "%s-%d" % (vid, i), "number": str(i), "cover_date": "2000-01-01", "store_date": None,
                 "cover_url": None, "name": None} for i in range(1, n + 1)]


class DevTalkHard:
    """A made-up TalkHard: an issue of one catalogue series, one ComicVine's made-up week also has, and one it hasn't."""
    def __init__(self, mine):
        self.mine = mine

    def week(self, mon):
        import datetime
        day = (datetime.date.fromisoformat(mon) + datetime.timedelta(days=2)).isoformat()
        rows = [(None, "7", "Not Listed Yet", "Image Comics"), ("dev-901", "1", "Made Up Heroes", "Image Comics")]
        if self.mine:
            rows.append((self.mine, "1000", "announced", None))
        return [{"issue_id": None, "number": n, "store_date": day, "volume_id": v, "volume_name": name,
                 "start_year": "2026", "publisher": pub} for v, n, name, pub in rows]


class DevWeekCV:
    """A made-up ComicVine week for the Releases page: three new series and a new issue of one catalogue series,
    so New on ComicVine and the pull list show without asking ComicVine."""
    api_key = "dev"

    def __init__(self, mine):
        self.mine = mine

    def week_issues(self, mon, sun, priority="releases", max_pages=5):
        import datetime
        day = (datetime.date.fromisoformat(mon) + datetime.timedelta(days=2)).isoformat()
        rows = [("dev-%s-%d" % (mon, n), str(n), vid, name) for n, (vid, name) in enumerate(
            [("dev-901", "Made Up Heroes"), ("dev-902", "Pretend Comics Presents"), ("dev-903", "No Such Book")], 1)]
        if self.mine:
            rows.append(("dev-%s-pull" % mon, "999", self.mine, "pull list"))
        return [{"issue_id": i, "number": n, "name": None, "cover_date": None, "store_date": day, "cover_url": None,
                 "volume_id": v, "volume_name": name} for i, n, v, name in rows], False

    def volumes_by_ids(self, ids, priority="releases"):
        pubs = {"dev-901": "Image", "dev-902": "Boom! Studios"}  # dev-903 has none: Unknown publisher
        return [{"volume_id": i, "name": {"dev-901": "Made Up Heroes", "dev-902": "Pretend Comics Presents"}.get(i),
                 "start_year": "2026", "publisher": pubs.get(i), "issues": 4, "cover_url": None, "deck": None}
                for i in ids]


if __name__ == "__main__":
    main()
