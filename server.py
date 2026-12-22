"""Mylar <-> AirDC++ missing-issue finder: HTTP server (JSON API + static page)."""
import datetime
import json
import logging
import mimetypes
import os
import re
import secrets
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import activity
from catalogue import DEAD_END, CatalogueError

HERE = os.path.dirname(os.path.abspath(__file__))
STATIC = os.path.join(HERE, "static")
log = logging.getLogger("mylar-airdcpp")

AIRDC_MESSAGES = {
    "unreachable": "AirDC++ isn't reachable at {url}",
    "login_failed": "AirDC++ login failed — check the user and password in config.ini",
    "no_hubs": "AirDC++ has no hubs connected",
}


class ApiError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def make_server(cfg, airdc, mylar_api, runner, downloads, host="127.0.0.1", port=None, feed=None, library=None,
                catalogue=None, refresh=None):
    feed = feed or activity.FEED
    run_id = secrets.token_hex(4)  # changes on every start, so an open page can tell the finder restarted
    health_cache = {"t": 0.0, "v": None}
    health_lock = threading.Lock()

    def today():
        return datetime.date.today().isoformat()

    def health(force=False):
        with health_lock:
            if not force and health_cache["v"] and time.monotonic() - health_cache["t"] < 15:
                return health_cache["v"]
        err = refresh.status().get("sync_error") if refresh is not None else None
        if err:
            cat = "Mylar sync failed: %s" % err
        else:
            try:
                cat_call("list_series", "wanted", cfg.annuals_on, today())
                cat = "ok"
            except ApiError as e:
                cat = str(e)
        v = {"catalogue": cat, "mylar_api": "ok" if mylar_api.ping() else "unreachable", "airdcpp": airdc.status()}
        with health_lock:
            health_cache.update(t=time.monotonic(), v=v)
        return v

    def mode_of(q):
        m = q.get("mode", "wanted")
        if m not in ("wanted", "all", "upgrade"):
            raise ApiError(400, "mode must be 'wanted', 'all' or 'upgrade'")
        if m == "upgrade" and library is None:
            raise ApiError(503, "The library check isn't running")
        return m

    def upgrade_series():
        info = cat_call("comics_info")
        counts = {}
        for i in library.scans():
            counts[i["comic_id"]] = counts.get(i["comic_id"], 0) + 1
        return [dict(info[cid], missing=n, wanted=n) for cid, n in counts.items() if cid in info]

    def upgrade_issues(comic_id):
        vol = cat_call("series_volume", comic_id)
        return [dict(issue_id=i["issue_id"], comic_id=i["comic_id"], series=i["series"], number=i["number"],
                     year=i["year"], annual=i["annual"], volume=None if i["annual"] else vol,
                     status="Scan · %d px" % i["height"], height=i["height"], upgrade_from=i["path"])
                for i in library.scans(comic_id)]

    def issues_for(comic_id, mode):
        if mode == "upgrade":
            return upgrade_issues(comic_id)
        return cat_call("missing_issues", comic_id, mode, cfg.annuals_on, today())

    def cat_call(name, *a):
        if catalogue is None:
            raise ApiError(503, "The catalogue isn't loaded")
        try:
            return getattr(catalogue, name)(*a)
        except CatalogueError as e:
            raise ApiError(503, "Catalogue unreadable: %s" % e)

    def route(method, path, q, body):
        if method == "GET" and path == "/api/health":
            return dict(health(), run=run_id)
        if method == "GET" and path == "/api/series":
            mode = mode_of(q)
            if mode == "upgrade":
                return {"series": upgrade_series()}
            return {"series": cat_call("list_series", mode, cfg.annuals_on, today())}
        if method == "GET" and path == "/api/catalogue":
            if refresh is None:
                raise ApiError(503, "The catalogue refresh isn't running")
            return refresh.status()
        if path.startswith("/api/library") and library is None:
            raise ApiError(503, "The library check isn't running")
        if method == "GET" and path == "/api/library":
            return library.status()
        if method == "GET" and path == "/api/library/unmatched":
            return {"files": library.unmatched()}
        if method == "GET" and path == "/api/library/duplicates":
            return {"issues": library.duplicates()}
        if method == "GET" and path == "/api/library/variants":
            return {"files": library.variants(q.get("comic_id") or None)}
        if method == "POST" and path == "/api/library/assign":
            body = body if isinstance(body, dict) else {}
            if not all(isinstance(body.get(k), str) and body.get(k) for k in ("path", "comic_id", "issue_id")):
                raise ApiError(400, "Expected {path, comic_id, issue_id, annual}")
            try:
                library.assign(body["path"], body["comic_id"], body["issue_id"], body.get("annual") is True)
            except ValueError as e:
                raise ApiError(400, str(e))
            return {"ok": True}
        m = re.fullmatch(r"/api/series/([^/]+)/issues", path)
        if method == "GET" and m:
            return {"issues": issues_for(m.group(1), mode_of(q))}
        m = re.fullmatch(r"/api/series/([^/]+)/search", path)
        if method == "POST" and m:
            body = body if isinstance(body, dict) else {}
            st = health(force=True)["airdcpp"]
            if st != "ok":
                raise ApiError(409, AIRDC_MESSAGES.get(st, "AirDC++: %s" % st).format(url=cfg.airdc_url))
            mode = mode_of(body)
            issues = issues_for(m.group(1), mode)
            ids = body.get("issue_ids")
            if ids is not None:
                if not isinstance(ids, list):
                    raise ApiError(400, "issue_ids must be a list")
                wanted = set(map(str, ids))
                issues = [i for i in issues if i["issue_id"] in wanted]
            else:
                live = [i for i in issues if i["status"] != DEAD_END]  # dead ends are searched only when ticked
                if issues and not live:
                    raise ApiError(400, "All of this series' missing issues are dead ends — tick them to search anyway")
                issues = live
            if not issues:
                raise ApiError(400, "No scans to upgrade" if mode == "upgrade" else "No missing issues to search for")
            main = [i for i in issues if not i["annual"]] or issues
            return {"job": runner.submit(m.group(1), main[0]["series"], issues, auto=body.get("auto") is True,
                                     smart=body.get("smart") is True, upgrade=mode == "upgrade")}
        m = re.fullmatch(r"/api/jobs/([^/]+)", path)
        if method == "GET" and m:
            j = runner.get(m.group(1))
            if j is None:
                raise ApiError(404, "No such search")
            return j
        if method == "POST" and path == "/api/download":
            if not isinstance(body, dict) or not isinstance(body.get("picks"), list) or not body.get("job"):
                raise ApiError(400, "Expected {job, picks: [...]}")
            return {"results": downloads.queue(str(body["job"]), [str(p) for p in body["picks"]])}
        if method == "GET" and path == "/api/queue":
            return {"items": downloads.items()}
        if method == "GET" and path == "/api/activity":
            try:
                after = int(q.get("after") or 0)
            except ValueError:
                raise ApiError(400, "after must be a number")
            return {"entries": feed.since(after)}
        raise ApiError(404, "Not found")

    class Handler(BaseHTTPRequestHandler):
        def _send(self, status, data, ctype="application/json; charset=utf-8"):
            if not isinstance(data, bytes):
                data = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def _static(self, rel):
            full = os.path.realpath(os.path.join(STATIC, rel))
            if not full.startswith(os.path.realpath(STATIC) + os.sep) or not os.path.isfile(full):
                return self._send(404, {"error": "Not found"})
            with open(full, "rb") as f:
                self._send(200, f.read(), (mimetypes.guess_type(full)[0] or "application/octet-stream"))

        def _handle(self, method):
            u = urllib.parse.urlsplit(self.path)
            path = urllib.parse.unquote(u.path)
            if method == "GET" and path in ("/", "/index.html"):
                return self._static("index.html")
            if method == "GET" and path.startswith("/static/"):
                return self._static(path[len("/static/"):])
            q = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
            body = None
            if method == "POST":
                n = int(self.headers.get("Content-Length") or 0)
                try:
                    body = json.loads(self.rfile.read(n) or b"null")
                except ValueError:
                    return self._send(400, {"error": "Invalid JSON"})
            try:
                out = route(method, path, q, body)
                self._send(200, out)
                # the open page polls these every few seconds: logging them would rotate real history out of the log
                if not (method == "GET" and (path in ("/api/activity", "/api/queue", "/api/health")
                                             or path.startswith("/api/jobs/"))):
                    log.info("%s %s 200", method, path)
            except ApiError as e:
                log.info("%s %s %d %s", method, path, e.status, e)
                self._send(e.status, {"error": str(e)})
            except Exception:
                log.exception("%s %s failed", method, path)
                self._send(500, {"error": "Internal error — see the server window"})

        def do_GET(self):
            self._handle("GET")

        def do_POST(self):
            self._handle("POST")

        def log_message(self, *a):
            pass

    return ThreadingHTTPServer((host, cfg.port if port is None else port), Handler)


