"""A dev server for checking the page in a browser: the real routes on port 8096, over a copy of data/app.db.

AirDC++, downloads and Mylar's addComic are fakes. Searches run for real, but over fake DC, Easynews and usenet
sources that answer with made-up releases, and source settings are kept in the copy, so nothing here can reach
AirDC++, Easynews, an indexer or SABnzbd, change Mylar or touch the live database. No refresh, download or index
thread is started. Covers are real (fetched from
ComicVine) but cached in the scratch folder given.

    python tools/devserver.py <scratch folder> [port] [--filing]

--filing: switchover position 2 (set 3 in Settings to try editing) over a made-up library in the scratch folder;
--position3 starts it at position 3, where downloads are filed as CBZs with a ComicInfo.xml (basic fields: the dev
server never asks ComicVine) and Convert & tag works on the scratch library. Backups go to <scratch>\backups. Two series of the copy are pointed at
scratch folders holding fake comics (one to rename, one duplicate, one variant), one fake download waits in scratch
staging to be filed, and the Recycle Bin is a scratch folder. The real library, staging and Recycle Bin are never used.
"""
import os
import shutil
import sqlite3
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

import activity  # noqa: E402
import config  # noqa: E402
import server  # noqa: E402
from catalogue import Catalogue  # noqa: E402
from comicvine import ComicVine  # noqa: E402
from covers import Covers  # noqa: E402
from library_index import LibraryIndex  # noqa: E402
from mylar_api import MylarApiError  # noqa: E402
from search_job import JobRunner  # noqa: E402
from source_set import SourceSet  # noqa: E402
from sources import Batch, Hit, SourceError  # noqa: E402

MB = 1 << 20
CANNED = {  # made-up releases per source: the same digital release on two sources shows how rules break the tie
    "dc": [("{q} (digital) (Zone-Empire).cbz", 31), ("{q} (c2c) (Scanner).cbr", 22)],
    "easynews": [("{q} (digital) (Zone-Empire).cbz", 31), ("{q} (digital-hybrid).cbr", 45)],
    "usenet": [("{q} (digital) (Minutemen-Thoth).cbz", 52)],
}


class DevSource:
    """Answers every search with CANNED releases named after the pattern; a source with no login says so."""

    def __init__(self, name, settings):
        self.name, self.settings, self.n = name, settings, 0

    def _ready(self):
        if self.name == "easynews":
            return bool(self.settings.get("user") and self.settings.get("password"))
        if self.name == "usenet":
            return any(i.get("key") for i in self.settings.get("indexers", []))
        return True

    def search(self, pattern, limit, cancelled):
        if not self._ready():
            raise SourceError("auth", "dev %s: no login saved" % self.name)
        self.n += 1
        hits = [Hit(self.name, "%d-%d" % (self.n, k), name.format(q=pattern), mb * MB, sources=3 if self.name == "dc" else 0,
                    free_slots=1 if self.name == "dc" else 0, key="%s-%d" % (pattern, k))
                for k, (name, mb) in enumerate(CANNED[self.name])]
        return Batch(None, hits)

    def release(self, handle):
        pass

    def status(self):
        return "ok" if self._ready() else "not configured"


class Air:
    def status(self):
        return "ok"

    def bundles(self):
        return []


class Mylar:
    def ping(self):
        return True

    def recheck_files(self, comic_id):
        activity.FEED.add("mylar", "dev server: recheck of series %s was not sent to Mylar" % comic_id)
        return "dev"

    def force_process(self, *a):
        raise MylarApiError("dev server: forceProcess was not sent to Mylar", unreachable=False)

    def add_comic(self, comic_id):
        raise MylarApiError("dev server: addComic for %s was not sent to Mylar" % comic_id)


class Downloads:
    def queue(self, job, picks):
        return [dict(rid=p, issue_id=None, ok=False, error="dev server: nothing is downloaded") for p in picks]

    def items(self):
        return []

    def retry(self, issue_id):
        return False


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
        _cbr(os.path.join(folder, "%s 003 (%s).cbr" % (name, y)), 1450)                       # to convert & tag
        # a download: a CBR for the first series, a RAR misnamed .cbz for the second (as Usenet often sends)
        dl_name = "%s 004 (%s) (digital) (Zone-Empire)" % (name, y)
        _cbr(os.path.join(staging, iid["4"], dl_name + (".cbr" if not made else ".cbz")), 3056)
        made.append(name)
    c.commit()
    c.close()
    print("fake library for: %s" % ", ".join(made), flush=True)
    return lib_root, staging


