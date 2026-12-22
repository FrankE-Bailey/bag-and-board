"""A dev server for checking the page in a browser: the real routes on port 8096, over a copy of data/app.db.

AirDC++, searches, downloads and Mylar's addComic are fakes, and no refresh, search, download or index thread is
started, so nothing here can reach AirDC++, change Mylar or touch the live database. Covers are real (fetched from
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


class Air:
    def status(self):
        return "ok"


class Mylar:
    def ping(self):
        return True

    def add_comic(self, comic_id):
        raise MylarApiError("dev server: addComic for %s was not sent to Mylar" % comic_id)


class Runner:
    """Every search finishes at once with nothing found."""

    def __init__(self):
        self.jobs, self.n = {}, 0

    def submit(self, comic_id, series, issues, auto=False, smart=False, upgrade=False):
        self.n += 1
        jid = "dev%d" % self.n
        self.jobs[jid] = dict(id=jid, state="done", progress=dict(done=len(issues), total=len(issues)),
                              issues=[dict(i, query="%s %s" % (series, i["number"]), results=[], hidden=0)
                                      for i in issues])
        activity.FEED.add("search", "dev search: %s, %d issues" % (series, len(issues)))
        return jid

    def get(self, jid):
        return self.jobs.get(jid)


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
    dst.close()
    src.close()
    cat = Catalogue(copy)
    cat.sync_from_mylar(cfg.mylar_db)  # reads mylar.db only; brings Mylar's cover URLs into the copy
    lib = LibraryIndex(cat, cfg.library_roots, annuals_on=cfg.annuals_on)  # last pass's rows; never walks
    cov = Covers(cat, os.path.join(scratch, "covers"),
                 mylar_cache_dir=os.path.join(os.path.dirname(os.path.abspath(cfg.mylar_db)), "cache"))
    cv = ComicVine(cfg.comicvine_key) if cfg.comicvine_key else None
    srv = server.make_server(cfg, Air(), Mylar(), Runner(), Downloads(), port=port, library=lib, catalogue=cat, covers=cov,
                             cv=cv, open_file=lambda p: activity.FEED.add("mylar", "dev server: would open %s" % p))
    print("dev server on http://127.0.0.1:%d (catalogue copy %s)" % (port, copy), flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