def setup_logging(folder=os.path.join(HERE, "logs")):
    """Console plus logs\\mylar-airdcpp.log (rotated at 2 MB, 5 kept), and logs\\crash.log for a hard crash."""
    import faulthandler
    from logging.handlers import RotatingFileHandler

    os.makedirs(folder, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(threadName)s %(name)s: %(message)s")
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    for h in (logging.StreamHandler(),
              RotatingFileHandler(os.path.join(folder, "mylar-airdcpp.log"), maxBytes=2_000_000, backupCount=5,
                                  encoding="utf-8")):
        h.setFormatter(fmt)
        root.addHandler(h)
    # a crash below Python (no traceback otherwise) writes every thread's stack here; the file must stay open
    faulthandler.enable(open(os.path.join(folder, "crash.log"), "a", encoding="utf-8"), all_threads=True)
    logging.getLogger("mylar-airdcpp").info("Starting (log folder %s)", folder)


def main():
    import config
    from airdcpp import AirDC
    from catalogue import Catalogue, CatalogueRefresh
    from comicvine import ComicVine
    from downloads import DownloadManager
    from library_index import LibraryIndex
    from mylar_api import MylarApi
    from search_job import JobRunner

    setup_logging()
    cfg = config.load()
    airdc = AirDC(cfg.airdc_url, cfg.airdc_user, cfg.airdc_pass)
    mylar = MylarApi(cfg.mylar_base, cfg.mylar_api_key)
    os.makedirs(cfg.staging_dir, exist_ok=True)
    # The app's own catalogue: copied from Mylar now and every 2 minutes, topped up from ComicVine
    cat = Catalogue(cfg.app_db)
    try:
        n = cat.sync_from_mylar(cfg.mylar_db)
        log.info("Catalogue synced from Mylar: %d series, %d issues", n["series"], n["issues"])
    except CatalogueError as e:
        log.error("First catalogue sync failed (serving the last copy): %s", e)
    cv = ComicVine(cfg.comicvine_key) if cfg.comicvine_key else None
    refresh = CatalogueRefresh(cat, cfg.mylar_db, cv, activity.FEED)
    # every comic file under the library folders, matched to its issue: "have" comes from these from the first pass
    lib = LibraryIndex(cat, cfg.library_roots, json_cache=os.path.join(HERE, "data", "library-cache.json"),
                       annuals_on=cfg.annuals_on)
    # each finished search's outcome per issue: two empty searches in a row make a dead end
    runner = JobRunner(airdc, cfg.search_gap, cfg.collect_wait, weights=cfg.scoring,
                       on_searched=lambda cid, out: cat.record_searches(cid, out, time.time()))
    os.makedirs(os.path.join(HERE, "data"), exist_ok=True)
    dl = DownloadManager(airdc, mylar, runner, cfg.staging_dir, cfg.mylar_db, on_upgrade=lib.note, store=cat)
    runner.autopick = dl.queue
    runner.start()
    dl.start()
    lib.start()
    refresh.start()
    srv = make_server(cfg, airdc, mylar, runner, dl, library=lib, catalogue=cat, refresh=refresh)
    log.info("Serving on http://localhost:%d", cfg.port)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        sys.exit(0)


if __name__ == "__main__":
    main()
