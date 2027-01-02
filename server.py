"""Bag & Board: HTTP server (JSON API + static page)."""
import access as access_mod
import base64
import binascii
import datetime
import ipaddress
import issue_info
import json
import logging
import mimetypes
import os
import re
import socket
import secrets
import subprocess
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import activity
import autolog
import autosearch
import backups
import explore as explore_mod
import issue_details
import filetypes
import gzip
import languages
import pdf
import config
import naming
import scoring
import source_set
import store
import catalogue as catalogue_mod
import journal as journal_mod
import trades
import variant_collect
import collected
import keys as keys_mod
import mine as mine_mod
import gcd
import metron
from covers import TYPES as PICTURE_TYPES
import desktop
import variants
import volume_pass
from catalogue import DEAD_END, CatalogueError
from downloads import CancelError
from editing import EditError, Editor
from unmatched import ApplyError, UnmatchedFolders
import covertable
import lookalike
import comicvine
from comicvine import ComicVineBusy, ComicVineError

HERE = os.path.dirname(os.path.abspath(__file__))
STATIC = os.path.join(HERE, "static")
log = logging.getLogger("mylar-airdcpp")

AIRDC_MESSAGES = {
    "unreachable": "AirDC++ isn't reachable at {url}",
    "login_failed": "AirDC++ login failed — check the user and password in config.ini",
    "no_hubs": "AirDC++ has no hubs connected",
}


FIELDS = ["number", "year", "cover_date", "tags", "group", "height", "pages", "source", "size"]
# where Collect variants looks, besides the library: Mylar's old completed downloads and the whole comics drive
VARIANT_SOURCES_DEFAULT = (r"Q:\Media\mylar_complete", r"Q:\Comics") if os.name == "nt" else ()
DISPLAY_DEFAULT = {"cards": ["number", "year", "group", "height", "pages"],
                   "list": ["number", "year", "cover_date", "group", "height", "size", "tags"]}
# set here rather than from mimetypes, which on Windows reads the registry and can call .js text/plain
CONTENT_TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
                 ".mjs": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8",
                 ".svg": "image/svg+xml", ".json": "application/json; charset=utf-8", ".jpg": "image/jpeg",
                 ".jpeg": "image/jpeg", ".png": "image/png", ".gif": "image/gif", ".webp": "image/webp",
                 ".ico": "image/x-icon"}
CHUNK = 1 << 20


def content_type(path):
    ext = os.path.splitext(path)[1].lower()
    return CONTENT_TYPES.get(ext) or mimetypes.guess_type(path)[0] or "application/octet-stream"


ICON_CACHE = "private, max-age=300, stale-while-revalidate=3600"  # else each new icon asks again, and waits behind the covers
COVER_CACHE = "max-age=604800"  # a week: cached pictures don't change under their names


def cover_size(q):
    size = q.get("size", "small")
    if size not in ("small", "large", "thumb"):
        raise ApiError(400, "size must be 'thumb', 'small' or 'large'")
    return size


def network_names():
    """This machine's name and IPv4 addresses: what another device on the network reaches it by."""
    host = socket.gethostname()
    names = {host, socket.getfqdn()}
    try:
        names.update(info[4][0] for info in socket.getaddrinfo(host, None, socket.AF_INET))
    except OSError:
        pass
    return sorted(n.lower() for n in names if n and n != "0.0.0.0")


# all another device gets before it logs in
LOGIN_FILES = ("login.html", "js/login.js", "app.css", "brand-icon.png", "brand-word.png", "favicon.ico", "icon-192.png")
LOGIN_BODY = 4096  # bytes: a login is no bigger
IDLE = 60          # seconds a connection is kept open for the next request
PACK_FROM = 1400   # bytes: a smaller answer fits in one packet as it is
PACKED = ("text/", "application/json", "application/javascript", "image/svg", "application/atom")
LOGIN_WAIT = 10    # seconds for all of it to arrive
LOCAL_NAMES = ("127.0.0.1", "localhost", "[::1]", "::1")
FORWARDED = ("X-Forwarded-For", "X-Forwarded-Host", "X-Real-IP", "Forwarded", "Via", "CF-Connecting-IP")


def from_here(peer, host, headers) -> bool:
    """Whether a request comes from this computer: over its own loopback, asking for it by a local name, and not
    passed on by a proxy or tunnel for somebody else."""
    host = (host or "").strip().lower()
    try:
        if not ipaddress.ip_address(peer).is_loopback:
            return False
    except ValueError:
        return False
    return (host in LOCAL_NAMES or host.rpartition(":")[0] in LOCAL_NAMES) and not any(headers.get(h) for h in FORWARDED)


def same_computer(peer) -> bool:
    try:
        return ipaddress.ip_address(peer).is_loopback
    except ValueError:
        return False


def cookie_value(header, name):
    for part in (header or "").split(";"):
        k, _, v = part.strip().partition("=")
        if k == name:
            return v
    return None


def basic_password(header):
    """The password in an Authorization: Basic header, or None. Reader apps send any user name."""
    kind, _, coded = (header or "").partition(" ")
    if kind.lower() != "basic":
        return None
    try:
        return base64.b64decode(coded.strip(), validate=True).decode("utf-8").partition(":")[2]
    except (ValueError, UnicodeDecodeError):
        return None


def lan_address():
    """The address this computer's own network knows it by, or None: with several, the one its traffic leaves from."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 9))  # an address nobody has: nothing is sent, it only picks the way out
            return s.getsockname()[0]
    except OSError:
        return None


class FileOut:
    """A route's answer that is a file on disk rather than JSON."""

    def __init__(self, path, cache=None, download=False):
        self.path, self.cache, self.download = path, cache, download


class BytesOut:
    """A route's answer that is bytes with their own type (a page image, an OPDS feed)."""

    def __init__(self, data, ctype, cache="no-store"):
        self.data, self.ctype, self.cache = data, ctype, cache


class ApiError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


# automatic search settings: (lowest, highest); auto_search is on/off
AUTO_LIMITS = {"auto_search": (0, 0), "auto_every_hours": (1, 168), "auto_batch": (1, 500),
               "auto_daily_downloads": (0, 1000), "min_free_gb": (0, 100000), "rss_every_minutes": (0, 1440),
               "rss_digital_only": (0, 0), "stall_hours": (1, 720), "auto_upgrade": (0, 0),
               "auto_upgrade_batch": (1, 200), "auto_upgrade_daily": (0, 500)}
AUTO_BOOLS = ("auto_search", "rss_digital_only", "auto_upgrade")


class Server(ThreadingHTTPServer):
    # how many connections may wait to be taken. Python's 5 is fewer than a page asks for at once, and Windows refuses the rest
    request_queue_size = 128


