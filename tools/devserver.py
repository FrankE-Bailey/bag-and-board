"""A dev server for checking the page in a browser: the real routes on port 8096, over a copy of data/app.db.

AirDC++, downloads and Mylar's addComic are fakes. Searches run for real, but over fake DC, Easynews and usenet
sources that answer with made-up releases, and source settings are kept in the copy, so nothing here can reach
AirDC++, Easynews, an indexer or SABnzbd, change Mylar or touch the live database. No refresh, download or index
thread is started. Covers are real (fetched from
ComicVine) but cached in the scratch folder given.

    python tools/devserver.py <scratch folder> [port]
"""
import os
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


class Mylar:
    def ping(self):
        return True

    def add_comic(self, comic_id):
        raise MylarApiError("dev server: addComic for %s was not sent to Mylar" % comic_id)


class Downloads:
    def queue(self, job, picks):
        return [dict(rid=p, issue_id=None, ok=False, error="dev server: nothing is downloaded") for p in picks]

    def items(self):
        return []


def main():
    scratch = os.path.abspath(sys.argv[1])
    port = int(sys.argv[2]) if len(sys.argv) > 2 else 8096
    os.makedirs(scratch, exist_ok=True)
    cfg = config.load()
    copy = os.path.join(scratch, "dev-app.db")
    src = sqlite3.connect("file:%s?mode=ro" % cfg.app_db.replace("\\", "/"), uri=True)
    dst = sqlite3.connect(copy)
    src.backup(dst)
    # the real source settings hold passwords and keys: never carry them into a scratch copy
    dst.execute("delete from meta where key = 'setting:sources'")
    dst.commit()
    dst.execute("vacuum")  # so the deleted secrets don't linger in free pages
    dst.close()
    src.close()
    cat = Catalogue(copy)
    cat.sync_from_mylar(cfg.mylar_db)  # reads mylar.db only; brings Mylar's cover URLs into the copy
    lib = LibraryIndex(cat, cfg.library_roots, annuals_on=cfg.annuals_on)  # last pass's rows; never walks
    cov = Covers(cat, os.path.join(scratch, "covers"),
                 mylar_cache_dir=os.path.join(os.path.dirname(os.path.abspath(cfg.mylar_db)), "cache"))
    cv = ComicVine(cfg.comicvine_key) if cfg.comicvine_key else None
    srcs = SourceSet(cat, Air(), cfg, build=DevSource)
    runner = JobRunner(sources=srcs, rules=srcs.rules)
    runner.start()
    srv = server.make_server(cfg, Air(), Mylar(), runner, Downloads(), port=port, library=lib, catalogue=cat, covers=cov,
                             cv=cv, open_file=lambda p: activity.FEED.add("mylar", "dev server: would open %s" % p),
                             sources=srcs)
    print("dev server on http://127.0.0.1:%d (catalogue copy %s)" % (port, copy), flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