def main():
    args = [a for a in sys.argv[1:] if a not in ("--filing", "--position3")]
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
    dst.execute("delete from meta where key in ('setting:sources', 'setting:comicvine_key')")
    # the live filing history points at real library files: an Undo in the dev server must never move them
    dst.execute("delete from journal")
    dst.execute("delete from journal_batches")
    dst.commit()
    dst.execute("vacuum")  # so the deleted secrets don't linger in free pages
    dst.close()
    src.close()
    cat = Catalogue(copy)
    if not cat.settings_get("catalogue_edited", False):  # an edited catalogue is no longer Mylar's to overwrite
        cat.sync_from_mylar(cfg.mylar_db)  # reads mylar.db only; brings Mylar's cover URLs into the copy
    filer = journal = editor = backup = lib_tools = None
    if filing_mode:
        import shutil
        from downloads import DownloadManager
        from filing import Filer
        from journal import Journal
        from sources import DCSource, OneSource
        for d in ("lib", "staging", "bin"):
            shutil.rmtree(os.path.join(scratch, d), ignore_errors=True)
        os.makedirs(os.path.join(scratch, "bin"))
        lib_root, staging = _fake_library(cat, scratch)
        n = [0]

        def to_bin(path):  # the dev Recycle Bin: a scratch folder
            n[0] += 1
            shutil.move(path, os.path.join(scratch, "bin", "%d-%s" % (n[0], os.path.basename(path))))
        cat.settings_set("switchover", 3 if "--position3" in sys.argv[1:] else 2)
        lib = LibraryIndex(cat, (lib_root,), annuals_on=cfg.annuals_on)
        lib.run_once()

        def position():
            return cat.settings_get("switchover", 1)
        import comicinfo
        journal = Journal(copy, recycle=to_bin, revert=lambda changes: editor.revert(changes),
                          write_info=comicinfo.restore)
        import threading
        from editing import Editor
        # editing over the scratch library; a folder edit re-matches it with one pass on a thread
        editor = Editor(cat, journal, position, lambda: (lib_root,),
                        lambda: threading.Thread(target=lib.run_once, daemon=True).start())
        tagger = comicinfo.Tagger(cat, None)  # no ComicVine in the dev server: basic tags, and a tag-later entry
        filer = Filer(cat, lib, journal, staging, lambda: cat.settings_get("naming", __import__("naming").DEFAULT_TEMPLATE),
                      position, mylar=Mylar(), recycle=to_bin, convert=lambda: cat.settings_get("convert_cbr", True),
                      tag=lambda: cat.settings_get("write_comicinfo", True), tagger=tagger)
        import backups
        import libtools
        backup = backups.Scheduler(copy, lambda: cat.settings_get("backup_dir", os.path.join(scratch, "backups")),
                                   activity.FEED)
        lib_tools = libtools.LibraryTools(cat, lib, journal, None, filer.lock, position, recycle=to_bin)
    else:
        lib = LibraryIndex(cat, cfg.library_roots, annuals_on=cfg.annuals_on)  # last pass's rows; never walks
    cov = Covers(cat, os.path.join(scratch, "covers"),
                 mylar_cache_dir=os.path.join(os.path.dirname(os.path.abspath(cfg.mylar_db)), "cache"))
    cv = ComicVine(cfg.comicvine_key) if cfg.comicvine_key else None
    srcs = SourceSet(cat, Air(), cfg, build=DevSource)
    runner = JobRunner(sources=srcs, rules=srcs.rules)
    runner.start()
    dl = Downloads()
    if filing_mode:
        # a real download watcher over scratch staging: the fake download there is filed as an orphan
        dl = DownloadManager(Air(), Mylar(), runner, staging, cfg.mylar_db, poll=3, store=cat, recycle=to_bin,
                             sources=OneSource(DCSource(Air(), 0, 0)), filer=filer, position=position)
        dl.start()
    srv = server.make_server(cfg, Air(), Mylar(), runner, dl, port=port, library=lib, catalogue=cat, covers=cov,
                             cv=cv, open_file=lambda p: activity.FEED.add("mylar", "dev server: would open %s" % p),
                             sources=srcs, filer=filer, journal=journal, editor=editor, backup=backup, tools=lib_tools)
    print("dev server on http://127.0.0.1:%d (catalogue copy %s)" % (port, copy), flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