def make_server(cfg, airdc, runner, downloads, host="127.0.0.1", port=None, feed=None, library=None,
                catalogue=None, refresh=None, covers=None, cv=None, open_file=None, sources=None,
                filer=None, journal=None, editor=None, backup=None, details=None, explore=None, vpass=None,
                releases=None, importer=None, remover=None, swapper=None, swap_getter=None, allowed_hosts=None, mylar=None, notifier=None,
                lists=None, books=None, drop=None, auto=None, extra=None, connecting=None, bundle_finder=None, variant_count=None, cover_names=None, checker=None, metron_covers=None, page_counter=None,
                access=None):
    if access is None and host not in LOCAL_NAMES:
        raise ValueError("open to the network without a login")
    feed = feed or activity.FEED
    run_id = secrets.token_hex(4)  # changes on every start, so an open page can tell the finder restarted
    health_cache = {"t": 0.0, "v": None}
    health_lock = threading.Lock()
    from addcover import AddCover
    adder = AddCover(filer) if filer is not None else None

    def today():
        return datetime.date.today().isoformat()

    def health(force=False):
        with health_lock:
            if not force and health_cache["v"] and time.monotonic() - health_cache["t"] < 15:
                return health_cache["v"]
        try:
            cat_call("counts")
            cat = "ok"
        except ApiError as e:
            cat = str(e)
        v = {"catalogue": cat, "airdcpp": airdc.status()}
        if sources is not None:
            v["sources"] = sources.statuses()
        with health_lock:
            health_cache.update(t=time.monotonic(), v=v)
        return v

    def mode_of(q):
        m = q.get("mode", "wanted")
        if m not in ("wanted", "all", "upgrade", "variants", "damaged"):
            raise ApiError(400, "mode must be 'wanted', 'all', 'upgrade', 'variants' or 'damaged'")
        if m in ("upgrade", "variants") and library is None or m == "damaged" and checker is None:
            raise ApiError(503, "The library check isn't running")
        return m

    def counted_series():
        """Every series, with what's had and what's out counted from the files on disk."""
        info = cat_call("comics_info")
        for cid, (have, total) in cat_call("held_counts", today(), cfg.annuals_on).items():
            if cid in info:
                info[cid].update(have=have, total=total)
        return info

    def upgrade_series():
        info = counted_series()
        counts = {}
        for i in library.scans():
            counts[i["comic_id"]] = counts.get(i["comic_id"], 0) + 1
        return [dict(info[cid], missing=n, wanted=n) for cid, n in counts.items() if cid in info]

    def upgrade_issues(comic_id):
        return autosearch.upgrade_issues(library.scans(comic_id), cat_call("series_volume", comic_id),
                                         cat_call("series_shape", comic_id))

    def file_page(path, n):
        """One page of a library file as its bytes, or None."""
        from reader import ReadError
        try:
            return books.reader.page(path, n)[0] if books is not None else None
        except ReadError:
            return None

    def variant_fronts(path):
        """The front covers in a variant's file: [(page, name or None)]; [] when it can't be read."""
        from extracovers import fronts
        from reader import ReadError
        try:
            return fronts(books.reader.pages(path)) if books is not None else []
        except ReadError:
            return []

    def variant_series():
        info = counted_series()
        counts = {}
        for i in library.held():
            counts[i["comic_id"]] = counts.get(i["comic_id"], 0) + 1
        return [dict(info[cid], missing=n, wanted=n) for cid, n in counts.items() if cid in info]

    def variant_issues(comic_id):
        """The issues of a series in the library: a variant search looks for covers of these."""
        vol = cat_call("series_volume", comic_id)
        shape = cat_call("series_shape", comic_id)
        return [catalogue_mod._with_shape(
                    dict(issue_id=i["issue_id"], comic_id=i["comic_id"], series=i["series"], number=i["number"],
                         year=i["year"], annual=i["annual"], volume=None if i["annual"] else vol, status="Have"), shape)
                for i in library.held(comic_id)]

    def damaged_files(comic_id=None):
        """The damaged comics, each with whether a copy that isn't damaged is there too, and whether a better copy can be
        searched for: it's an issue's only kind of copy, and not a variant cover."""
        files = checker.damaged(comic_id)
        bad = {f["path"] for f in files}
        for f in files:
            f["spare"] = bool(f["issue_id"]) and not f["variant"] and library is not None and any(
                h["path"] not in bad for h in library.files_for(f["comic_id"], f["issue_id"], f["annual"]))
            f["findable"] = bool(f["issue_id"] and f["number"]) and not f["variant"] and not f["spare"]
        return files

    def damaged_series():
        info = counted_series()
        counts = {}
        for f in damaged_files():
            if f["findable"] and not f["left"]:
                counts[f["comic_id"]] = counts.get(f["comic_id"], 0) + 1
        return [dict(info[cid], missing=n, wanted=n) for cid, n in counts.items() if cid in info]

    def damaged_issues(comic_id):
        keys = {(f["issue_id"], f["annual"]) for f in damaged_files(comic_id) if f["findable"]}
        return [dict(i, status="Damaged") for i in variant_issues(comic_id) if (i["issue_id"], i["annual"]) in keys]

    def issues_for(comic_id, mode):
        if mode == "damaged":
            return damaged_issues(comic_id)
        if mode == "upgrade":
            return upgrade_issues(comic_id)
        if mode == "variants":
            return variant_issues(comic_id)
        return cat_call("missing_issues", comic_id, mode, cfg.annuals_on, today())

    def issue_keys(body, field="status", kind=str, says='status: "Wanted" or "Skipped"'):
        """{issues: [{issue_id, annual}], status} as (issue_id, annual) pairs, or 400. field, kind: what comes with them."""
        bad = ApiError(400, 'Expected {issues: [{issue_id: "<id>", annual: false}], %s}' % says)
        if not isinstance(body, dict) or not isinstance(body.get("issues"), list) or not body["issues"] \
                or not isinstance(body.get(field), kind):
            raise bad
        keys = []
        for i in body["issues"]:
            iid = i.get("issue_id") if isinstance(i, dict) else None
            annual = i.get("annual", False) if isinstance(i, dict) else None
            if not isinstance(iid, str) or not re.fullmatch(r"[\w-]{1,40}", iid) or not isinstance(annual, bool):
                raise bad
            keys.append((iid, 1 if annual else 0))
        return keys

    def cat_call(name, *a):
        if catalogue is None:
            raise ApiError(503, "The catalogue isn't loaded")
        try:
            return getattr(catalogue, name)(*a)
        except CatalogueError as e:
            raise ApiError(503, "Catalogue unreadable: %s" % e)

    def indexed(p):
        """The library index's own spelling of an indexed path, or 404: nothing else is served or opened."""
        found = library.known(p) if library is not None and isinstance(p, str) else None
        if not found or not os.path.isfile(found):
            raise ApiError(404, "That file isn't in the library index")
        return found

    def display_of(body):
        d = body.get("display") if isinstance(body, dict) else None
        if not isinstance(d, dict) or set(d) != {"cards", "list"}:
            raise ApiError(400, "Expected {display: {cards: [...], list: [...]}}")
        for k in ("cards", "list"):
            v = d[k]
            if not isinstance(v, list) or any(f not in FIELDS for f in v) or len(set(v)) != len(v):
                raise ApiError(400, "%s must list each of %s at most once" % (k, ", ".join(FIELDS)))
        return {"cards": list(d["cards"]), "list": list(d["list"])}

    def index_state():
        """Where the pages' counts come from: the index's state, whether it ever finished a pass, and its error."""
        st = library.status() if library is not None else {}
        return {"state": st.get("state"), "indexed": cat_call("library_indexed"), "error": st.get("error")}

    def route_interface(method, path, q, body):
        """The collection pages: library home, gallery, covers, files, ComicVine search and settings."""
        if method == "GET" and path == "/api/shelf":
            page = cat_call("shelf_page", today(), cfg.annuals_on)
            now = json.dumps({"index": library.status()["state"] if library is not None else None, "library": index_state()})
            return BytesOut((page + ", " + now[1:]).encode("utf-8"), "application/json; charset=utf-8")
        m = re.fullmatch(r"/api/series/([^/]+)/gallery", path)
        if method == "GET" and m:
            row = next(iter(cat_call("shelf", today(), cfg.annuals_on, m.group(1))), None)
            if row is None:
                raise ApiError(404, "No such series")
            if page_counter is not None:
                page_counter.first(m.group(1))
            return {"series": row, "issues": cat_call("gallery", m.group(1), today(), cfg.annuals_on),
                    "detail": cat_call("series_detail", m.group(1)), "library": index_state()}
        if method == "GET" and path == "/api/franchises":
            return {"franchises": cat_call("franchise_list"), "error": getattr(catalogue, "franchise_error", None)}
        if method == "GET" and path == "/api/dead-ends":
            return {"issues": cat_call("dead_ends", today(), cfg.annuals_on)}
        def cover_out(p, size):
            """A cover file as the answer, its thumbnail for size "thumb"; 404 without one."""
            if p and size == "thumb":
                p = covers.thumb(p)
            if not p:
                raise ApiError(404, "No cover")
            return FileOut(p, cache=COVER_CACHE)

        m = re.fullmatch(r"/api/cover/issue/([^/]+)/([^/]+)", path)
        if method == "GET" and m:
            size = cover_size(q)
            p = covers.issue(m.group(1), m.group(2), 1 if q.get("annual") in ("1", "true") else 0,
                             "small" if size == "thumb" else size) if covers is not None else None
            return cover_out(p, size)
        if method == "GET" and path == "/api/cover/file":
            size = cover_size(q)
            row = library.row(q.get("key") or "") if library is not None and q.get("key") else None
            more = ()
            if q.get("n") is not None:  # another page of it: a variant's file can hold several covers
                if not re.fullmatch(r"\d{1,3}", q["n"]):
                    raise ApiError(400, "n must be a page number")
                more = (int(q["n"]), lambda: file_page(row["path"], int(q["n"])))
            p = covers.file(row["key"], row["path"], "small" if size == "thumb" else size, *more) \
                if row and covers is not None else None
            return cover_out(p, size)
        m = re.fullmatch(r"/api/series/([^/]+)/issues/cover", path)
        if method == "POST" and m and covers is not None:  # own: show the comic's first page, not ComicVine's picture
            cid, keys, failed = m.group(1), issue_keys(body, "own", bool, "own: true or false"), []
            if body["own"]:
                failed = [k for k in keys if not covers.own(cat_call("cover_file", cid, *k))]
            changed = cat_call("set_own_covers", cid, [k for k in keys if k not in failed], body["own"])
            for k in keys:
                if k not in failed:
                    covers.forget(cid, *k)
            return {"changed": changed, "failed": [k[0] for k in failed]}
        m = re.fullmatch(r"/api/cover/series/([^/]+)", path)
        if method == "GET" and m:
            size = cover_size(q)
            return cover_out(covers.series(m.group(1)) if covers is not None else None, size)
        if method == "POST" and path in ("/api/covers/fetch", "/api/covers/add"):
            return add_cover(path, body if isinstance(body, dict) else {})
        if method == "GET" and path == "/api/cover/metron":
            size = cover_size(q)
            url = metron_covers.url(q.get("issue_id") or "", int(q["n"])) \
                if metron_covers is not None and re.fullmatch(r"[0-9]{1,4}", q.get("n") or "") else None
            return cover_out(covers.metron(url) if covers is not None else None, size)
        if method == "GET" and path == "/api/cv-image":
            p = covers.cv_image(q.get("url")) if covers is not None and q.get("url") else None
            if not p:
                raise ApiError(404, "No image")
            return FileOut(p, cache=COVER_CACHE)
        if method == "GET" and path == "/api/release-image":
            p = covers.release(q.get("url")) if covers is not None and q.get("url") else None
            if not p:
                raise ApiError(404, "No image")
            return FileOut(p, cache=COVER_CACHE)
        if method == "GET" and path == "/api/file":
            return FileOut(indexed(q.get("path")), download=True)
        if method == "POST" and path == "/api/open":
            p = indexed(body.get("path") if isinstance(body, dict) else None)
            try:
                (open_file or desktop.open_file)(p)
            except OSError as e:
                raise ApiError(500, "This computer couldn't open it: %s" % (e.strerror or e))
            return {"ok": True}
        if method == "GET" and path == "/api/cv/search":
            if not comicvine.ready(cv):
                raise ApiError(503, "Searching ComicVine needs a ComicVine key (Settings → Library)")
            name = (q.get("q") or "").strip()
            if len(name) < 2:
                raise ApiError(400, "Type at least 2 letters")
            try:
                found = cv.search_volumes(name)
            except ComicVineBusy as e:
                raise ApiError(503, str(e))
            except ComicVineError as e:
                raise ApiError(502, str(e))
            have = set(cat_call("comics_info"))
            return {"results": [dict(r, in_catalogue=r["volume_id"] in have,
                                     format=trades.volume_format(r))
                                for r in found]}
        if method == "POST" and path == "/api/series/add":
            vid = body.get("volume_id") if isinstance(body, dict) else None
            if not isinstance(vid, str) or not re.fullmatch(r"\d{1,12}", vid):
                raise ApiError(400, "Expected {volume_id: \"<ComicVine volume number>\"}")
            fmt = body.get("format")
            if fmt is not None and fmt not in catalogue_mod.FORMATS:
                raise ApiError(400, "format is one of %s" % ", ".join(catalogue_mod.FORMATS))
            want = body.get("want")
            if want is not None and want not in trades.WANTS:
                raise ApiError(400, "want is one of %s" % ", ".join(trades.WANTS))
            try:
                message = trades.add_from_cv(cv, catalogue, roots(), vid, fmt, feed, want=want, today=today())
                if library is not None:
                    library.wake()
                return {"ok": True, "message": message, "comic_id": vid}
            except trades.AddError as e:
                raise ApiError(e.status, str(e))
        if path == "/api/backups" and method in ("GET", "POST"):
            if backup is None:
                raise ApiError(503, "Backups aren't set up")
            if method == "POST":
                if backup.run_once(force=True) is None:
                    raise ApiError(500, backup.last_error or "The backup didn't run")
            folder = backup.folder_fn()
            n = backups.newest(folder)
            return {"folder": folder, "kept": len(backups._backups(folder)),
                    "newest": {"at": n["at"].isoformat(), "size": n["size"]} if n else None}
        if method == "GET" and path == "/api/settings":
            return {"display": cat_call("settings_get", "display", DISPLAY_DEFAULT), "fields": FIELDS,
                    "library_roots": roots(), "comicvine": comicvine.ready(cv), "comicvine_from": cv_from(),
                    "rules": cat_call("settings_get", "rules", scoring.DEFAULT_RULES), "rule_types": list(scoring.TYPES),
                    "naming": cat_call("settings_get", "naming", naming.DEFAULT_TEMPLATE),
                    "naming_default": naming.DEFAULT_TEMPLATE,
                    "backup_dir": backup.folder_fn() if backup else None,
                    "fetch_details": bool(cat_call("settings_get", "fetch_details", True)),
                    "import_auto": bool(cat_call("settings_get", "import_auto", True)),
                    "dups_auto": bool(cat_call("settings_get", "dups_auto", True)),
                    "start_dashboard": bool(cat_call("settings_get", "start_dashboard", True)),
                    "variant_sources": variant_sources(), "gcd_dump": cat_call("settings_get", "gcd_dump", "") or "",
                    "releases_hidden_publishers": cat_call("settings_get", "releases_hidden_publishers", []),
                    "releases_talkhard": bool(cat_call("settings_get", "releases_talkhard", False)),
                    "metron": bool(cat_call("settings_get", metron.SETTING, "")),
                    "drop_folder": cat_call("settings_get", "drop_folder", "") or "",
                    "languages": languages.chosen(cat_call("settings_get", "languages", None)), "all_languages": list(languages.LANGUAGES),
                    "file_types": filetypes.switches(cat_call("settings_get", "file_types", None)), "pdf_ready": pdf.available(),
                    "franchises_error": getattr(catalogue, "franchise_error", None),
                    **{k: cat_call("settings_get", k, d) for k, d in autosearch.DEFAULTS.items()}}
        if method == "POST" and path == "/api/naming/preview":
            return naming_preview(body.get("template") if isinstance(body, dict) else None)
        if method == "POST" and path == "/api/settings/comicvine":
            return set_cv_key(body)
        if method == "POST" and path == "/api/settings/metron":
            return set_metron(body)
        if method == "POST" and path == "/api/settings":
            out = {}
            if isinstance(body, dict) and "naming" in body:
                try:
                    naming.validate(body["naming"])
                except ValueError as e:
                    raise ApiError(400, str(e))
                cat_call("settings_set", "naming", body["naming"])
                out["naming"] = body["naming"]
            if isinstance(body, dict) and "file_types" in body:
                try:
                    out["file_types"] = filetypes.checked(body["file_types"])
                except ValueError as e:
                    raise ApiError(400, str(e))
                cat_call("settings_set", "file_types", out["file_types"])
            if isinstance(body, dict) and "languages" in body:
                try:
                    out["languages"] = languages.checked(body["languages"])
                except ValueError as e:
                    raise ApiError(400, str(e))
                cat_call("settings_set", "languages", out["languages"])
            for key in ("fetch_details", "import_auto", "dups_auto", "start_dashboard", "releases_talkhard"):
                if isinstance(body, dict) and key in body:
                    if not isinstance(body[key], bool):
                        raise ApiError(400, "%s must be true or false" % key)
                    cat_call("settings_set", key, body[key])
                    out[key] = body[key]
            if isinstance(body, dict) and "backup_dir" in body:
                d = body["backup_dir"]
                if not isinstance(d, str) or not d.strip() or not os.path.isabs(d.strip()) or len(d) > 240:
                    raise ApiError(400, "The backup folder must be a full path, like D:\\Backups\\Bag & Board")
                cat_call("settings_set", "backup_dir", d.strip())
                out["backup_dir"] = d.strip()
            if isinstance(body, dict) and "releases_hidden_publishers" in body:
                v = body["releases_hidden_publishers"]
                if not (isinstance(v, list) and len(v) <= 200 and all(
                        isinstance(p, str) and p.strip() and len(p.strip()) <= 80 for p in v)):
                    raise ApiError(400, "Hidden publishers are a list of up to 200 names, each up to 80 letters")
                kept, seen = [], set()
                for p in v:
                    if p.strip().lower() not in seen:
                        seen.add(p.strip().lower())
                        kept.append(p.strip())
                cat_call("settings_set", "releases_hidden_publishers", kept)
                out["releases_hidden_publishers"] = kept
            if isinstance(body, dict) and "variant_sources" in body:
                v = body["variant_sources"]
                if not (isinstance(v, list) and 0 < len(v) <= 20 and all(
                        isinstance(d, str) and d.strip() and os.path.isabs(d.strip()) and len(d) <= 240 for d in v)):
                    raise ApiError(400, "Collect variants from: up to 20 full folder paths, like Q:\\Comics")
                v = [d.strip() for d in v]
                cat_call("settings_set", "variant_sources", v)
                out["variant_sources"] = v
            if isinstance(body, dict) and "gcd_dump" in body:
                v = body["gcd_dump"].strip() if isinstance(body["gcd_dump"], str) else None
                try:
                    if v != "":
                        gcd.check(v)
                except gcd.GcdError as e:
                    raise ApiError(400, "Grand Comics Database: %s" % e)
                cat_call("settings_set", gcd.SETTING, v)
                if cover_names is not None:
                    cover_names.wake.set()
                out["gcd_dump"] = v
            if isinstance(body, dict) and "drop_folder" in body:
                import drop as drop_mod
                v = body["drop_folder"]
                try:
                    if not isinstance(v, str):
                        raise ValueError("The drop folder must be a full path, or empty for none")
                    v = drop_mod.check_folder(v, roots(), cfg.staging_dir)
                except ValueError as e:
                    raise ApiError(400, str(e))
                cat_call("settings_set", "drop_folder", v)
                out["drop_folder"] = v
                if drop is not None:
                    drop.wake()
            for key, (lo, hi) in AUTO_LIMITS.items():
                if isinstance(body, dict) and key in body:
                    v = body[key]
                    if key in AUTO_BOOLS:
                        if not isinstance(v, bool):
                            raise ApiError(400, "%s must be true or false" % key)
                    elif isinstance(v, bool) or not isinstance(v, (int, float)) or not lo <= v <= hi or (
                            key != "min_free_gb" and v != int(v)):
                        raise ApiError(400, "%s must be a %s from %g to %g" % (
                            key, "number" if key == "min_free_gb" else "whole number", lo, hi))
                    else:
                        v = v if key == "min_free_gb" else int(v)
                    cat_call("settings_set", key, v)
                    out[key] = v
            if isinstance(body, dict) and "rules" in body:
                try:
                    rules = scoring.validate(body["rules"])
                except ValueError as e:
                    raise ApiError(400, str(e))
                cat_call("settings_set", "rules", rules)
                out["rules"] = rules
            if not out or "display" in body:
                d = display_of(body)
                cat_call("settings_set", "display", d)
                out["display"] = d
            return out
        return route_sources(method, path, body)

    def variant_sources():
        return variant_collect.folders(cat_call("settings_get", "variant_sources", None), roots(), VARIANT_SOURCES_DEFAULT)

    def roots():
        return list(library.roots_now()) if library is not None else list(getattr(cfg, "library_roots", ()))

    folders = UnmatchedFolders(library, catalogue, editor, cv, roots, feed) \
        if library is not None and catalogue is not None else None
    if folders is not None and importer is not None:
        folders.importer = importer

    def route_folders(method, path, q, body):
        """The Unmatched files page's folders: plans, ComicVine's volumes, and applying one plan."""
        if folders is None:
            raise ApiError(503, "The catalogue isn't loaded")
        if method == "GET" and path == "/api/library/folders":
            return folders.folders()
        if method == "GET" and path in ("/api/library/folders/plan", "/api/library/folders/cv"):
            folder = q.get("path")
            if not isinstance(folder, str) or not folder.strip():
                raise ApiError(400, "Expected ?path=<folder>")
            try:
                if path.endswith("/plan"):
                    return folders.plan(folder, q.get("comic_id") or "")
                name = q.get("name")
                return folders.cv(folder, name if isinstance(name, str) else None)
            except ComicVineBusy as e:
                raise ApiError(503, str(e))
            except ComicVineError as e:
                raise ApiError(502, str(e))
            except RuntimeError as e:
                raise ApiError(503, str(e))
            except LookupError as e:
                raise ApiError(404, str(e))
            except ValueError as e:
                raise ApiError(400, str(e))
        if method == "POST" and path == "/api/library/folders/apply":
            try:
                return folders.apply(body if isinstance(body, dict) else {})
            except ApplyError as e:
                raise ApiError(e.status, e.message)
        return None

    def naming_preview(template):
        """A real file in the library and the name the template would give it."""
        try:
            naming.validate(template)
        except ValueError as e:
            raise ApiError(400, str(e))
        row = library.sample_file() if library is not None else None
        if row is None:
            return {"old": None, "new": None}
        info = cat_call("filing_info", row["comic_id"], row["issue_id"], row["annual"])
        if info is None:
            return {"old": None, "new": None}
        values = dict(series=info["series"], number=info["number"], year=info["year"], cover_date=info["cover_date"],
                      tags=row.get("tags") or [], group=row.get("grp"), height=row.get("height"), source="",
                      size=row.get("size"))
        name = os.path.basename(row["path"])
        return {"old": name, "new": naming.render(template, values, os.path.splitext(name)[1])}

    def cv_from():
        """Where the ComicVine key in use comes from: "settings" (typed here), "app" (config.ini) or ""."""
        if cat_call("settings_get", "comicvine_key", ""):
            return "settings"
        return getattr(cfg, "comicvine_from", "") if getattr(cfg, "comicvine_key", "") else ""

    def set_cv_key(body):
        """Settings → Library: a key typed here is kept in the catalogue (like the source logins), wins over
        config.ini's and is used at once. "" clears it (config.ini's applies again); {"set": true} keeps it.
        The key itself never comes back out."""
        if not isinstance(body, dict) or "key" not in body:
            raise ApiError(400, "Expected {key: \"<ComicVine API key>\"}")
        v = body["key"]
        if v != {"set": True}:
            if not isinstance(v, str):
                raise ApiError(400, "The ComicVine key must be text")
            v = v.strip()
            if v and not comicvine.KEY.fullmatch(v):
                raise ApiError(400, "A ComicVine key is 40 letters a–f and digits")
            cat_call("settings_set", "comicvine_key", v)
            key = v or getattr(cfg, "comicvine_key", "")
            if cv is not None:
                cv.api_key = key
            feed.add("catalogue", "ComicVine key %s" % ("saved" if v else "cleared"))
            with health_lock:
                health_cache["v"] = None
        return {"comicvine": comicvine.ready(cv), "comicvine_from": cv_from()}

    def set_metron(body):
        """Settings → Connections: Metron's API token, tried before it's kept. "" clears it. It never comes back out."""
        v = body.get("token") if isinstance(body, dict) else None
        if not isinstance(v, str):
            raise ApiError(400, "Expected {token: \"<Metron API token>\"}")
        v = v.strip()
        if v and not metron.TOKEN.fullmatch(v):
            raise ApiError(400, "That isn't a Metron token")
        if v and metron_covers is not None:
            try:
                metron_covers.client.check(v)
            except metron.Refused:
                raise ApiError(400, "Metron refused that token") from None
            except metron.MetronError as e:
                raise ApiError(502, "%s, so the token wasn't saved" % e) from None
        cat_call("settings_set", metron.SETTING, v)
        feed.add("catalogue", "Metron token %s" % ("saved" if v else "cleared"))
        return {"metron": bool(v)}

    def add_cover(path, b):
        """A picture found for one of an issue's covers: got from its address to look at, or saved as a variant."""
        from filing import FilingError
        if adder is None:
            raise ApiError(503, "Filing isn't set up")
        try:
            if path == "/api/covers/fetch":
                data, ext = adder.fetch(b.get("url"))
                return {"data": base64.b64encode(data).decode("ascii"), "type": PICTURE_TYPES[ext]}
            if not all(isinstance(b.get(k), str) and b[k] for k in ("comic_id", "issue_id", "data")):
                raise ApiError(400, "Expected {comic_id, issue_id, annual, name, data}")
            return adder.save(b["comic_id"], b["issue_id"], b.get("annual") is True, b.get("name"), base64.b64decode(b["data"], validate=True))
        except (ValueError, FilingError) as e:
            raise ApiError(400, "That picture didn't arrive whole" if isinstance(e, binascii.Error) else str(e))

    def held_covers(cid, iid, annual):
        """[(key, name)] of every variant cover the library has of an issue."""
        held = []
        for f in library.variants(cid):
            if f["issue_id"] == iid and bool(f["annual"]) == annual:
                inside = variant_fronts(f["path"])
                held += [("%s#%d" % (f["key"], n), t) for n, t in inside] if len(inside) > 1 else [(f["key"], f["label"])]
        return held

    def cover_sign(p):
        """What a cached cover is compared by (lookalike), from its small copy; None without one."""
        p = covers.thumb(p) if p and covers is not None else None
        try:
            with open(p or "", "rb") as f:
                return lookalike.sign(f.read())
        except OSError:
            return None

    def metron_sign(iid, n):
        url = metron_covers.url(iid, n) if metron_covers is not None else None
        return cover_sign(covers.metron(url)) if url and covers is not None else None

    def held_signs(cid, iid, annual, main=False):
        """[(name, signature)] of the covers the library has of an issue; main: the issue's own cover too."""
        out = []
        for f in library.variants(cid) if covers is not None else ():
            if f["issue_id"] == iid and bool(f["annual"]) == annual:
                inside = variant_fronts(f["path"])
                for n, t in inside if len(inside) > 1 else [(None, f["label"])]:
                    more = () if n is None else (n, lambda p=f["path"], n=n: file_page(p, n))
                    out.append((t or f["label"], cover_sign(covers.file(f["key"], f["path"], "small", *more))))
        if main and covers is not None:
            out.append(("Main cover", cover_sign(covers.issue(cid, iid, 1 if annual else 0, "small"))))
        return out

    def route_filing(method, path, q, body):
        """The library tools, the undo journal and Retry filing."""
        def needs_filer():
            if filer is None:
                raise ApiError(503, "Filing isn't set up")

        def key_of(b):
            k = b.get("key") if isinstance(b, dict) else None
            if not isinstance(k, str) or not k:
                raise ApiError(400, "Expected {key: \"<library file key>\"}")
            return k
        if method == "GET" and path == "/api/rename":
            needs_filer()
            return {"items": filer.rename_preview(q.get("comic_id") or None)}
        if method == "POST" and path == "/api/rename":
            needs_filer()
            keys = body.get("keys") if isinstance(body, dict) else None
            if not isinstance(keys, list) or not all(isinstance(k, str) for k in keys):
                raise ApiError(400, "Expected {keys: [\"<library file key>\", ...]}")
            return filer.rename_apply(keys)
        if path == "/api/variants/collect" and method in ("GET", "POST"):
            needs_filer()
            if library is None or catalogue is None:
                raise ApiError(503, "The library isn't set up")
            if method == "POST":
                keys = body.get("keys") if isinstance(body, dict) else None
                if not isinstance(keys, list) or not keys or not all(isinstance(k, str) for k in keys):
                    raise ApiError(400, "Expected {keys: [\"<file key>\", ...]}")
            found = variant_collect.find(variant_sources(), catalogue, library)
            if method == "GET":
                if variant_count is not None:
                    variant_count.saw(len(found["matched"]))
                return found
            want = set(keys)
            out = filer.collect_variants([m for m in found["matched"] if m["key"] in want])
            # ticked in the preview but not found now: moved, renamed or gone since
            still = {m["key"] for m in found["matched"]}
            out["skipped"] = list(out["skipped"]) + [dict(path=k, reason="no longer there") for k in keys
                                                     if k not in still]
            if variant_count is not None:
                variant_count.saw(len(found["matched"]) - len(want & still))
            library.wake()
            return out
        if method == "POST" and path == "/api/duplicates/identical":
            needs_filer()
            return filer.resolve_identical()
        if method == "POST" and path in ("/api/duplicates/keep", "/api/variants/move"):
            needs_filer()
            k = key_of(body)
            try:
                return (filer.keep_duplicate if path == "/api/duplicates/keep" else filer.move_variant)(k)
            except ValueError as e:
                raise ApiError(404, str(e))
            except OSError as e:
                raise ApiError(500, str(e))
        m = re.fullmatch(r"/api/series/([^/]+)/remove", path)
        if m and method in ("GET", "POST"):
            if remover is None:
                raise ApiError(503, "Removing series isn't set up")
            import remover as remover_mod
            try:
                if method == "GET":
                    return remover.preview(m.group(1))
                return remover.remove(m.group(1), isinstance(body, dict) and body.get("delete_files") is True)
            except KeyError:
                raise ApiError(404, "No such series")
            except remover_mod.RemoveRefused as e:
                raise ApiError(409, str(e))
            except CatalogueError as e:
                raise ApiError(503, "Catalogue unreadable: %s" % e)
        m = re.fullmatch(r"/api/series/([^/]+)/swap/get", path)
        if m and method == "POST":  # search for the trade or the single issues a replacement is waiting for
            if swap_getter is None:
                raise ApiError(503, "Replacing isn't set up")
            import swap as swap_mod
            b = body if isinstance(body, dict) else {}
            book, picked = b.get("book"), b.get("picked", {})
            if type(book) is not int or not isinstance(picked, dict) or not all(isinstance(v, str) and re.fullmatch(r"\d{1,12}", v) for v in picked.values()):
                raise ApiError(400, "Expected {book: <number>, picked: {...}}")
            need_source()
            try:
                return swap_getter.get(m.group(1), book, picked)
            except KeyError:
                raise ApiError(404, "No such series")
            except swap_mod.SwapRefused as e:
                raise ApiError(409, str(e))
            except CatalogueError as e:
                raise ApiError(503, "Catalogue unreadable: %s" % e)
        m = re.fullmatch(r"/api/series/([^/]+)/swap", path)
        if m and method in ("GET", "POST"):  # single issues for the trade that holds them, or a trade for its issues
            if swapper is None:
                raise ApiError(503, "Replacing isn't set up")
            import swap as swap_mod
            try:
                if method == "GET":
                    return swapper.plan(m.group(1))
                keys = body.get("keys") if isinstance(body, dict) else None
                if not isinstance(keys, list) or not all(isinstance(k, str) for k in keys):
                    raise ApiError(400, "keys must be a list of files")
                return swapper.run(m.group(1), keys)
            except KeyError:
                raise ApiError(404, "No such series")
            except swap_mod.SwapRefused as e:
                raise ApiError(409, str(e))
            except CatalogueError as e:
                raise ApiError(503, "Catalogue unreadable: %s" % e)
        m = re.fullmatch(r"/api/franchises/([^/]+)", path)
        if method == "POST" and m:
            if editor is None:
                raise ApiError(503, "Editing isn't set up")
            try:
                return editor.edit_franchise(m.group(1), body)
            except EditError as e:
                raise ApiError(e.status, str(e))
            except CatalogueError as e:
                raise ApiError(503, "Catalogue unreadable: %s" % e)
        m = re.fullmatch(r"/api/series/([^/]+)/(issues/status|edit|franchises)", path)
        if method == "POST" and m:
            if editor is None:
                raise ApiError(503, "Editing isn't set up")
            cid = m.group(1)
            try:
                if m.group(2) == "edit":
                    if not isinstance(body, dict):
                        raise ApiError(400, "Expected {paused, skip_annuals} or {name, year, publisher, location}")
                    return editor.set_series(cid, body)
                if m.group(2) == "franchises":
                    return editor.set_franchises(cid, body)
                return editor.set_issues(cid, issue_keys(body), body["status"])
            except EditError as e:
                raise ApiError(e.status, str(e))
            except CatalogueError as e:
                raise ApiError(503, "Catalogue unreadable: %s" % e)
        if method == "GET" and path == "/api/journal":
            if journal is None:
                raise ApiError(503, "The journal isn't set up")
            return {"batches": journal.batches()}
        m = re.fullmatch(r"/api/journal/([0-9a-f]{1,32})/undo", path)
        if method == "POST" and m:
            if filer is None:
                raise ApiError(503, "Filing isn't set up")
            try:
                return {"problems": filer.undo(m.group(1))}
            except KeyError:
                raise ApiError(404, "No such entry in the history")
            except journal_mod.UndoRefused as e:
                raise ApiError(409, str(e))
            except ValueError as e:
                raise ApiError(409, "That was %s" % e)
        m = re.fullmatch(r"/api/issue/([\w-]{1,40})/more", path)
        if m and method == "GET":  # an issue's price, order cutoff and reprints, from Metron
            cid = cat_call("comic_for_issue", m.group(1))
            if not cid:
                raise ApiError(404, "No such issue")
            return metron_covers.facts(cid, m.group(1)) if metron_covers is not None else {"on": False, "facts": None, "error": None}
        m = re.fullmatch(r"/api/issue/([\w-]{1,40})/details(/fetch)?", path)
        if m and method == "GET" and not m.group(2):
            raw = cat_call("cv_issue_cached", m.group(1))
            if raw is None:
                return {"fetched": False, "comicvine": details is not None}
            return dict(issue_info.shape(raw), fetched=True, comicvine=details is not None)
        if m and method == "POST" and m.group(2):
            if details is None:
                raise ApiError(503, "ComicVine details aren't set up")
            return {"queued": details.queue([m.group(1)], "filing")}
        if path == "/api/metadata" and method == "GET":
            if details is None:
                raise ApiError(503, "ComicVine details aren't set up")
            return details.status()
        if method == "POST" and path == "/api/filing/retry":
            iid = body.get("issue_id") if isinstance(body, dict) else None
            # a variant cover's row is its own staging folder: <issue id>.v<8 hex>
            if not isinstance(iid, str) or not re.fullmatch(r"[\w-]{1,40}(\.v[0-9a-f]{8})?", iid):
                raise ApiError(400, "Expected {issue_id: \"<issue id>\"}")
            if not downloads.retry(iid):
                raise ApiError(404, "Nothing held in staging for that issue")
            return {"ok": True}
        return None

    def sources_answer():
        return dict(source_set.public(sources.settings()), statuses=sources.statuses(),
                    indexers=sources.indexer_statuses(),
                    torrent_indexers=sources.indexer_statuses("torrents"), soulseek_now=sources.soulseek_info())

    def route_explore(method, path, q, body):
        """Explore: look up creators, characters, teams and story arcs from ComicVine's data kept in the database."""
        if not path.startswith("/api/explore/"):
            return None
        if explore is None:
            raise ApiError(503, "Explore isn't set up")

        def say(e):  # failure text with the ComicVine key taken out, whatever raised it
            text = str(e) if isinstance(e, ComicVineError) else "%s: %s" % (type(e).__name__, e)
            redact = getattr(cv, "_redact", None)
            return redact(text) if redact else text

        def need_key():
            if not comicvine.ready(cv):
                raise ApiError(503, "Fetching from ComicVine needs a ComicVine key (Settings → Library)")

        def post_dict():
            if not isinstance(body, dict):
                raise ApiError(400, "Expected a JSON object")
            return body

        def entity_ref(kind, entity_id):
            if kind not in explore_mod.KINDS:
                raise ApiError(400, "kind is one of %s" % ", ".join(explore_mod.KINDS))
            if not re.fullmatch(r"[0-9]{1,12}", entity_id):
                raise ApiError(400, "Not a ComicVine id")

        if method == "GET" and path == "/api/explore/search":
            kind, name = q.get("kind") or "", (q.get("q") or "").strip()
            if kind not in explore_mod.SEARCH_KINDS:
                raise ApiError(400, "kind is one of %s" % ", ".join(explore_mod.SEARCH_KINDS))
            if len(name) < 2:
                raise ApiError(400, "Type at least 2 letters")
            return {"results": explore.cvdb.search_names(name, kind)}
        if method == "POST" and path == "/api/explore/search-cv":
            body = post_dict()
            name, kind = body.get("q"), body.get("kind")
            if not comicvine.ready(cv):
                raise ApiError(503, "Searching ComicVine needs a ComicVine key (Settings → Library)")
            if not isinstance(name, str) or len(name.strip()) < 2:
                raise ApiError(400, "Type at least 2 letters")
            if kind is not None and kind not in explore_mod.SEARCH_KINDS:
                raise ApiError(400, "kind is one of %s" % ", ".join(explore_mod.SEARCH_KINDS))
            try:
                return {"results": explore.search_cv(name.strip(), kind)}
            except ComicVineBusy as e:
                raise ApiError(503, say(e))
            except Exception as e:  # noqa: BLE001 - answered as a bad gateway, with the key redacted
                raise ApiError(502, say(e))
        m = re.fullmatch(r"/api/explore/entity/([^/]+)/([^/]+)(/fetch|/stubs)?", path)
        if m:
            kind, entity_id, action = m.groups()
            if kind == "arc" and action == "/stubs":  # an arc's missing members get details like an entity's
                if not re.fullmatch(r"[0-9]{1,12}", entity_id):
                    raise ApiError(400, "Not a ComicVine id")
            else:
                entity_ref(kind, entity_id)
            if method == "GET" and not action:
                v = explore.entity_view(kind, entity_id)
                if v is None:
                    raise ApiError(404, "ComicVine entity not known here yet")
                return v
            if method == "POST" and action:
                post_dict()
                need_key()
                return {"job": (explore.fetch_entity if action == "/fetch" else explore.fetch_stubs)(kind, entity_id)}
        m = re.fullmatch(r"/api/explore/arc/([^/]+)/(keep|want)", path)
        if m and method == "POST":
            if not re.fullmatch(r"[0-9]{1,12}", m.group(1)):
                raise ApiError(400, "Not a ComicVine id")
            post_dict()
            if m.group(2) == "keep":
                if lists is None:
                    raise ApiError(503, "Reading lists aren't set up")
                from reading_lists import ListError
                try:
                    return {"list_id": lists.keep_arc(m.group(1))}
                except ListError as e:
                    raise ApiError(e.status, str(e))
            if editor is None:
                raise ApiError(503, "Editing isn't set up")

            return {"job": explore.want_arc(m.group(1), *wanting())}
        m = re.fullmatch(r"/api/explore/arc/([^/]+)(/fetch)?", path)
        if m:
            if not re.fullmatch(r"[0-9]{1,12}", m.group(1)):
                raise ApiError(400, "Not a ComicVine id")
            if method == "GET" and not m.group(2):
                v = explore.arc_view(m.group(1))
                if v is None:
                    raise ApiError(404, "ComicVine story arc not known here yet")
                return v
            if method == "POST" and m.group(2):
                post_dict()
                need_key()
                return {"job": explore.fetch_arc(m.group(1))}
        if method == "GET" and path == "/api/explore/firsts":
            kind = q.get("kind") or None
            if kind is not None and kind not in explore_mod.SEARCH_KINDS:
                raise ApiError(400, "kind is one of %s" % ", ".join(explore_mod.SEARCH_KINDS))
            return {"firsts": explore.cvdb.firsts(kind)}
        m = re.fullmatch(r"/api/explore/series/([^/]+)", path)
        if method == "GET" and m:
            return explore.cvdb.series_tags(m.group(1))
        m = re.fullmatch(r"/api/explore/series/([^/]+)/fetch", path)
        if method == "POST" and m:
            if not re.fullmatch(r"[0-9]{1,12}", m.group(1)):
                raise ApiError(400, "Not a ComicVine id")
            post_dict()
            need_key()
            return {"job": explore.fetch_series(m.group(1))}
        if method == "POST" and path == "/api/explore/firsts/fill":
            post_dict()
            need_key()
            return {"job": explore.fill_firsts()}
        if method == "GET" and path == "/api/explore/status":
            return {"budgets": cv.budgets() if hasattr(cv, "budgets") else None,
                    "volume_pass": vpass.status() if vpass is not None else None,
                    "details": details.status() if details is not None else None,
                    "firsts": explore.firsts_status()}
        if method == "POST" and path == "/api/explore/volume-pass":
            run = post_dict().get("run")
            if vpass is None:
                raise ApiError(503, "The volume pass isn't set up")
            if not isinstance(run, bool):
                raise ApiError(400, "Expected {run: true|false}")
            if run:
                need_key()
            vpass.set_running(run)
            return vpass.status()
        return None

    def route_sources(method, path, body):
        """Settings for DC, Easynews, usenet, GetComics, torrents and Soulseek: logins and keys go in, and only {set: true/false} comes out."""
        if not (path == "/api/settings/sources" or path.startswith("/api/sources/")):
            return None
        if sources is None:
            raise ApiError(503, "Sources aren't set up")
        if method == "GET" and path == "/api/settings/sources":
            return sources_answer()
        if method == "POST" and path == "/api/settings/sources":
            try:
                new = source_set.apply(sources.settings(), body)
            except ValueError as e:
                raise ApiError(400, str(e))
            cat_call("settings_set", "sources", new)
            sources.reload()
            with health_lock:
                health_cache["v"] = None
            feed.add("search", "Source settings saved: %s on" % (
                ", ".join(source_set.LABELS[n] for n in source_set.NAMES if new[n]["enabled"]) or "nothing"))
            return sources_answer()
        if method == "POST" and path == "/api/sources/soulseek/unblock":
            src, user = sources.get("soulseek"), body.get("user") if isinstance(body, dict) else None
            if not isinstance(user, str) or not hasattr(src, "unblock"):
                raise ApiError(400, "user must be a name")
            if not src.unblock(user):
                raise ApiError(404, "%s isn't blocked" % user)
            return {"soulseek_now": sources.soulseek_info()}
        m = re.fullmatch(r"/api/sources/([^/]+)/test", path)
        if method == "POST" and m:
            if m.group(1) not in source_set.NAMES:
                raise ApiError(404, "No source called %s" % m.group(1))
            return sources.test(m.group(1))
        return None

    def route_releases(method, path, q, body):
        """The Releases page: one week of the catalogue's issues and ComicVine's new ones."""
        if path not in ("/api/releases", "/api/releases/refresh", "/api/releases/coming"):
            return None
        if releases is None:
            raise ApiError(503, "Releases aren't set up")
        if path == "/api/releases/coming":
            return releases.coming() if method == "GET" else None
        import releases as releases_mod
        try:
            mon = releases_mod.week_of(q.get("week") or today())
        except (TypeError, ValueError):
            raise ApiError(400, "week must be a date like 2026-12-21")
        if method == "GET" and path == "/api/releases":
            if comicvine.ready(cv) and releases.stale(mon):
                releases.start_fetch(mon, "releases")
            return releases.view(mon)
        if method == "POST" and path == "/api/releases/refresh":
            if not comicvine.ready(cv):
                raise ApiError(409, "Add a ComicVine key in Settings first")
            return {"started": releases.start_fetch(mon, "user")}
        return None

    def route_import(method, path, q, body):
        """Import: the background guesser's state, Import all sure, and Import from... another folder."""
        if path != "/api/import" and not path.startswith("/api/import/"):
            return None
        if importer is None:
            raise ApiError(503, "Import isn't set up")
        from importer import ImportError_
        b = body if isinstance(body, dict) else {}
        try:
            if method == "GET" and path == "/api/import":
                return importer.status()
            if method == "POST" and path == "/api/import/sure":
                return importer.import_sure(bool(b.get("want_missing")))
            if path == "/api/import/scan":
                where = b.get("path") if method == "POST" else q.get("path")
                if not isinstance(where, str) or not where.strip():
                    raise ApiError(400, "Expected a folder path")
                return importer.scan(where) if method == "POST" else importer.scan_result(where)
            if method == "POST" and path == "/api/import/copy":
                folder, vid, fmt = b.get("folder"), b.get("volume_id"), b.get("format")
                if not isinstance(folder, str) or not folder or not isinstance(vid, str) or not vid:
                    raise ApiError(400, "Expected {folder, volume_id}")
                if fmt is not None and fmt not in catalogue_mod.FORMATS:
                    raise ApiError(400, "format is one of %s" % ", ".join(catalogue_mod.FORMATS))
                return importer.copy_in(folder, vid, fmt, bool(b.get("want_missing")))
            if method == "POST" and path == "/api/import/originals":
                if not isinstance(b.get("batch"), str) or not b["batch"]:
                    raise ApiError(400, "Expected {batch}")
                return importer.originals(b["batch"])
        except ImportError_ as e:
            raise ApiError(e.status, e.message)
        return None

    def route_mylar(method, path, body):
        """Import from Mylar: the folder it's probably in, and the one-button import itself."""
        if path != "/api/mylar-import":
            return None
        if mylar is None:
            raise ApiError(503, "Import from Mylar isn't set up")
        if method == "GET":
            return mylar.suggested()
        if method != "POST":
            return None
        import mylar_import
        folder = body.get("folder") if isinstance(body, dict) else None
        if not isinstance(folder, str) or not folder.strip():
            raise ApiError(400, "Expected {folder: \"<Mylar's data folder>\"}")
        try:
            out = mylar.run(folder)
        except mylar_import.MylarImportError as e:
            raise ApiError(400, str(e))
        with health_lock:
            health_cache["v"] = None  # a ComicVine key or sources may have come in
        return out

    def route_notify(method, path, body):
        """Notifications: their settings (secrets never come back out) and Send test."""
        import notify
        if path == "/api/settings/notifications":
            if method == "GET":
                return notify.public(cat_call("settings_get", "notifications", {}))
            if method == "POST":
                try:
                    new = notify.apply(cat_call("settings_get", "notifications", {}), body)
                except ValueError as e:
                    raise ApiError(400, str(e))
                cat_call("settings_set", "notifications", new)
                on = [notify.PROVIDERS[n][0] for n, p in new["providers"].items() if p["enabled"]]
                feed.add("notify", "Notification settings saved: %s" % (", ".join(on) or "none on"))
                return notify.public(new)
            return None
        m = re.fullmatch(r"/api/notifications/([a-z]+)/test", path)
        if m and method == "POST":
            if notifier is None:
                raise ApiError(503, "Notifications aren't set up")
            try:
                return notifier.test(m.group(1))
            except notify.NotifyError as e:
                raise ApiError(400, str(e))
        return None

    def wanting():
        """What Want missing needs: add a series (its issues Skipped), and make issues Wanted."""
        if editor is None:
            raise ApiError(503, "Editing isn't set up")

        def add_series(vid):
            out = trades.add_from_cv(cv, catalogue, roots(), vid, None, feed, issue_status="Skipped")
            if library is not None:
                library.wake()
            return out
        return add_series, lambda cid, keys: editor.set_issues(cid, keys, "Wanted")["changed"]

    def route_orders(method, path, q, b):
        """Reading orders from elsewhere: Metron's lists, and .cbl files the person picks."""
        import orders
        if path == "/api/lists/cbl":
            if method != "POST":
                return None
            got = lists.bring_in(orders.parse_cbl(b.get("text")))
            feed.add("catalogue", "New reading list: %s" % lists.view(got["list_id"])["list"]["name"])
            return got
        client = metron_covers.client if metron_covers is not None else None
        if client is None or explore is None or not client.token_fn():
            raise ApiError(503, "Metron's reading lists need your Metron token (Settings → Connections)")
        if method == "GET":
            name = (q.get("name") or "").strip()
            if not 2 <= len(name) <= 100:
                raise ApiError(400, "Type at least 2 letters")
            try:
                return {"results": client.lists(name)}
            except metron.MetronError as e:
                raise ApiError(502, str(e))
        lid = b.get("id")
        if type(lid) is not int or not 0 < lid < 10 ** 9:
            raise ApiError(400, "Expected {id}")

        def work():
            got = lists.bring_in(client.reading_list(lid))
            feed.add("catalogue", "New reading list: %s" % lists.view(got["list_id"])["list"]["name"])
            return got
        return {"job": explore.bring("Metron list %d" % lid, work)}

    def route_lists(method, path, q, body):
        """Reading lists: hand-made lists of catalogue issues, kept story arcs, and franchises' lists."""
        from reading_lists import ListError
        if not path.startswith("/api/lists"):
            return None
        if lists is None:
            raise ApiError(503, "Reading lists aren't set up")
        b = body if isinstance(body, dict) else {}
        try:
            if path == "/api/lists":
                if method == "GET":
                    return {"lists": lists.lists()}
                if method == "POST":
                    if "franchise_id" in b:  # the list that follows it, made once
                        return {"list_id": lists.keep_franchise(b["franchise_id"])}
                    lid = lists.create(b.get("name"), b.get("smart"))
                    feed.add("catalogue", "New reading list: %s" % lists.view(lid)["list"]["name"])
                    return {"list_id": lid}
            if method == "POST" and path == "/api/lists/look":  # what rules would pick
                return lists.look(b.get("smart"))
            m = re.fullmatch(r"/api/lists/([0-9]{1,9})/rules", path)
            if m and method == "POST":
                lists.set_rules(int(m.group(1)), b.get("smart"))
                return {"ok": True}
            if path in ("/api/lists/metron", "/api/lists/cbl"):
                return route_orders(method, path, q, b)
            m = re.fullmatch(r"/api/lists/([0-9]{1,9})/want", path)
            if m and method == "POST":
                lid = int(m.group(1))
                lists.view(lid)
                if explore is None:
                    raise ApiError(503, "Exploring ComicVine isn't set up")
                return {"job": explore.want_list(lid, lambda: lists.view(lid)["items"], *wanting())}
            if method == "GET" and path == "/api/lists/names":  # for the + List menu
                return {"lists": lists.names()}
            m = re.fullmatch(r"/api/lists/(holding|next)/([0-9A-Za-z_-]{1,40})", path)
            if m and method == "GET":
                return {"lists": lists.holding(m.group(2))} if m.group(1) == "holding" else \
                    {"next": lists.next_after(m.group(2))}
            m = re.fullmatch(r"/api/lists/([0-9]{1,9})(/items|/remove|/move|/delete)?", path)
            if m:
                lid, action = int(m.group(1)), m.group(2)
                if method == "GET" and not action:
                    v = lists.view(lid)
                    if books is not None:  # for its Read buttons
                        books.shelf.to_read(v["items"])
                    return v
                if method != "POST":
                    return None
                if not action:
                    lists.rename(lid, b.get("name"))
                    return lists.view(lid)
                if action == "/items":
                    return {"added": lists.add(lid, b.get("issue_ids"))}
                if action == "/remove":
                    lists.remove(lid, b.get("issue_id"))
                elif action == "/move":
                    lists.move(lid, b.get("issue_id"), b.get("to"))
                else:
                    name = lists.view(lid)["list"]["name"]
                    lists.delete(lid)
                    feed.add("catalogue", "Deleted the reading list %s" % name)
                return {"ok": True}
        except ListError as e:
            raise ApiError(e.status, str(e))
        return None

    def route_books(method, path, q, body):
        """The web reader (/api/read/...) and the OPDS feed for tablet apps (/opds...)."""
        if not path.startswith(("/api/read/", "/opds")):
            return None
        if books is None:
            raise ApiError(503, "The reader isn't set up")
        import opds
        from reader import ReadError
        b = body if isinstance(body, dict) else {}

        def page_no(v):
            try:
                return int(v)
            except (TypeError, ValueError):
                raise ApiError(400, "n must be a page number") from None

        def page_q():
            return max(1, page_no(q.get("page") or 1))

        def pile():
            import pile as pile_mod
            return pile_mod.Pile(books.state.db_path, books.state.clock)

        def one_issue(x):
            if not isinstance(x, dict) or not isinstance(x.get("comic_id"), str) or not isinstance(x.get("issue_id"), str):
                raise ApiError(400, "Expected {comic_id, issue_id, annual}")
            return x["comic_id"], x["issue_id"], bool(x.get("annual"))
        try:
            if path == "/api/read/bundle":  # a file holding several issues: the range it covers
                key = q.get("key") if method == "GET" else b.get("key")
                book = books.book(key)
                if method == "GET":
                    import bundles
                    p = books.path(key)
                    return {"key": key, "label": book["label"], "spec": cat_call("bundle_of", key),
                            "suggest": bundles.suggest(os.path.basename(p), books.reader.pages(p))}
                if method == "POST":
                    if not isinstance(b.get("spec"), str):
                        raise ApiError(400, "spec must be a range like 1-4")
                    try:
                        return cat_call("set_bundle", key, b["spec"])
                    except ValueError as e:
                        raise ApiError(400, str(e)) from None
                    except KeyError:
                        raise ApiError(404, "That file isn't matched to an issue") from None
            if method == "GET" and path == "/api/read/book":
                got = books.book(q.get("key"), q.get("issue"))
                mine = (got["comic_id"], got["issue_id"], bool(got["annual"]))
                got["way"] = (cat_call("settings_get", "reader_ways", None) or {}).get(got["comic_id"], "ltr")
                got["next_pile"] = next((x for x in pile().items(books.shelf) if (x["comic_id"], x["issue_id"], x["annual"]) != mine), None)
                return got
            if method == "POST" and path == "/api/read/way":  # which way a series is read: only the unusual ones are kept
                if not isinstance(b.get("comic_id"), str) or b.get("way") not in ("ltr", "rtl", "scroll"):
                    raise ApiError(400, "Expected {comic_id, way: ltr|rtl|scroll}")
                ways = {k: v for k, v in (cat_call("settings_get", "reader_ways", None) or {}).items() if k != b["comic_id"]}
                if b["way"] != "ltr":
                    ways[b["comic_id"]] = b["way"]
                cat_call("settings_set", "reader_ways", ways)
                return {"ok": True}
            if path == "/api/read/pile":  # what the person put aside to read next
                if method == "POST":
                    if not isinstance(b.get("issues"), list):
                        raise ApiError(400, "Expected {issues: [...]}")
                    return {"added": pile().add([one_issue(x) for x in b["issues"]])}
                return {"pile": pile().items(books.shelf)}
            if method == "POST" and path in ("/api/read/pile/remove", "/api/read/pile/top"):
                if not (pile().remove if path.endswith("remove") else pile().top)(*one_issue(b)):
                    raise ApiError(404, "That isn't on the pile any more")
                return {"ok": True}
            if method == "POST" and path == "/api/read/not-now":
                if not isinstance(b.get("comic_id"), str) or not b["comic_id"]:
                    raise ApiError(400, "Expected {comic_id}")
                pile().not_now(b["comic_id"], undo=b.get("undo") is True)
                return {"ok": True}
            if method == "POST" and path == "/api/read/surprise":
                s = b.get("series")
                if s is not None and not (isinstance(s, list) and all(isinstance(x, str) for x in s)):
                    raise ApiError(400, "series must be a list of ids")
                return {"pick": pile().surprise(books.shelf, s)}
            if method == "GET" and path in ("/api/read/page", "/opds/page"):
                data, ctype = books.page(q.get("key"), page_no(q.get("n")), q.get("issue"))
                return BytesOut(data, ctype, "private, max-age=604800")
            if method == "GET" and path == "/api/read/wide":  # which are double pages, for the two-page view
                return {"wide": books.wide(q.get("key"), q.get("issue"))}
            if method == "POST" and path == "/api/read/position":
                return books.position(b.get("key"), b.get("page"), b.get("issue"))
            if method == "POST" and path == "/api/read/mark":
                if not isinstance(b.get("read"), bool) or not isinstance(b.get("issue_id"), str) \
                        or not isinstance(b.get("comic_id"), str):
                    raise ApiError(400, "Expected {comic_id, issue_id, annual, read: true or false}")
                books.state.mark(b["comic_id"], b["issue_id"], bool(b.get("annual")), b["read"])
                return {"ok": True}
            if method == "POST" and path == "/api/read/reset":  # a whole series: nothing read, no page remembered
                if not isinstance(b.get("comic_id"), str) or not b["comic_id"]:
                    raise ApiError(400, "Expected {comic_id}")
                return {"reset": books.state.reset(b["comic_id"])}
            if method == "GET" and path == "/api/read/home":  # the dashboard: continue reading, recently added
                import dashboard
                return {"continue": dashboard.continue_reading(books.state, books.shelf, books.lists, hidden=pile().hidden()),
                        "pile": pile().items(books.shelf),
                        "recent": dashboard.recently_added(books.shelf)}
            if path == "/api/read/diary" and method == "GET":  # every read of a year, and the year in numbers
                import reads
                year = q.get("year")
                if year is not None and not re.fullmatch(r"(19[7-9]|2\d\d)\d", year):
                    raise ApiError(400, "year must be a year like 2026")
                return reads.History(books.state.db_path).year(int(year) if year else None)
            if path == "/api/read/diary/remove" and method == "POST":
                import reads
                if type(b.get("id")) is not int:
                    raise ApiError(400, "Expected {id}")
                if not reads.History(books.state.db_path).remove(b["id"]):
                    raise ApiError(404, "That isn't in the diary any more")
                return {"ok": True}
            m = re.fullmatch(r"/api/read/series/([^/]+)", path)
            if method == "GET" and m:
                return {"reading": books.state.series(m.group(1))}
            if method != "GET":
                return None
            atom = lambda xml, kind=opds.NAV: BytesOut(xml, kind + ";charset=utf-8")
            if path == "/opds":
                return atom(opds.root_feed())
            if path == "/opds/recent":
                return atom(opds.issues_feed(books.shelf, "Recently added", "/opds/recent", books.shelf.recent(),
                                             page_q()), opds.ACQ)
            if path in ("/opds/continue", "/opds/pile"):
                import dashboard
                on = path == "/opds/continue"
                got = dashboard.continue_reading(books.state, books.shelf, books.lists, limit=30, hidden=pile().hidden()) if on else pile().items(books.shelf)
                items = [f for f in (books.shelf.issue_copy(x["comic_id"], x["issue_id"], x["annual"]) for x in got) if f]
                return atom(opds.issues_feed(books.shelf, "Continue reading" if on else "Read next", path, items, page_q()), opds.ACQ)
            if path == "/opds/unread":
                return atom(opds.unread_feed(books.shelf, q.get("letter")))
            m = re.fullmatch(r"/opds/unread/([^/]+)", path)
            if m:
                items = books.shelf.unread_issues(m.group(1))
                if not items:
                    raise ApiError(404, "Nothing unread in that series")
                return atom(opds.issues_feed(books.shelf, items[0]["series"] + ": unread", "/opds/unread/" + urllib.parse.quote(m.group(1)), items, page_q()), opds.ACQ)
            if path == "/opds/search.xml":
                return atom(opds.search_description(), opds.SEARCH)
            if path == "/opds/search":
                return atom(opds.search_feed(books.shelf, (q.get("q") or "")[:200]), opds.ACQ)
            if path == "/opds/series":
                return atom(opds.series_feed(books.shelf, q.get("letter")))
            m = re.fullmatch(r"/opds/series/([^/]+)", path)
            if m:
                items = books.shelf.series_issues(m.group(1))
                if not items:
                    raise ApiError(404, "No such series with files")
                return atom(opds.issues_feed(books.shelf, items[0]["series"], "/opds/series/" +
                                             urllib.parse.quote(m.group(1)), items, page_q()), opds.ACQ)
            if path == "/opds/publishers":
                return atom(opds.publishers_feed(books.shelf))
            if path == "/opds/publisher":
                return atom(opds.publisher_feed(books.shelf, q.get("name") or ""))
            if path in ("/opds/franchises", "/opds/heroes"):
                return atom(opds.franchises_feed(books.shelf, "hero" if path == "/opds/heroes" else "franchise"))
            if path == "/opds/franchise":
                feed = opds.franchise_feed(books.shelf, q.get("id") or "")
                if feed is None:
                    raise ApiError(404, "No such franchise with files")
                return atom(feed)
            if path == "/opds/lists":
                return atom(opds.lists_feed(lists))
            m = re.fullmatch(r"/opds/list/([0-9]{1,9})", path)
            if m and lists is not None:
                from reading_lists import ListError
                try:
                    v = lists.view(int(m.group(1)))
                except ListError as e:
                    raise ApiError(e.status, str(e))
                items = books.shelf.keys_issues([i["issue_id"] for i in v["items"] if i["group"] == "have"])
                return atom(opds.issues_feed(books.shelf, v["list"]["name"], "/opds/list/" + m.group(1), items,
                                             page_q()), opds.ACQ)
            m = re.fullmatch(r"/opds/(file|cover|thumb)/([^/]+)/([^/]+?)(a?)\.[a-z0-9]+", path)
            if m:  # an issue's best copy, or its cover ("a" after the id: an annual)
                f = books.shelf.issue_copy(m.group(2), m.group(3), bool(m.group(4)))
                if f is None:
                    raise ApiError(404, "No file for that issue")
                if m.group(1) == "file":
                    return FileOut(books.path(f["key"]), download=True)
                thumb = m.group(1) == "thumb"
                p = covers.file(f["key"], f["path"], "small") if covers is not None else None
                p = covers.thumb(p) if p and thumb else p
                if not p:
                    raise ApiError(404, "No cover")
                return FileOut(p, cache=COVER_CACHE)
            if path == "/opds/file":  # the address before this one, which an app may have saved
                return FileOut(books.path(q.get("key")), download=True)
        except ReadError as e:
            raise ApiError(e.status, str(e))
        return None

    def need_source():
        """409, saying why, when nothing can search."""
        h = health(force=True)
        src = h.get("sources") or {"dc": h["airdcpp"]}
        if not any(v == "ok" for v in src.values()):
            # nothing can search: say why, AirDC++ first when DC is on (its message says what to fix)
            if src.get("dc", "off") != "off" and h["airdcpp"] != "ok":
                raise ApiError(409, AIRDC_MESSAGES.get(h["airdcpp"], "AirDC++: %s" % h["airdcpp"]).format(url=cfg.airdc_url))
            raise ApiError(409, "No source can search: " + (", ".join(
                "%s %s" % (source_set.LABELS[n], v) for n, v in src.items() if v != "off") or "none is turned on in Settings"))

    def route_bundles(method, path, body):
        """Possible bundles: files that look like they hold several issues, to confirm or not. Confirming one is
        POST /api/read/bundle with its range."""
        if method == "GET" and path == "/api/dashboard/waiting":
            return dict(bundles=len(bundle_finder.waiting()) if bundle_finder is not None else 0,
                        variants=(variant_count.get() or {}).get("count", 0) if variant_count is not None else 0,
                        damaged=checker.status()["damaged"] if checker is not None else 0,
                        swaps=swapper.ready() if swapper is not None else [])
        if path in ("/api/damaged", "/api/damaged/run", "/api/damaged/leave", "/api/damaged/check"):
            return route_damaged(method, path, body if isinstance(body, dict) else {})
        if path not in ("/api/bundles", "/api/bundles/dismiss"):
            return None
        if bundle_finder is None:
            raise ApiError(503, "The look for bundles isn't set up")
        if method == "GET" and path == "/api/bundles":
            return dict(bundle_finder.progress(), files=bundle_finder.waiting())
        if method == "POST" and path == "/api/bundles/dismiss":
            key = body.get("key") if isinstance(body, dict) else None
            if not isinstance(key, str) or not bundle_finder.dismiss(key):
                raise ApiError(404, "That file isn't on the list")
            return {"ok": True}
        return None

    def route_damaged(method, path, b):
        """The library check: start and pause it, what it found, and one comic tested now."""
        if checker is None:
            raise ApiError(503, "The library check isn't set up")
        if method == "GET" and path == "/api/damaged":
            return dict(checker.status(), files=damaged_files())
        if method == "POST" and path == "/api/damaged/run":
            if not isinstance(b.get("run"), bool):
                raise ApiError(400, "Expected {run: true or false}")
            checker.set_running(b["run"])
            return checker.status()
        if method == "POST" and path == "/api/damaged/leave":
            if not isinstance(b.get("key"), str) or not isinstance(b.get("left"), bool):
                raise ApiError(400, "Expected {key, left: true or false}")
            if not checker.leave(b["key"], b["left"]):
                raise ApiError(404, "That file isn't on the list")
            return {"ok": True}
        if method == "POST" and path == "/api/damaged/check":
            from filing import FilingError
            try:
                return {"wrong": checker.check(b.get("key"))}
            except KeyError:
                raise ApiError(404, "That file isn't in the library index")
            except (FilingError, OSError, subprocess.SubprocessError) as e:
                raise ApiError(503, "Couldn't test it: %s" % e)
        return None

    def route_connecting(method, path, body):
        """Connecting covers: the sets that may join into pictures, and the pictures put together by hand."""
        if path != "/api/connecting" and not path.startswith("/api/connecting/"):
            return None
        if connecting is None:
            raise ApiError(503, "Connecting covers aren't set up")
        b = body if isinstance(body, dict) else {}
        try:
            if method == "GET" and path == "/api/connecting":
                return connecting.page()
            if method == "POST" and path == "/api/connecting/save":
                return connecting.save(b.get("pieces"), b.get("replaces") or [])
            if method == "POST" and path == "/api/connecting/forget":
                connecting.forget(b.get("id"))
                return {"ok": True}
            if method == "POST" and path == "/api/connecting/find":
                need_source()
                return {"job": connecting.find(b.get("key"))}
        except KeyError:
            raise ApiError(404, "No such picture: refresh the page")
        except ValueError as e:
            raise ApiError(400, str(e))
        except CatalogueError as e:
            raise ApiError(503, "Catalogue unreadable: %s" % e)
        return None

    def route_extra(method, path, q, body):
        """Extra covers: the comics that hold more than one (or the one asked for), their pages, and saving the ticked ones."""
        if not path.startswith("/api/extra-covers"):
            return None
        if extra is None:
            raise ApiError(503, "Extra covers aren't set up")
        from reader import ReadError
        b = body if isinstance(body, dict) else {}
        try:
            if method == "GET" and path == "/api/extra-covers":
                return {"files": extra.files(reviewed=q.get("reviewed") == "1", key=q.get("key")),
                        "looking": None if q.get("key") else extra.progress()}
            if method == "GET" and path == "/api/extra-covers/pages":
                return extra.pages(q.get("key"))
            if method == "GET" and path == "/api/extra-covers/page":
                if not re.fullmatch(r"\d{1,5}", q.get("n") or ""):
                    raise ApiError(400, "n must be a page number")
                data, ctype = extra.page(q.get("key"), int(q["n"]))
                return BytesOut(data, ctype, "private, max-age=86400")
            if method == "POST" and path == "/api/extra-covers/save":
                return extra.save(b.get("key"), b.get("picks"))
            if method == "POST" and path == "/api/extra-covers/reviewed":
                if not isinstance(b.get("reviewed"), bool):
                    raise ApiError(400, "Expected {key, reviewed: true or false}")
                extra.dismiss(b.get("key"), b["reviewed"])
                return {"ok": True}
        except ReadError as e:
            raise ApiError(e.status, str(e))
        except ValueError as e:
            raise ApiError(400, str(e))
        except CatalogueError as e:
            raise ApiError(503, "Catalogue unreadable: %s" % e)
        return None

    def route_drop(method, path, body):
        """The drop folder: what's waiting in it, a look now, and matching, retrying or setting aside a file."""
        if not path.startswith("/api/drop"):
            return None
        if drop is None:
            raise ApiError(503, "The drop folder isn't set up")
        import drop as drop_mod
        b = body if isinstance(body, dict) else {}
        if method == "GET" and path == "/api/drop":
            return {"folder": cat_call("settings_get", "drop_folder", "") or "", "ready": drop.folder() is not None,
                    "waiting": drop.waiting(), "last": drop.last}
        if method == "POST" and path == "/api/drop/scan":
            return drop.scan()
        if method == "POST" and path in ("/api/drop/retry", "/api/drop/aside"):
            paths = b.get("paths")
            if paths is None and path.endswith("/retry"):
                return drop.retry(None)
            if not isinstance(paths, list) or not paths or not all(isinstance(p, str) and p for p in paths):
                raise ApiError(400, 'Expected {paths: ["<file in the drop folder>"]}')
            try:
                return drop.retry(paths) if path.endswith("/retry") else drop.set_aside(paths)
            except drop_mod.DropError as e:
                raise ApiError(e.status, str(e))
        if method == "POST" and path == "/api/drop/assign":
            if not all(isinstance(b.get(k), str) and b.get(k) for k in ("path", "comic_id", "issue_id")):
                raise ApiError(400, "Expected {path, comic_id, issue_id, annual}")
            try:
                return drop.assign(b["path"], b["comic_id"], b["issue_id"], b.get("annual") is True)
            except drop_mod.DropError as e:
                raise ApiError(e.status, str(e))
        return None

    def route(method, path, q, body):
        out = route_drop(method, path, body)
        if out is not None:
            return out
        out = route_connecting(method, path, body)
        if out is not None:
            return out
        out = route_extra(method, path, q, body)
        if out is not None:
            return out
        out = route_bundles(method, path, body)
        if out is not None:
            return out
        out = route_books(method, path, q, body)
        if out is not None:
            return out
        out = route_lists(method, path, q, body)
        if out is not None:
            return out
        out = route_notify(method, path, body)
        if out is not None:
            return out
        out = route_mylar(method, path, body)
        if out is not None:
            return out
        out = route_import(method, path, q, body)
        if out is not None:
            return out
        out = route_releases(method, path, q, body)
        if out is not None:
            return out
        out = route_interface(method, path, q, body)
        if out is not None:
            return out
        out = route_filing(method, path, q, body)
        if out is not None:
            return out
        out = route_explore(method, path, q, body)
        if out is not None:
            return out
        if method == "GET" and path == "/api/health":
            return dict(health(), run=run_id)
        if method == "GET" and path == "/api/series":
            mode = mode_of(q)
            if mode == "upgrade":
                return {"series": upgrade_series()}
            if mode == "variants":
                return {"series": variant_series()}
            if mode == "damaged":
                return {"series": damaged_series()}
            fmts = cat_call("series_formats")
            return {"series": [dict(r, format=fmts.get(r["comic_id"], "issues"))
                               for r in cat_call("list_series", mode, cfg.annuals_on, today())]}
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
        if method == "GET" and path == "/api/library/variants/inside":
            # one issue's variant files whose covers aren't just their first page: key -> [{n, title}]
            out = {}
            for f in library.variants(q.get("comic_id") or ""):
                if f["issue_id"] == q.get("issue_id") and bool(f["annual"]) == (q.get("annual") == "1"):
                    inside = variant_fronts(f["path"])
                    if len(inside) > 1 or (inside and inside[0][0]):
                        out[f["key"]] = [{"n": n, "title": t} for n, t in inside]
            return {"files": out}
        if method == "GET" and path == "/api/cover-names" and cover_names is not None:
            return cover_names.status()
        if method == "GET" and path == "/api/cover-names/issue" and cover_names is not None and library is not None:
            cid, iid = q.get("comic_id") or "", q.get("issue_id") or ""
            info = cat_call("issue_info").get((cid, iid, 0))
            if info is None:
                raise ApiError(404, "No such issue")
            return cover_names.covers(cid, info["number"], held_covers(cid, iid, False))
        if method == "GET" and path == "/api/cover-pictures/issue" and metron_covers is not None and library is not None:
            cid, iid, annual = q.get("comic_id") or "", q.get("issue_id") or "", q.get("annual") == "1"
            info = cat_call("issue_info").get((cid, iid, 1 if annual else 0))
            if info is None:
                raise ApiError(404, "No such issue")
            held = held_covers(cid, iid, annual)
            known, missing = [], []
            if cover_names is not None and not annual:
                known = cover_names.names(cid, info["number"])
                missing = cover_names.covers(cid, info["number"], held)["missing"]
            table = covertable.read((cat_call("cv_issue_cached", iid) or {}).get("description"))
            names = [label for _, label in held]
            mine = gcd.pair(names, table[0]).values()
            return dict(metron_covers.issue(cid, iid, known, missing, names, table), credit=metron.CREDIT,
                        listed=[t for m, t in enumerate(table[0]) if m not in mine])
        if method == "GET" and path == "/api/cover-pictures/same" and metron_covers is not None and library is not None:
            cid, iid, annual = q.get("comic_id") or "", q.get("issue_id") or "", q.get("annual") == "1"
            if (cid, iid, 1 if annual else 0) not in cat_call("issue_info"):
                raise ApiError(404, "No such issue")
            mine, same = held_signs(cid, iid, annual), {}
            for n in range(metron_covers.count(iid) if any(s for _, s in mine) else 0):
                near = lookalike.nearest(metron_sign(iid, n), mine)
                if near:
                    same[str(n)] = {"name": near[0], "how": near[1]}
            return {"same": same}
        if method == "POST" and path == "/api/covers/compare" and library is not None:
            b = body if isinstance(body, dict) else {}
            n = b.get("n")
            if not all(isinstance(b.get(k), str) and b[k] for k in ("comic_id", "issue_id", "data")) or not (n is None or type(n) is int):
                raise ApiError(400, "Expected {comic_id, issue_id, annual, n, data}")
            try:
                it = lookalike.sign(base64.b64decode(b["data"], validate=True))
            except ValueError:
                raise ApiError(400, "That picture didn't arrive whole")
            annual = b.get("annual") is True
            mine = held_signs(b["comic_id"], b["issue_id"], annual, main=True) if it else []
            near = lookalike.nearest(it, mine)
            return {"metron": lookalike.compare(it, metron_sign(b["issue_id"], n)) if it and n is not None else None,
                    "have": {"name": near[0], "how": near[1]} if near else None}
        if method == "POST" and path == "/api/library/assign":
            body = body if isinstance(body, dict) else {}
            if not all(isinstance(body.get(k), str) and body.get(k) for k in ("path", "comic_id", "issue_id")):
                raise ApiError(400, "Expected {path, comic_id, issue_id, annual}")
            try:
                library.assign(body["path"], body["comic_id"], body["issue_id"], body.get("annual") is True)
            except ValueError as e:
                raise ApiError(400, str(e))
            return {"ok": True}
        if path == "/api/library/folders" or path.startswith("/api/library/folders/"):
            out = route_folders(method, path, q, body)
            if out is not None:
                return out
        m = re.fullmatch(r"/api/series/([^/]+)/trades", path)
        if method == "GET" and m:
            t = cat_call("trades_of", m.group(1))
            if t is None:
                raise ApiError(404, "No such series")
            return t
        m = re.fullmatch(r"/api/series/([^/]+)/collected", path)
        if method == "GET" and m:  # which books hold its issues, by the person's copy of the Grand Comics Database
            return collected.Books(catalogue.path, catalogue).of(m.group(1))
        if path == "/api/mine" or path.startswith("/api/mine/"):  # the person's own stars, tags and notes
            own = mine_mod.Mine(catalogue.path)
            if method == "GET" and path == "/api/mine/tags":
                return {"tags": own.tags()}
            m = re.fullmatch(r"/api/mine/series/([^/]+)", path)
            if method == "GET" and m:
                return own.series(m.group(1))
            if method == "POST" and path == "/api/mine":
                b = body if isinstance(body, dict) else {}
                if not isinstance(b.get("comic_id"), str) or not isinstance(b.get("issue_id"), str):
                    raise ApiError(400, "Expected {comic_id, issue_id, annual}")
                try:
                    return {"mine": own.keep(b["comic_id"], b["issue_id"], bool(b.get("annual")), **{k: b[k] for k in ("stars", "tags", "note") if k in b})}
                except mine_mod.MineError as e:
                    raise ApiError(400, str(e))
            return None
        if method == "GET" and path == "/api/keys":  # key issues: somebody well known first appears there
            return {"keys": keys_mod.Keys(catalogue.path, catalogue).all(), "credit": "Grand Comics Database"}
        m = re.fullmatch(r"/api/series/([^/]+)/keys", path)
        if method == "GET" and m:
            return {"keys": keys_mod.Keys(catalogue.path, catalogue).of(m.group(1))}
        m = re.fullmatch(r"/api/series/([^/]+)/trades/hide", path)
        if method == "POST" and m:
            vid = body.get("volume_id") if isinstance(body, dict) else None
            if not isinstance(vid, str) or not re.fullmatch(r"\d{1,12}", vid) or not isinstance(body.get("hidden"), bool):
                raise ApiError(400, "Expected {volume_id: \"<ComicVine volume number>\", hidden: true|false}")
            if cat_call("series_detail", m.group(1)) is None:
                raise ApiError(404, "No such series")
            cat_call("hide_trade", m.group(1), vid, body["hidden"])
            return {"ok": True}
        m = re.fullmatch(r"/api/series/([^/]+)/issues", path)
        if method == "GET" and m:
            return {"issues": issues_for(m.group(1), mode_of(q))}
        m = re.fullmatch(r"/api/series/([^/]+)/search", path)
        if method == "POST" and m:
            body = body if isinstance(body, dict) else {}
            need_source()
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
                raise ApiError(400, {"upgrade": "No scans to upgrade", "variants": "No issues of this series in the library",
                                     "damaged": "No damaged comics in this series"}
                               .get(mode, "No missing issues to search for"))
            if mode not in ("upgrade", "variants", "damaged"):  # one search for a one-book trade also fills its wanted sibling trades
                issues = issues + [dict(i, sibling=True) for i in cat_call("sibling_trades", m.group(1), today())]
            main = [i for i in issues if not i["annual"]] or issues
            return {"job": runner.submit(m.group(1), main[0]["series"], issues, auto=body.get("auto") is True,
                                     smart=body.get("smart") is True, upgrade=mode == "upgrade",
                                     variants=mode == "variants", replace=mode == "damaged",
                                     # covers are searched for by series, unless asked for one issue at a time
                                     aside=body.get("aside") is True,
                                     whole=mode == "variants" and len(issues) > 1 and body.get("each") is not True)}
        m = re.fullmatch(r"/api/jobs/([^/]+)/stop", path)
        if method == "POST" and m:
            return {"stopped": bool(runner.stop(m.group(1)))}
        m = re.fullmatch(r"/api/jobs/([^/]+)", path)
        if method == "GET" and m and m.group(1).startswith("x") and explore is not None:  # an Explore job
            j = explore.jobs.get(m.group(1))
            if j is None:
                raise ApiError(404, "No such job")
            return j
        if method == "GET" and m:
            j = runner.get(m.group(1))
            if j is None:
                raise ApiError(404, "No such search")
            return j
        if method == "GET" and path == "/api/auto/log":
            try:
                limit = min(max(int(q.get("limit") or 30), 1), 200)
                before = float(q["before"]) if q.get("before") else None
            except ValueError:
                raise ApiError(400, "limit and before must be numbers")
            rows, wanted = cat_call("auto_log", cfg.annuals_on, today())
            coming = {i["issue_id"] for i in downloads.items() if i["state"] != "failed"}
            found = [s for s in autolog.sessions(rows) if before is None or s["at"] < before]
            for s in found[:limit]:
                for x in s["series"]:
                    left = wanted.get(x["comic_id"], ())
                    x.update(here=x["comic_id"] in wanted, wanted=len(left), coming=sum(i in coming for i in left))
            return {"sessions": found[:limit], "more": len(found) > limit}
        if path in ("/api/auto", "/api/auto/run"):
            if auto is None:
                raise ApiError(503, "Automatic search isn't running")
            if method == "POST" and path == "/api/auto/run":
                if auto.busy():
                    raise ApiError(409, "The last automatic search is still going")
                auto.run_once()
                return auto.status()
            if method == "GET" and path == "/api/auto":
                return auto.status()
        if method == "POST" and path == "/api/download":
            if not isinstance(body, dict) or not isinstance(body.get("picks"), list) or not body.get("job"):
                raise ApiError(400, "Expected {job, picks: [...]}")
            return {"results": downloads.queue(str(body["job"]), [str(p) for p in body["picks"]])}
        if method == "GET" and path == "/api/queue":
            return {"items": downloads.items()}
        if method == "POST" and path == "/api/queue/sweep":
            return {"swept": downloads.sweep()}
        if method == "POST" and path == "/api/queue/cancel":
            if not isinstance(body, dict) or not isinstance(body.get("issue_id"), str) or not body["issue_id"]:
                raise ApiError(400, "Expected {issue_id}")
            try:
                return {"cancelled": downloads.cancel(body["issue_id"])}
            except CancelError as e:
                raise ApiError(409, str(e))
        if method == "GET" and path == "/api/activity":
            try:
                after = int(q.get("after") or 0)
            except ValueError:
                raise ApiError(400, "after must be a number")
            return {"entries": feed.since(after)}
        raise ApiError(404, "Not found")

    def access_route(method, path, body, here, key):
        """The login's own requests, from this computer (here) or a device that has logged in (key)."""
        if method == "POST" and not isinstance(body, dict):
            raise ApiError(400, "Expected an object")
        if method == "GET" and path == "/api/access":
            lan = lan_address()
            return {"ready": access.ready(), "here": here,
                    "network": sorted((n for n in names - set(LOCAL_NAMES) if not n.startswith("169.254.")), key=lambda n: (n != lan, n)),
                    "port": port or cfg.port, "keys": [dict(k, this=bool(key) and k["id"] == key["id"]) for k in access.keys()]}
        if method == "POST" and path == "/api/access/password":
            if not here:
                raise ApiError(403, "The password can only be set on the computer Bag & Board runs on")
            access.set_password(body.get("password"))
            log.info("login: the password was set; every device has to log in again")
            feed.add("access", "Password set. Every device has to log in again.")
            return access_route("GET", "/api/access", None, here, key)
        if method == "POST" and path == "/api/access/apps":
            _, password = access.add_app(body.get("name"))
            feed.add("access", "New password for a reader app")
            return dict(access_route("GET", "/api/access", None, here, key), password=password)
        if method == "POST" and path == "/api/access/pair":
            return {"code": access.pair_code(), "minutes": access_mod.PAIR // 60}
        if method == "POST" and path == "/api/access/forget":
            kid = body.get("id")
            if kid == "all":
                access.forget_devices()
            elif isinstance(kid, int) and not isinstance(kid, bool) and abs(kid) < 1 << 62:
                access.forget(kid)
            else:
                raise ApiError(400, "Expected {id}")
            return access_route("GET", "/api/access", None, here, key)
        raise ApiError(404, "Not found")

    names = set(LOCAL_NAMES) | {str(h).strip().lower() for h in (allowed_hosts or ())}

    class Handler(BaseHTTPRequestHandler):
        # one connection carries many requests: a page full of covers would otherwise open hundreds
        protocol_version = "HTTP/1.1"
        timeout = IDLE
        disable_nagle_algorithm = True  # or a small answer waits for the last one to be acknowledged
        cookie = None      # a Set-Cookie for this answer
        unread = True      # the posted body is still to be read
        challenge = False  # ask a reader app for its password

        def _leftover(self):
            """Whether some of this request hasn't been read: left there, it would be taken for the next one."""
            h = getattr(self, "headers", None)
            if h is None or "Transfer-Encoding" in h:
                return True
            sizes = h.get_all("Content-Length") or ["0"]
            return len(sizes) > 1 or (sizes[0].strip() != "0" and self.unread)

        def end_headers(self):
            if self._leftover():
                self.close_connection = True
            if self.close_connection:
                self.send_header("Connection", "close")
            if self.cookie:
                self.send_header("Set-Cookie", self.cookie)
            if self.challenge:
                self.send_header("WWW-Authenticate", 'Basic realm="Bag & Board", charset="UTF-8"')
            self.send_header("X-Frame-Options", "SAMEORIGIN")
            super().end_headers()

        def _give(self, token, keep):
            """The cookie that skips the login. Scripts can't read it, and other sites' requests don't carry it."""
            self.cookie = "%s=%s; Path=/; HttpOnly; SameSite=Lax%s" % (
                access_mod.COOKIE, token, "; Max-Age=%d" % access_mod.KEPT if keep else "")

        def _length(self, most=None):
            """The body's length. ApiError when it isn't a number, or is more than `most`."""
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                n = -1
            if n < 0:
                raise ApiError(400, "Bad Content-Length")
            if most is not None and n > most:
                raise ApiError(413, "Too long")
            return n

        def _shut(self, status, data, ctype=None):
            """Answer without reading what was posted. What has already arrived is thrown away first: closing on it
            would make Windows drop the answer too."""
            if self.command == "POST" and self.unread and self.headers.get("Content-Length") != "0":
                try:
                    self.connection.settimeout(1)
                    self.rfile.read1(1 << 16)
                except OSError:
                    pass
            return self._send(status, data, ctype) if ctype else self._send(status, data)

        def _login(self, method):
            if method == "GET":
                return self._send(200, {"ready": access.ready()})
            n = self._length(LOGIN_BODY)
            try:
                self.unread = False
                self.connection.settimeout(LOGIN_WAIT)  # nobody holds a half-sent login open
                body = json.loads(self.rfile.read(n) or b"null")
            except ValueError:
                raise ApiError(400, "Invalid JSON")
            if not isinstance(body, dict):
                raise ApiError(400, "Expected {password} or {code}")
            keep, peer = body.get("keep") is not False, self.client_address[0]
            name = access_mod.device_name(self.headers.get("User-Agent"))
            try:
                if "code" in body:
                    keep, token = True, access.pair(body["code"], name)
                else:
                    token = access.login(peer, body.get("password"), keep, name)
            except access_mod.AccessError as e:
                log.warning("login: refused for %s: %s", peer, e)
                if e.status == 429:
                    feed.add("access", "Too many wrong passwords from %s: it has to wait" % peer, level="warning")
                raise
            log.info("login: %s at %s", name, peer)
            feed.add("access", "Logged in: %s at %s" % (name, peer))
            self._give(token, keep)
            return self._send(200, {"ok": True})

        def _gate(self, method, path):
            """(let in, from this computer, its key). Whoever isn't let in has been answered."""
            if access is None or from_here(self.client_address[0], self.headers.get("Host"), self.headers):
                return True, True, None
            key = access.device(cookie_value(self.headers.get("Cookie"), access_mod.COOKIE))
            if key:
                return True, False, key
            opds = path == "/opds" or path.startswith("/opds/")
            if opds and method == "GET" and access.app(basic_password(self.headers.get("Authorization"))):
                return True, False, None
            if method == "GET" and path in ("/", "/index.html"):
                self._static("login.html")
            elif method == "GET" and path.startswith("/static/") and path[len("/static/"):] in LOGIN_FILES:
                self._static(path[len("/static/"):])
            else:
                if opds:
                    self.challenge = True
                self._shut(401, {"error": "Log in first"})
            return False, False, None

        def _send(self, status, data, ctype="application/json; charset=utf-8", cache="no-store", etag=None):
            if not isinstance(data, bytes):
                data = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            if len(data) >= PACK_FROM and ctype.startswith(PACKED) and not same_computer(self.client_address[0]):
                self.send_header("Vary", "Accept-Encoding")
                if "gzip" in (self.headers.get("Accept-Encoding") or "").lower():
                    data = gzip.compress(data, 1)
                    self.send_header("Content-Encoding", "gzip")
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", cache)
            if etag:
                self.send_header("ETag", etag)
            self.end_headers()
            self.wfile.write(data)

        def _file(self, out):
            try:
                f = open(out.path, "rb")
            except OSError:
                return self._send(404, {"error": "Not found"})
            with f:
                size = os.fstat(f.fileno()).st_size
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream" if out.download else content_type(out.path))
                self.send_header("Content-Length", str(size))
                self.send_header("Cache-Control", out.cache or "no-store")
                if out.download:
                    self.send_header("Content-Disposition", "attachment; filename*=UTF-8''%s"
                                     % urllib.parse.quote(os.path.basename(out.path)))
                self.end_headers()
                left = size
                while left:
                    try:
                        chunk = f.read(min(CHUNK, left))
                    except OSError as e:  # headers are sent: an error body would corrupt the download, so hang up
                        log.warning("reading %s failed midway: %s", out.path, e)
                        self.close_connection = True
                        return
                    if not chunk:  # shorter than it was: the other end is still waiting for the rest
                        self.close_connection = True
                        return
                    left -= len(chunk)
                    self.wfile.write(chunk)

        def _static(self, rel):
            full = os.path.realpath(os.path.join(STATIC, rel))
            if not full.startswith(os.path.realpath(STATIC) + os.sep) or not os.path.isfile(full):
                return self._send(404, {"error": "Not found"})
            with open(full, "rb") as f:
                if rel.endswith(".html"):  # the page and the login page share an address: never kept
                    return self._send(200, f.read(), content_type(full))
                st = os.fstat(f.fileno())
                etag = 'W/"%x-%x"' % (st.st_mtime_ns, st.st_size)
                cache = ICON_CACHE if rel == "icons.svg" else "no-cache"  # kept, and asked about every time
                if self.headers.get("If-None-Match") != etag:
                    return self._send(200, f.read(), content_type(full), cache, etag)
            self.send_response(304)
            self.send_header("Cache-Control", cache)
            self.send_header("ETag", etag)
            self.end_headers()

        def _foreign(self, method):
            """Why a request may come from another web site (cross-site POST, DNS rebinding), or None. Only this
            machine's own names are served (its network names too when it listens on the network); posts must be
            JSON from the app's own page (or no page at all)."""
            host = (self.headers.get("Host") or "").strip().lower()
            if host.rpartition(":")[0] not in names and host not in names:
                return "Unknown host"
            if method == "POST":
                if not (self.headers.get("Content-Type") or "").lower().startswith("application/json"):
                    return "Posts must be JSON"
                origin = (self.headers.get("Origin") or "").strip().lower()
                if origin and urllib.parse.urlsplit(origin).hostname not in names:
                    return "Posts from other sites are refused"
            return None

        def _handle(self, method):
            why = self._foreign(method)
            if why:
                log.warning("refused %s %s: %s", method, urllib.parse.urlsplit(self.path).path, why)
                return self._shut(403, {"error": why})
            u = urllib.parse.urlsplit(self.path)
            path = urllib.parse.unquote(u.path)
            here, key = True, None
            try:
                if access is not None and path == "/api/login":
                    return self._login(method)
                let_in, here, key = self._gate(method, path)
                if not let_in:
                    return
                n = self._length() if method == "POST" else 0
            except (ApiError, access_mod.AccessError) as e:
                return self._shut(e.status, {"error": str(e)})
            except (ConnectionError, TimeoutError):
                self.close_connection = True
                return
            except Exception:  # the keys can't be read: nobody gets in
                log.exception("login: %s %s couldn't be checked", method, path)
                return self._shut(503, {"error": "The login couldn't be checked"})
            if key and key["ends"] is None and method == "GET" and path in ("/", "/index.html"):
                self._give(cookie_value(self.headers.get("Cookie"), access_mod.COOKIE), True)  # 90 days from now
            if method == "GET" and path in ("/", "/index.html"):
                return self._static("index.html")
            if method == "GET" and path.startswith("/static/"):
                return self._static(path[len("/static/"):])
            q = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
            body = None
            if method == "POST":
                try:
                    raw = self.rfile.read(n)
                    self.unread = False
                    body = json.loads(raw or b"null")
                except ValueError:
                    return self._send(400, {"error": "Invalid JSON"})
            try:
                if access is not None and method == "POST" and path == "/api/logout":
                    if key:
                        access.forget(key["id"])
                    self.cookie = "%s=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0" % access_mod.COOKIE
                    out = {"ok": True}
                elif access is not None and (path == "/api/access" or path.startswith("/api/access/")):
                    out = access_route(method, path, body, here, key)
                else:
                    out = route(method, path, q, body)
                if isinstance(out, FileOut):
                    self._file(out)
                elif isinstance(out, BytesOut):
                    self._send(200, out.data, out.ctype, out.cache)
                else:
                    self._send(200, out)
                # the open page polls these every few seconds, and a gallery asks for hundreds of covers:
                # logging them would rotate real history out of the log
                if not (method == "GET" and (path in ("/api/activity", "/api/queue", "/api/health", "/api/explore/status")
                                             or path.startswith(("/api/jobs/", "/api/cover/", "/api/cv-image", "/api/release-image",
                                                                 "/api/read/page", "/opds/page", "/opds/cover/",
                                                                 "/opds/thumb/", "/api/extra-covers/page")))):
                    log.info("%s %s 200", method, path)
            except ConnectionError:  # the browser went away (a cancelled download, a page left): nothing to answer
                self.close_connection = True
            except (ApiError, access_mod.AccessError) as e:
                if not (e.status == 404 and path.startswith(("/api/cover/", "/api/cv-image", "/api/release-image"))):
                    log.info("%s %s %d %s", method, path, e.status, e)
                self._send(e.status, {"error": str(e)})
            except Exception:
                log.exception("%s %s failed", method, path)
                self.close_connection = True  # part of an answer may have gone already
                try:
                    self._send(500, {"error": "Internal error — see the server window"})
                except OSError:
                    self.close_connection = True

        def _next(self, method):
            """One request. What was noted for the connection's last one is forgotten, and only waiting for the next
            one has a time limit."""
            self.cookie, self.unread, self.challenge = None, True, False
            self.connection.settimeout(None)
            self._handle(method)
            if not self.close_connection:
                self.connection.settimeout(IDLE)

        def do_GET(self):
            self._next("GET")

        def do_POST(self):
            self._next("POST")

        def log_message(self, *a):
            pass

    return Server((host, cfg.port if port is None else port), Handler)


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
    logging.getLogger("mylar-airdcpp").info("Bag & Board starting (log folder %s)", folder)


def build_books(db_path, lists=None):
    """The web reader and OPDS: pages read from the library's archives (a packed .cbr unpacked once into
    reader-cache beside the database), where each issue was left, and each file's page count."""
    import opds
    from reader import Books, Reader, ReadState
    rdr = Reader(os.path.join(os.path.dirname(os.path.abspath(db_path)), "reader-cache"))
    return Books(rdr, ReadState(db_path), opds.Shelf(db_path, count_pages=lambda p: len(rdr.pages(p))), lists)


def start_arc_refresh(lists, exp, cv, every: float = 6 * 3600):
    """Kept story arcs are fetched again once a month, on ComicVine's background budget (1 request each)."""
    def loop():
        while True:
            time.sleep(every)
            try:
                if comicvine.ready(cv):
                    for aid in lists.stale_arcs():
                        exp.fetch_arc(aid, priority="bulk")
            except Exception:  # noqa: BLE001 - the next round tries again
                logging.getLogger("mylar-airdcpp").exception("story arc refresh failed")
    threading.Thread(target=loop, daemon=True, name="arc-refresh").start()


def build_explore(cat, cv, details, db_path):
    """Explore and the volume pass over one database: (explore, vpass). The pass's loop runs but stays off until Start
    is pressed on the Explore page. Used by main() and the dev server."""
    from cvdb import CvStore
    cvstore = CvStore(db_path)
    vpass = volume_pass.VolumePass(cat, cv, cvstore)
    vpass.start_background()
    return explore_mod.Explore(cat, cv, cvstore, details, explore_mod.Jobs()), vpass


def main():
    from airdcpp import AirDC
    from catalogue import Catalogue, CatalogueRefresh
    from comicvine import ComicVine
    from downloads import DownloadManager
    from filing import Filer, IdenticalSweep
    from journal import Journal
    from library_index import LibraryIndex
    from search_job import JobRunner

    setup_logging()
    cfg = config.load()
    airdc = AirDC(cfg.airdc_url, cfg.airdc_user, cfg.airdc_pass, folders=(cfg.staging_dir, cfg.airdc_staging))
    os.makedirs(cfg.staging_dir, exist_ok=True)
    # The app's own catalogue, topped up from ComicVine
    cat = Catalogue(cfg.app_db)
    store.watch(cfg.app_db)  # what's counted from it is remembered until it changes
    cat.start_franchises()
    # one client, always: a key typed in Settings later is set on it, and comicvine.ready() says whether there is one
    cv = ComicVine(cat.settings_get("comicvine_key", "") or cfg.comicvine_key)
    refresh = CatalogueRefresh(cat, cv, activity.FEED, roots=lambda: lib.roots_now())
    # every comic file under the library folders, matched to its issue: "have" comes from these from the first pass
    lib = LibraryIndex(cat, cfg.library_roots, json_cache=os.path.join(HERE, "data", "library-cache.json"),
                       annuals_on=cfg.annuals_on)
    # each finished search's outcome per issue: two empty searches in a row make a dead end
    # DC, Easynews and usenet, as turned on in Settings; every search asks all the enabled ones at once
    srcs = source_set.SourceSet(cat, airdc, cfg)
    runner = JobRunner(sources=srcs, rules=srcs.rules,
                       on_searched=lambda cid, out: cat.record_searches(cid, out, time.time()))
    os.makedirs(os.path.join(HERE, "data"), exist_ok=True)
    # filing: every folder made, file moved and file binned is journalled, so it can be undone
    # editing: an edit batch is undone through the editor, which re-matches the library after a folder
    journal = Journal(cfg.app_db, revert=lambda changes: editor.revert(changes))
    editor = Editor(cat, journal, lib.roots_now, lib.wake)
    def fetching():
        try:
            return bool(cat.settings_get("fetch_details", True))
        except CatalogueError:
            return True
    # ComicVine's details for each issue live in the database, never in the files (an altered file is a repack)
    details = issue_details.Fetcher(cat, cv, lib, enabled=fetching)
    filer = Filer(cat, lib, journal, cfg.staging_dir, lambda: cat.settings_get("naming", naming.DEFAULT_TEMPLATE))
    from damage import LibraryCheck
    checker = LibraryCheck(cfg.app_db, cat)  # is each comic whole? Off until it's started on the Damaged comics page
    filer.damaged = checker.is_damaged  # a damaged copy gives way to a sound one
    checker.start()
    dl = DownloadManager(airdc, runner, cfg.staging_dir, store=cat, sources=srcs, filer=filer,
                         on_queued=lambda iid: details.prefetch(iid) if fetching() else None)
    runner.autopick = dl.queue
    gate = autosearch.Gate(cat, dl, cfg.staging_dir)
    runner.autogate = gate.queue

    def can_search():
        return any(getattr(s, "auto_ok", True) and s.status() == "ok" for s in srcs.enabled())
    auto = autosearch.AutoSearch(cat, runner, annuals_on=cfg.annuals_on, can_search=can_search, scans=lib.scans)
    # a download that fails through the release's fault, or stalls, is set aside and the next result tried
    runner.bad_names = cat.bad_releases
    filetypes.use(lambda: cat.settings_get("file_types", None))
    languages.use(lambda: cat.settings_get("languages", None))
    retrier = autosearch.Retrier(cat, dl, runner, gate, search_again=auto.search_these)
    dl.on_failed, dl.on_slow = retrier.failed, retrier.slow
    dl.stall_for = lambda: float(autosearch.setting(cat, "stall_hours")) * 3600
    runner.held_variants = lambda cid, iid, annual: variants.held_labels(lib.variants(cid), iid, annual)
    runner.start()
    dl.start()
    lib.start()
    refresh.start()
    from covers import Covers
    cov = Covers(cat, os.path.join(HERE, "data", "covers"))
    default_backups = os.path.join(os.path.dirname(os.path.abspath(cfg.app_db)), "backups")

    def backup_dir():
        try:
            return cat.settings_get("backup_dir", default_backups) or default_backups
        except CatalogueError:
            return default_backups
    backup = backups.Scheduler(cfg.app_db, backup_dir, activity.FEED)
    backup.start()
    details.start_background()
    exp, vpass = build_explore(cat, cv, details, cfg.app_db)
    from reading_lists import ReadingLists
    lists = ReadingLists(cfg.app_db, exp.cvdb)
    start_arc_refresh(lists, exp, cv)
    books = build_books(cfg.app_db, lists)
    from pagecounts import PageCounter
    counter = PageCounter(cfg.app_db, books.reader.count)
    counter.start()
    import drop as drop_mod
    box = drop_mod.DropFolder(cat, filer, lambda: cat.settings_get("drop_folder", "") or None, activity.FEED)
    box.start()
    from extracovers import ExtraCovers
    from cover_finder import CoverFinder
    extra = ExtraCovers(cat, lib, filer, books.reader, journal)
    extra.finder = CoverFinder(cfg.app_db)
    extra.finder.start()
    from connecting import Connecting
    from bundle_finder import BundleFinder
    finder = BundleFinder(cfg.app_db)
    finder.start()

    def variants_waiting():
        return variant_collect.find(variant_collect.folders(cat.settings_get("variant_sources", None), lib.roots_now(),
                                                            VARIANT_SOURCES_DEFAULT), cat, lib)
    vcount = variant_collect.Count(cat, variants_waiting)
    vcount.start()
    names = gcd.CoverNames(cfg.app_db, cat, activity.FEED)
    names.after = [collected.Books(cfg.app_db, cat).run_once, keys_mod.Keys(cfg.app_db, cat).run_once]
    extra.cover_names = names
    names.start()
    metron_client = metron.Metron(lambda: cat.settings_get(metron.SETTING, "") or "")
    pictures = metron.CoverPictures(cfg.app_db, metron_client)
    import releases as releases_mod
    import earlycovers
    rel = releases_mod.Releases(cat, cv, activity.FEED, cfg.annuals_on)
    rel.covers = earlycovers.EarlyCovers(cat, metron_client)
    rel.start()
    # import: every new library folder no series explains is guessed after each pass, the sure ones added
    import importer as importer_mod
    from unmatched import UnmatchedFolders as _Folders

    def auto_import():
        try:
            return bool(cat.settings_get("import_auto", True))
        except CatalogueError:
            return False

    def downloading(cid):
        return importer_mod.downloading(dl.items(), cid)
    imp = importer_mod.Importer(cat, cv, lib, journal, _Folders(lib, cat, editor, cv, lib.roots_now, activity.FEED),
                                lib.roots_now, activity.FEED, busy_fn=downloading, auto_fn=auto_import)
    journal.unimport, journal.check_undo = imp.unimport, imp.check_undo
    journal.unimport_many = imp.unimport_many
    lib.on_pass(imp.after_pass)

    def auto_identical():
        return bool(cat.settings_get("dups_auto", True))
    lib.on_pass(IdenticalSweep(filer, auto_identical, activity.FEED).after_pass)
    imp.start()
    auto.start()
    import rss as rss_mod
    rss_mod.RssWatch(cat, srcs, gate, annuals_on=cfg.annuals_on).start()
    from remover import SeriesRemover
    from swap import Swapper
    from swap_get import Getter
    from mylar_import import MylarImport
    from notify import Notifier
    notifier = Notifier(cat, activity.FEED)
    activity.FEED.listen(notifier.on_entry)
    notifier.start()
    swapper = Swapper(cat, lib, journal, lib.roots_now, downloading, collected.Books(cfg.app_db, cat), editor,
                      damaged=checker.is_damaged, feed=activity.FEED)
    srv = make_server(cfg, airdc, runner, dl, library=lib, catalogue=cat, refresh=refresh, covers=cov, cv=cv,
                      sources=srcs, filer=filer, journal=journal, editor=editor, backup=backup,
                      details=details, explore=exp, vpass=vpass, releases=rel, importer=imp,
                      remover=SeriesRemover(cat, lib, journal, lib.roots_now, downloading, activity.FEED),
                      swapper=swapper, swap_getter=Getter(cat, cv, editor, runner, swapper, lib.roots_now, activity.FEED, annuals_on=cfg.annuals_on),
                      mylar=MylarImport(cat, journal, sources=srcs, library=lib, cv=cv, feed=activity.FEED),
                      notifier=notifier, lists=lists, books=books, drop=box, auto=auto, extra=extra, connecting=Connecting(cat, lib, runner),
                      bundle_finder=finder, variant_count=vcount, cover_names=names, checker=checker, metron_covers=pictures, page_counter=counter,
                      access=access_mod.Access(cat),
                      **({"host": "0.0.0.0", "allowed_hosts": network_names()} if cfg.listen_network else {}))
    import warm

    def day():
        return datetime.date.today().isoformat()
    warm.Warm(lambda: store.version(cfg.app_db), [lambda: cat.shelf_page(day(), cfg.annuals_on), lib.status, lists.lists,
                                                  lambda: cat.list_series("wanted", cfg.annuals_on, day()),
                                                  lambda: cat.dead_ends(day(), cfg.annuals_on)]).start()
    log.info("Serving on http://localhost:%d", cfg.port)
    if cfg.listen_network:
        log.info("Also on the network (listen = network): %s",
                 ", ".join("http://%s:%d" % (n, cfg.port) for n in network_names()))
        if not access_mod.Access(cat).ready():
            log.warning("No password is set, so other devices are shut out: set one in Settings, Login")
            activity.FEED.add("access", "Other devices are shut out until you set a password in Settings, Login", level="warning")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        sys.exit(0)


if __name__ == "__main__":
    main()
