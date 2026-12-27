"""Import from Mylar: one read-only pass over a Mylar data folder (mylar.db and config.ini) that fills Bag & Board
for someone switching over. Series, issues and their statuses come in; so do Mylar's library folder, ComicVine key,
SABnzbd and Newznab indexers, each only where the app has nothing of its own yet. Nothing already here is
overwritten, Mylar's files are never written to, and no key is ever said back."""
import configparser
import os
import re
import sqlite3
import threading
import urllib.request

import comicvine
import source_set
from catalogue import CatalogueError

MYLAR_FORMATS = {"TPB": "trade", "GN": "gn", "HC": "hc", "One-Shot": "oneshot"}  # anything else is issues
# where Mylar usually keeps its data folder, looked through in this order for the field's first guess
CANDIDATES = tuple(os.path.expandvars(os.path.expanduser(p)) for p in (
    r"C:\Mylar3", r"D:\Mylar3", r"Q:\Mylar3", r"C:\Mylar", r"%LOCALAPPDATA%\Mylar3", r"%APPDATA%\Mylar3",
    "~/.mylar3", "~/.mylar", "~/Mylar3", "~/mylar3"))


class MylarImportError(Exception):
    """Why the import couldn't run, said for Frank; nothing was changed."""


def find(candidates=CANDIDATES):
    """The first folder holding a mylar.db, or None."""
    for d in candidates:
        if d and os.path.isfile(os.path.join(d, "mylar.db")):
            return d
    return None


# ---------- config.ini ------------------------------------------------------------------------------------------

def _get(cp, section, key):
    try:
        v = cp.get(section, key, raw=True, fallback="") or ""
    except configparser.Error:
        return ""
    v = v.strip().strip("'\"").strip()
    return "" if v.lower() in ("none", "") else v


def _url(host):
    host = host.strip()
    if not host:
        return ""
    return host if re.match(r"(?i)https?://", host) else "http://" + host


def _indexers(raw):
    """Mylar's extra_newznabs: name, host, verify, key, categories, enabled[, id], flattened with ", "."""
    parts = [p.strip().strip("'\"") for p in raw.split(", ")] if raw.strip() else []
    size = 7 if len(parts) % 7 == 0 and all(p.isdigit() for p in parts[6::7]) else 6
    if len(parts) % size:
        return []
    out, seen = [], set()
    for g in (parts[i:i + size] for i in range(0, len(parts), size)):
        name, host, key = g[0], _url(g[1]), g[3]
        if not name or not host or name.lower() in seen or len(name) > 40:
            continue
        seen.add(name.lower())
        out.append({"name": name, "url": host, "key": key, "enabled": g[5] in ("1", "True", "true")})
    return out


def read_config(path) -> dict:
    """What config.ini holds that the app can use. A missing or unreadable file reads as empty."""
    cp = configparser.ConfigParser(interpolation=None, strict=False)
    try:
        if path:
            cp.read(path, encoding="utf-8")
    except (configparser.Error, OSError, UnicodeDecodeError):
        cp = configparser.ConfigParser(interpolation=None)
    library = []
    for d in (_get(cp, "General", "destination_dir"), _get(cp, "General", "multiple_dest_dirs")):
        if d and os.path.normcase(os.path.normpath(d)) not in [os.path.normcase(x) for x in library]:
            library.append(os.path.normpath(d))
    key = _get(cp, "CV", "comicvine_api")
    sab_key = _get(cp, "SABnzbd", "sab_apikey")
    sab = None
    if sab_key:
        sab = {"url": _url(_get(cp, "SABnzbd", "sab_host")) or "http://localhost:8085", "key": sab_key,
               "category": _get(cp, "SABnzbd", "sab_category")}
    return {"library": library, "comicvine_key": key, "sab": sab,
            "indexers": _indexers(_get(cp, "Newznab", "extra_newznabs"))}


# ---------- mylar.db --------------------------------------------------------------------------------------------

def _volume(m, cid, name, year, ver):
    v = re.fullmatch(r"\s*v(\d+)\s*", ver or "", re.I)
    if v:
        return int(v.group(1))
    older = m.execute("select count(*) from comics where ComicName = ? and ComicID != ? and ComicYear < ?",
                      (name, cid, year)).fetchone()[0]
    return None if older else 1


def read_db(path):
    """Mylar's series and issue rows, opened read-only. Raises MylarImportError if it can't be read."""
    uri = "file:%s?mode=ro" % urllib.request.pathname2url(os.path.abspath(path))
    try:
        m = sqlite3.connect(uri, uri=True)
    except sqlite3.Error as e:
        raise MylarImportError("Couldn't open mylar.db: %s" % e) from e
    try:
        ccols = [x[1] for x in m.execute("pragma table_info(comics)")]
        if "ComicID" not in ccols:
            raise MylarImportError("mylar.db has no series table; is it Mylar's database?")

        def col(name, cols, default="null"):
            return name if name in cols else default
        series = []
        for cid, name, year, pub, loc, have, total, st, url, typ, ver in m.execute(
                "select ComicID, ComicName, ComicYear, ComicPublisher, ComicLocation, Have, Total, %s, %s, %s, %s "
                "from comics" % (col("Status", ccols), "nullif(ComicImageURL, '')" if "ComicImageURL" in ccols
                                 else "null", col("Type", ccols), col("ComicVersion", ccols))):
            if not cid or not name:
                continue
            series.append(dict(comic_id=str(cid), name=name, year=year, publisher=pub, location=loc or None,
                               have=have, total=total, volume=_volume(m, cid, name, year, ver), status=st,
                               cover_url=url, format=MYLAR_FORMATS.get((typ or "").strip(), "issues")))
        cols = "IssueID, ComicID, %s, Issue_Number, Int_IssueNumber, Status, Location, IssueDate, ReleaseDate, %s"
        icols = [x[1] for x in m.execute("pragma table_info(issues)")]
        issues = [r[:9] + (0, 0, r[9]) for r in m.execute(
            "select %s from issues" % (cols % ("ComicName", "nullif(ImageURL, '')" if "ImageURL" in icols else "null")))]
        acols = [x[1] for x in m.execute("pragma table_info(annuals)")]
        if acols:
            # Mylar keeps the parent series in ComicName and the annual's own title ("JLA Annual") in ReleaseComicName
            name = ("coalesce(nullif(ReleaseComicName, ''), ComicName || ' Annual')" if "ReleaseComicName" in acols
                    else "ComicName || ' Annual'")
            deleted = ("case when Deleted is null or Deleted = 0 or Deleted = '' then 0 else 1 end"
                       if "Deleted" in acols else "0")
            issues += [r[:9] + (1, r[10], r[9]) for r in m.execute(
                "select %s, %s from annuals" % (cols % (name, "nullif(ImageURL, '')" if "ImageURL" in acols
                                                         else "null"), deleted))]
        issues = [(str(r[0]), str(r[1])) + tuple(r[2:]) for r in issues if r[0] and r[1]]
        return series, issues
    except sqlite3.Error as e:
        raise MylarImportError("Couldn't read mylar.db: %s" % e) from e
    finally:
        m.close()


# ---------- the import ------------------------------------------------------------------------------------------

def _plural(n, word):
    return "%d %s%s" % (n, word, "" if n == 1 else "s")


class MylarImport:
    def __init__(self, cat, journal, sources=None, library=None, cv=None, feed=None, find_fn=find):
        self.cat, self.journal, self.sources, self.library, self.cv = cat, journal, sources, library, cv
        self.feed, self.find_fn = feed, find_fn
        self.lock = threading.Lock()

    def suggested(self) -> dict:
        return {"folder": self.find_fn()}

    def run(self, folder) -> dict:
        if not isinstance(folder, str) or not folder.strip() or not os.path.isdir(folder.strip()):
            raise MylarImportError("That isn't a folder this computer can open")
        folder = os.path.normpath(folder.strip())
        db = os.path.join(folder, "mylar.db")
        if not os.path.isfile(db):
            raise MylarImportError("There's no mylar.db in %s: pick the folder Mylar keeps its data in" % folder)
        if not self.lock.acquire(blocking=False):
            raise MylarImportError("An import from Mylar is already running")
        try:
            return self._run(folder, db)
        finally:
            self.lock.release()

    def _run(self, folder, db):
        series, issues = read_db(db)  # before anything changes: a bad database leaves the app as it was
        notes = []
        ini = os.path.join(folder, "config.ini")
        if os.path.isfile(ini):
            cfg = read_config(ini)
        else:
            cfg = read_config(None)
            notes.append("No config.ini in that folder, so no library folder, ComicVine key or download sources")
        try:
            added, skipped, n_issues = self.cat.import_series(series, issues)
        except CatalogueError as e:
            raise MylarImportError("Couldn't add the series: %s" % e) from e
        batch = None
        if added:
            batch = self.journal.batch("import", "Imported %d series from Mylar (%s)" % (len(added), folder))
            self.journal.imported_many(batch, [(cid, loc or "") for cid, loc in added])
        out = dict(series=len(added), issues=n_issues, skipped=skipped, batch=batch, notes=notes,
                   library=self._library(cfg["library"]), comicvine=self._cv_key(cfg["comicvine_key"]))
        out.update(self._usenet(cfg))
        if self.library is not None and (added or out["library"]):
            self.library.wake()
        if self.feed is not None:
            self.feed.add("catalogue", "Imported %d series from Mylar (%s%s)" % (
                len(added), _plural(n_issues, "issue"),
                "; %d already here" % len(skipped) if skipped else ""))
        return out

    def _library(self, dirs) -> list:
        have = list(self.cat.settings_get("library_roots", []) or [])
        known = {os.path.normcase(os.path.normpath(d)) for d in have}
        new = [d for d in dirs if os.path.isdir(d) and os.path.normcase(os.path.normpath(d)) not in known]
        if new:
            self.cat.settings_set("library_roots", have + new)
        return new

    def _cv_key(self, key) -> str:
        if not key:
            return "none"
        if not comicvine.KEY.fullmatch(key):
            return "none"
        if self.cat.settings_get("comicvine_key", "") or (self.cv is not None and getattr(self.cv, "api_key", "")):
            return "kept"
        self.cat.settings_set("comicvine_key", key)
        if self.cv is not None:
            self.cv.api_key = key
        return "added"

    def _usenet(self, cfg) -> dict:
        if not cfg["sab"] and not cfg["indexers"]:
            return dict(usenet="none", sab=False, indexers=0)
        stored = self.sources.settings() if self.sources is not None else self.cat.settings_get("sources", {})
        cur = source_set.merged(stored)["usenet"]
        if cur["indexers"] or cur["sab"]["key"]:
            return dict(usenet="kept", sab=False, indexers=0)
        patch = {"usenet": {"enabled": True, "indexers": cfg["indexers"]}}
        if cfg["sab"]:
            patch["usenet"]["sab"] = cfg["sab"]
        try:
            new = source_set.apply(stored, patch)
        except ValueError:
            try:  # an indexer Mylar holds that the app can't take (a bad address): bring the rest
                ok = []
                for i in cfg["indexers"]:
                    try:
                        source_set.apply({}, {"usenet": {"indexers": [i]}})
                        ok.append(i)
                    except ValueError:
                        pass
                patch["usenet"]["indexers"] = ok
                new = source_set.apply(stored, patch)
            except ValueError:
                return dict(usenet="none", sab=False, indexers=0)
        self.cat.settings_set("sources", new)
        if self.sources is not None:
            self.sources.reload()
        return dict(usenet="added", sab=bool(cfg["sab"]), indexers=len(patch["usenet"]["indexers"]))
