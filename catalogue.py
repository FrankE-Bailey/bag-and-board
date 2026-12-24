"""The app's own catalogue of series and issues, kept in data/app.db.

While the app runs side by side with Mylar, the catalogue is copied from mylar.db (Mylar's rows win) and topped up
from ComicVine with issues Mylar doesn't know yet. Its query methods answer exactly as the mylar_db functions of the
same name do, so callers only change where they read from."""
import datetime
import json
import logging
import os
import sqlite3
import threading
import time

import comicvine
import mylar_db
import store

log = logging.getLogger(__name__)
ONGOING_WINDOW = 365  # days: a series with an issue dated this close to today is ongoing
ONGOING_EVERY = 7 * 86400.0  # how often ongoing series are checked on ComicVine
ENDED_EVERY = 90 * 86400.0
RETRY_FAILED = 86400.0  # a series whose last ComicVine check failed is tried again a day later
FAIL_STREAK = 3  # this many failed lookups in a row means ComicVine itself (or the key) is the problem

EXCLUDED = mylar_db.EXCLUDED
_CANDIDATE = "(location is null or location = '' or status = 'Wanted') and status not in (?, ?)"
# once the library index has run, "have" means a matched file that isn't a variant is on disk
_CANDIDATE_DISK = ("status not in (?, ?) and not exists (select 1 from files f where f.comic_id = issues.comic_id "
                   "and f.issue_id = issues.issue_id and f.annual = issues.annual and f.variant is null)")
MISSING_FILE = "Missing file"  # Mylar says Downloaded, but no file for it is on disk
WANTED = ("Wanted", "Snatched", MISSING_FILE)  # Snatched with no file: the grab never arrived, so still wanted
COLLECTED = ("trade", "gn", "hc")  # collected editions: matched and named as trades
FORMATS = ("issues", "trade", "oneshot", "gn", "hc")
TRADES_SETTINGS = ("off", "show", "collect")
TRADES_PER_PASS = 5  # series whose trades one refresh pass looks up on ComicVine
TRADES_EVERY = 30 * 86400  # how old a trades lookup gets before it is done again
MYLAR_FORMATS = {"TPB": "trade", "GN": "gn", "HC": "hc", "One-Shot": "oneshot"}  # anything else is issues
PAUSED = "Paused"  # a series status (Mylar's own value): out of Wanted and searches until resumed
DEAD_END = "Dead end"  # the last two searches found nothing: skipped by series searches for a while
DEAD_END_FOR = 14 * 86400.0
FILE_COLS = ("key", "path", "size", "mtime", "height", "comic_id", "issue_id", "annual", "how", "reason", "tags",
             "grp", "kind", "variant", "seen_at")


class CatalogueError(Exception):
    pass


class Catalogue:
    def __init__(self, path: str):
        self.path = path
        self._conn().close()  # create and migrate now, so a bad path fails at start-up

    def _conn(self):
        try:
            c = store.open_db(self.path)
        except store.StoreError as e:
            raise CatalogueError(str(e)) from e
        c.isolation_level = None  # transactions are begun and committed explicitly
        return c

    def _read(self, fn):
        c = self._conn()
        try:
            return fn(c)
        except sqlite3.Error as e:
            raise CatalogueError(str(e)) from e
        finally:
            c.close()

    # ---------- sync from Mylar ----------

    def sync_from_mylar(self, mylar_path: str) -> dict:
        """Copy Mylar's comics, issues and annuals in, in one transaction. On any error nothing changes."""
        try:
            m = mylar_db._connect(mylar_path)
        except mylar_db.MylarDbError as e:
            raise CatalogueError("Mylar database unreadable: %s" % e) from e
        try:
            series, issues = _read_mylar(m)
        except (sqlite3.Error, mylar_db.MylarDbError) as e:
            raise CatalogueError("Mylar database unreadable: %s" % e) from e
        finally:
            m.close()
        c = self._conn()
        try:
            c.execute("begin immediate")
            if c.execute("select 1 from meta where key = ?", (EDITED,)).fetchone():
                # checked inside the transaction, so a sync that started before the first edit can't land after it
                c.execute("rollback")
                raise CatalogueError("The catalogue has been edited here; Mylar's copy would overwrite the edits")
            c.executemany("""
                insert into series (comic_id, name, year, publisher, location, have, total, volume, status, cover_url)
                values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                on conflict(comic_id) do update set name = excluded.name, year = excluded.year,
                  publisher = excluded.publisher, location = excluded.location, have = excluded.have,
                  total = excluded.total, volume = excluded.volume, status = excluded.status,
                  cover_url = coalesce(nullif(series.cover_url, ''), excluded.cover_url),
                  source = null""", series)  # a series the app added is Mylar's once Mylar has it
            known = {s[0] for s in series}
            issues = [i for i in issues if i[1] in known]  # rows left behind by a series Mylar deleted
            c.executemany("""
                insert into issues (issue_id, comic_id, series_name, number, int_number, status, location,
                                    issue_date, release_date, annual, deleted, cover_url, source)
                values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'mylar')
                on conflict(issue_id, comic_id, annual) do update set series_name = excluded.series_name, number = excluded.number, int_number = excluded.int_number,
                  status = excluded.status, location = excluded.location, issue_date = excluded.issue_date,
                  release_date = excluded.release_date, deleted = excluded.deleted,
                  cover_url = coalesce(nullif(issues.cover_url, ''), excluded.cover_url),
                  source = 'mylar'""", issues)
            c.execute("create temp table seen_series (id text primary key)")
            c.executemany("insert or ignore into seen_series values (?)", [(s[0],) for s in series])
            c.execute("delete from series where comic_id not in (select id from seen_series) "
                      "and coalesce(source, '') != 'app'")  # the app's own series aren't Mylar's to delete
            c.execute("create temp table seen_issues (id text, cid text, annual integer, primary key (id, cid, annual))")
            c.executemany("insert or ignore into seen_issues values (?, ?, ?)", [(i[0], i[1], i[9]) for i in issues])
            c.execute("delete from issues where source = 'mylar' and not exists (select 1 from seen_issues s "
                      "where s.id = issues.issue_id and s.cid = issues.comic_id and s.annual = issues.annual)")
            c.execute("insert into meta (key, value) values ('mylar_synced_at', ?) "
                      "on conflict(key) do update set value = excluded.value", (repr(time.time()),))
            c.execute("commit")
            return {"series": len(series), "issues": len(issues)}
        except sqlite3.Error as e:
            if c.in_transaction:
                c.execute("rollback")
            raise CatalogueError(str(e)) from e
        finally:
            c.close()

    def import_formats(self, mylar_path: str) -> int:
        """Each series' format from Mylar's Type (read-only), for series whose format you haven't set. Writes only the
        format columns, so it runs on an edited catalogue too. Returns how many series it set."""
        try:
            m = mylar_db._connect(mylar_path)
            try:
                types = m.execute("select ComicID, Type from comics").fetchall()
            finally:
                m.close()
        except (sqlite3.Error, mylar_db.MylarDbError) as e:
            raise CatalogueError("Mylar database unreadable: %s" % e) from e

        def q(c):
            rows = [(MYLAR_FORMATS.get((t or "").strip(), "issues"), str(cid)) for cid, t in types]
            return sum(c.execute("update series set format = ?, format_source = 'mylar' where comic_id = ? "
                                 "and coalesce(format_source, 'mylar') = 'mylar'", r).rowcount for r in rows)
        return self._write(q)

    # ---------- edits (switchover position 3; editing.Editor is the only caller) ----------

    def _write(self, fn):
        """fn(c) in one immediate transaction; CatalogueError on any database error, and nothing changes."""
        c = self._conn()
        try:
            c.execute("begin immediate")
            out = fn(c)
            c.execute("commit")
            return out
        except sqlite3.Error as e:
            raise CatalogueError(str(e)) from e
        finally:
            if c.in_transaction:
                c.execute("rollback")
            c.close()

    def set_issue_status(self, comic_id: str, keys: list, status: str, journal=None) -> list:
        """Mark issues (issue_id, annual) Wanted or Skipped. Only issues whose meaning flips are written: one with
        a file is left alone, and Snatched or Downloaded-with-no-file already mean Wanted, Ignored and Archived
        already mean Skipped. Returns one change (old and new status) per row written. journal(c, changes), if
        given, records them in the same transaction, so an edit never lands without its undo."""
        if status not in ("Wanted", "Skipped"):
            raise CatalogueError("status must be Wanted or Skipped")

        def q(c):
            indexed = _indexed(c)
            changes = []
            for iid, a in keys:
                a = 1 if a else 0
                r = c.execute("select status, location, series_name, number from issues "
                              "where comic_id = ? and issue_id = ? and annual = ?", (comic_id, iid, a)).fetchone()
                if r is None:
                    raise CatalogueError("No issue %s in this series" % iid)
                old, loc, name, num = r
                if indexed:
                    has = c.execute("select 1 from files where comic_id = ? and issue_id = ? and annual = ? "
                                    "and variant is null", (comic_id, iid, a)).fetchone() is not None
                else:
                    has = _mylar_has(old, loc)
                if has or _meaning(old) == status:
                    continue
                c.execute("update issues set status = ? where comic_id = ? and issue_id = ? and annual = ?",
                          (status, comic_id, iid, a))
                changes.append(dict(kind="issue", comic_id=comic_id, issue_id=iid, annual=a, field="status",
                                    old=old, new=status, label="%s #%s" % (name, num)))
            if changes:
                _mark_edited(c)
                if journal is not None:
                    journal(c, changes)
            return changes
        return self._write(q)

    def set_series_fields(self, comic_id: str, fields: dict, journal=None) -> list:
        """Change a series' name, year, publisher, location, status ('Paused' or 'Active') or skip_annuals.
        A new name also goes on its main-run issues that carried the old one. Returns one change per field."""
        def q(c):
            r = c.execute("select %s from series where comic_id = ?" % ", ".join(SERIES_FIELDS), (comic_id,)).fetchone()
            if r is None:
                raise CatalogueError("No such series")
            cur = dict(zip(SERIES_FIELDS, r))
            label = "%s (%s)" % (cur["name"], cur["year"]) if cur["year"] else cur["name"]
            changes = []
            for f, v in fields.items():
                if f not in SERIES_FIELDS:
                    raise CatalogueError("%s can't be edited" % f)
                if f == "skip_annuals":
                    v = 1 if v else 0
                if cur[f] == v:
                    continue
                _set_series_field(c, comic_id, f, cur[f], v)
                changes.append(dict(kind="series", comic_id=comic_id, field=f, old=cur[f], new=v, label=label))
                if f == "format" and cur["format_source"] != "you":  # set by hand: Mylar's import leaves it be
                    _set_series_field(c, comic_id, "format_source", cur["format_source"], "you")
                    changes.append(dict(kind="series", comic_id=comic_id, field="format_source",
                                        old=cur["format_source"], new="you", label=label))
            if changes:
                _mark_edited(c)
                if journal is not None:
                    journal(c, changes)
            return changes
        return self._write(q)

    def revert_edit(self, change: dict):
        """Put one change's old value back, if the value is still the one the edit wrote. Otherwise leave it and
        say so. None when reverted."""
        return self.revert_edits([change])[0]

    def revert_edits(self, changes: list) -> list:
        """revert_edit for many changes in one transaction (a bulk edit's undo). One result per change."""
        return self._write(lambda c: [_revert_one(c, ch) for ch in changes])

    def add_series(self, comic_id: str, name: str, year, publisher, location, cover_url) -> None:
        """A series the app adds itself (switchover position 3), from ComicVine. Its issues come from
        add_cv_issues. Raises CatalogueError if the catalogue already has it."""
        def q(c):
            if c.execute("select 1 from series where comic_id = ?", (comic_id,)).fetchone():
                raise CatalogueError("%s is already in the catalogue" % name)
            c.execute("insert into series (comic_id, name, year, publisher, location, have, total, status, cover_url, "
                      "source) values (?, ?, ?, ?, ?, 0, 0, 'Active', ?, 'app')",
                      (comic_id, name, str(year) if year else None, publisher, location, cover_url))
        self._read(q)

    # ---------- ComicVine top-up ----------

    def add_cv_issues(self, comic_id: str, issues: list, now: float) -> int:
        """Add ComicVine's issues that the catalogue doesn't have yet (as Wanted), fill empty cover URLs, and
        mark the series refreshed. Rows that are already there keep everything else. Returns how many were added."""
        c = self._conn()
        try:
            c.execute("begin immediate")
            r = c.execute("select name, status from series where comic_id = ?", (comic_id,)).fetchone()
            if r is None:
                c.execute("rollback")
                return 0
            status = "Skipped" if r[1] == PAUSED else "Wanted"  # a refresh racing a pause adds nothing wanted
            added = 0
            for i in issues:
                cur = c.execute("""
                    insert into issues (issue_id, comic_id, series_name, number, int_number, status, location,
                                        issue_date, release_date, annual, deleted, cover_url, source)
                    values (?, ?, ?, ?, ?, ?, null, ?, ?, 0, 0, ?, 'comicvine')
                    on conflict(issue_id, comic_id, annual) do nothing""",
                    (i["issue_id"], comic_id, r[0], i["number"], comicvine.int_number(i["number"]), status,
                     i.get("cover_date"), i.get("store_date"), i.get("cover_url")))
                if cur.rowcount:
                    added += 1
                elif i.get("cover_url"):
                    # ComicVine's word wins: it lists an upcoming issue with a placeholder, then the real cover
                    c.execute("update issues set cover_url = ? where issue_id = ? and comic_id = ? and annual = 0",
                              (i["cover_url"], i["issue_id"], comic_id))
            c.execute("update series set cv_refreshed_at = ?, cv_error = null where comic_id = ?", (now, comic_id))
            c.execute("commit")
            return added
        except sqlite3.Error as e:
            if c.in_transaction:
                c.execute("rollback")
            raise CatalogueError(str(e)) from e
        finally:
            c.close()

    def cv_failed(self, comic_id: str, now: float, message: str):
        """Record a failed ComicVine refresh; the series waits its usual interval before the next try."""
        def q(c):
            c.execute("update series set cv_refreshed_at = ?, cv_error = ? where comic_id = ?",
                      (now, message, comic_id))
        self._read(q)

    def due_for_refresh(self, now: float, today: str, limit: int) -> list:
        """Series due a ComicVine check: never checked first, then the longest ago. Ongoing series are due
        weekly, the rest every 90 days. Series paused in Mylar are left alone, as Mylar leaves them."""
        def q(c):
            t = datetime.date.fromisoformat(today)
            lo = (t - datetime.timedelta(days=ONGOING_WINDOW)).isoformat()
            hi = (t + datetime.timedelta(days=ONGOING_WINDOW)).isoformat()
            ongoing = set()
            for cid, idate, rdate in c.execute("select comic_id, issue_date, release_date from issues"):
                d = mylar_db._effective_date(rdate, idate)
                if d is not None and lo <= d <= hi:
                    ongoing.add(cid)
            due = []
            for cid, at, err in c.execute("select comic_id, cv_refreshed_at, cv_error from series "
                                          "where status is null or status != 'Paused' "
                                          "order by cv_refreshed_at is not null, cv_refreshed_at, comic_id"):
                every = RETRY_FAILED if err else (ONGOING_EVERY if cid in ongoing else ENDED_EVERY)
                if at is None or now - at >= every:
                    due.append(cid)
                    if len(due) >= limit:
                        break
            return due
        return self._read(q)

    def counts(self) -> dict:
        return self._read(lambda c: {"series": c.execute("select count(*) from series").fetchone()[0],
                                     "issues": c.execute("select count(*) from issues").fetchone()[0]})

    def series_detail(self, comic_id: str):
        """What the edit controls show: the series' details and its pause and skip-annuals flags."""
        def q(c):
            r = c.execute("select comic_id, name, year, publisher, location, status, skip_annuals, format, trades "
                          "from series where comic_id = ?", (comic_id,)).fetchone()
            if r is None:
                return None
            return dict(comic_id=r[0], name=r[1], year=r[2], publisher=r[3], location=r[4],
                        paused=r[5] == PAUSED, skip_annuals=bool(r[6]), format=r[7], trades=r[8])
        return self._read(q)

    def series_label(self, comic_id: str) -> str:
        def q(c):
            r = c.execute("select name, year from series where comic_id = ?", (comic_id,)).fetchone()
            return ("%s (%s)" % r) if r and r[1] else (r[0] if r else comic_id)
        return self._read(q)

    def synced_at(self):
        def q(c):
            r = c.execute("select value from meta where key = 'mylar_synced_at'").fetchone()
            return float(r[0]) if r else None
        return self._read(q)

    # ---------- queries (same answers as mylar_db) ----------

    def list_series(self, mode: str, annuals_on: bool, today: str) -> list:
        def q(c):
            counts = {}
            for i in _missing(c, None, "all", annuals_on, today):
                counts.setdefault(i["comic_id"], [0, 0])[0] += 1
            for i in _missing(c, None, "wanted", annuals_on, today):  # leaves out paused series, skipped annuals
                counts[i["comic_id"]][1] += 1
            out = []
            for cid, name, year, pub, have, total in c.execute(
                    "select comic_id, name, year, publisher, have, total from series order by rowid"):
                missing, wanted = counts.get(cid, (0, 0))
                if (wanted if mode == "wanted" else missing) > 0:
                    out.append(dict(comic_id=cid, name=name, year=year, publisher=pub,
                                    have=have, total=total, missing=missing, wanted=wanted))
            return out
        return self._read(q)

    def missing_issues(self, comic_id: str, mode: str, annuals_on: bool, today: str, now=None) -> list:
        """As mylar_db's, plus: an issue searched twice in a row with nothing found shows "Dead end" with
        retry_after (epoch seconds), until 14 days after the latest of those searches."""
        now = time.time() if now is None else now

        def q(c):
            out = _missing(c, comic_id, mode, annuals_on, today)
            _mark_dead_ends(c, comic_id, out, now)
            vol = _volume(c, comic_id)
            shape = _shape(c, comic_id)
            for i in out:
                i["volume"] = None if i["annual"] else vol  # an annual's run is numbered on its own
                _with_shape(i, shape)
            return out
        return self._read(q)

    def downloaded_issues(self, comic_id, annuals_on: bool) -> list:
        def q(c):
            folders = dict(c.execute("select comic_id, location from series"))
            where = "location is not null and location != '' and status in ('Downloaded', 'Archived')"
            args = []
            if comic_id is not None:
                where += " and comic_id = ?"
                args.append(comic_id)
            cols = "issue_id, comic_id, series_name, number, issue_date, release_date, status, location"
            rows = [(r, False) for r in c.execute(
                "select %s from issues where %s and annual = 0 order by comic_id, int_number" % (cols, where), args)]
            if annuals_on:
                rows += [(r, True) for r in c.execute(
                    "select %s from issues where %s and annual = 1 and deleted = 0 order by comic_id, int_number"
                    % (cols, where), args)]
            vol = _volume(c, comic_id) if comic_id is not None else None
            out = []
            for (iid, cid, name, num, idate, rdate, status, loc), annual in rows:
                d = mylar_db._effective_date(rdate, idate)
                folder = folders.get(cid)
                i = dict(issue_id=iid, comic_id=cid, series=name, number=str(num),
                         year=int(d[:4]) if d else None, status=status, annual=annual,
                         path=os.path.join(folder, loc) if folder else None)
                if comic_id is not None:
                    i["volume"] = None if annual else vol
                out.append(i)
            return out
        return self._read(q)

    def sibling_trades(self, comic_id: str, today: str) -> list:
        """The Wanted issues of the other one-book trades of this one's parent series (same name before the ":",
        same publisher), so one search can fill them all. Empty unless this series is a one-book trade."""
        import trades

        def q(c):
            shape = _shape(c, comic_id)
            if shape["format"] not in COLLECTED or shape["count"] != 1:
                return []
            me = c.execute("select name, publisher from series where comic_id = ?", (comic_id,)).fetchone()
            key = trades.parent_key(me[0])
            if key is None:
                return []
            out = []
            for cid, name, pub in c.execute("select comic_id, name, publisher from series where comic_id != ? "
                                            "and format in ('trade', 'gn', 'hc') order by rowid", (comic_id,)).fetchall():
                if trades.parent_key(name) != key or (pub or "").lower() != (me[1] or "").lower():
                    continue
                sh = _shape(c, cid)
                if sh["count"] != 1:
                    continue
                for i in _missing(c, cid, "wanted", True, today):
                    if not i["annual"]:
                        i["volume"] = None
                        out.append(_with_shape(i, sh))
            return out
        return self._read(q)

    def set_trade_volume(self, comic_id: str, issue_id: str, volume: int):
        """A one-book trade's own volume number ("Vol. 05 - Lost In The Plot"), as read from the file filed for it."""
        def q(c):
            c.execute("update issues set trade_volume = ? where comic_id = ? and issue_id = ? and annual = 0",
                      (int(volume), comic_id, issue_id))
        self._read(q)

    def set_series_format(self, comic_id: str, fmt: str, source: str):
        if fmt not in FORMATS:
            raise CatalogueError("Unknown format %r" % fmt)
        self._read(lambda c: c.execute("update series set format = ?, format_source = ? where comic_id = ?",
                                       (fmt, source, comic_id)))

    def set_series_trades(self, comic_id: str, value: str):
        if value not in TRADES_SETTINGS:
            raise CatalogueError("Trades is off, show or collect")
        self._read(lambda c: c.execute("update series set trades = ? where comic_id = ?", (value, comic_id)))

    def hide_trade(self, comic_id: str, volume_id: str, hidden: bool):
        """Hide (or show again) a ComicVine trade in this series' Trades strip; a hidden one is never collected."""
        def q(c):
            if hidden:
                c.execute("insert or ignore into hidden_trades (comic_id, volume_id) values (?, ?)", (comic_id, volume_id))
            else:
                c.execute("delete from hidden_trades where comic_id = ? and volume_id = ?", (comic_id, volume_id))
        self._read(q)

    def save_trade_lookup(self, comic_id: str, volumes: list, now: float):
        """What ComicVine has as this series' trades, kept until the next lookup."""
        def q(c):
            c.execute("delete from series_trades where comic_id = ?", (comic_id,))
            c.executemany("insert or replace into series_trades (comic_id, volume_id, name, start_year, issues, "
                          "cover_url, deck) values (?, ?, ?, ?, ?, ?, ?)",
                          [(comic_id, v["volume_id"], v.get("name"), v.get("start_year"), v.get("issues"),
                            v.get("cover_url"), v.get("deck")) for v in volumes])
            c.execute("update series set trades_checked_at = ? where comic_id = ?", (now, comic_id))
        self._read(q)

    def collect_series(self) -> list:
        """comic_ids of the series whose Trades setting is Collect."""
        return self._read(lambda c: [r[0] for r in c.execute(
            "select comic_id from series where trades = 'collect' and format = 'issues' order by comic_id")])

    def trades_due(self, now: float, limit: int) -> list:
        """Issue series whose trades setting isn't off and whose ComicVine trades lookup is TRADES_EVERY days old
        or never done: {comic_id, name, publisher, year, last_year}."""
        def q(c):
            rows = c.execute("select comic_id, name, publisher, year from series where trades != 'off' "
                             "and format = 'issues' and (status is null or status != 'Paused') "
                             "and (trades_checked_at is null or ? - trades_checked_at >= ?) "
                             "order by trades_checked_at is not null, trades_checked_at, comic_id limit ?",
                             (now, TRADES_EVERY, limit)).fetchall()
            out = []
            for cid, name, pub, year in rows:
                last = c.execute("select max(substr(coalesce(issue_date, release_date), 1, 4)) from issues "
                                 "where comic_id = ? and annual = 0", (cid,)).fetchone()[0]
                out.append(dict(comic_id=cid, name=name, publisher=pub, year=year,
                                last_year=int(last) if last and last.isdigit() else None))
            return out
        return self._read(q)

    def trades_of(self, comic_id: str):
        """The Trades strip: {setting, in_catalogue, on_comicvine, hidden}; None for an unknown series. In the
        catalogue: trades whose parent is this series (trades.pick_parent), with have/wanted counts. On ComicVine:
        the last lookup's trades not in the catalogue and not hidden."""
        import trades

        def q(c):
            me = c.execute("select trades from series where comic_id = ?", (comic_id,)).fetchone()
            if me is None:
                return None
            every = [dict(comic_id=r[0], name=r[1], year=r[2], publisher=r[3], format=r[4], cover_url=r[5])
                     for r in c.execute("select comic_id, name, year, publisher, format, cover_url from series")]
            parents = [t for t in every if t["format"] == "issues"]  # a numbered trade run is never a parent
            from_disk = _indexed(c)
            mine = []
            for t in every:
                if t["format"] not in COLLECTED or trades.parent_key(t["name"]) is None:
                    continue
                if trades.pick_parent(t, parents) != comic_id:
                    continue
                have = wanted = 0
                for iid, status, loc, vol in c.execute("select issue_id, status, location, trade_volume from issues "
                                                       "where comic_id = ? and annual = 0", (t["comic_id"],)).fetchall():
                    on_disk = c.execute("select 1 from files where comic_id = ? and issue_id = ? and annual = 0 "
                                        "and variant is null", (t["comic_id"], iid)).fetchone() is not None
                    got = on_disk or (not from_disk and _mylar_has(status, loc))
                    have += got
                    wanted += (not got) and _meaning(status) == "Wanted"
                vols = [r[0] for r in c.execute("select trade_volume from issues where comic_id = ? and annual = 0 "
                                                "and trade_volume is not null", (t["comic_id"],))]
                mine.append(dict(t, have=have, wanted=wanted, trade_volume=min(vols) if vols else None))
            mine.sort(key=lambda t: (t["trade_volume"] is None, t["trade_volume"] or 0, str(t["year"] or "")))
            known = {t["comic_id"] for t in every}
            hidden = {r[0] for r in c.execute("select volume_id from hidden_trades where comic_id = ?", (comic_id,))}
            found = [dict(volume_id=r[0], name=r[1], start_year=r[2], issues=r[3], cover_url=r[4], deck=r[5])
                     for r in c.execute("select volume_id, name, start_year, issues, cover_url, deck from series_trades "
                                        "where comic_id = ? order by start_year, name", (comic_id,))
                     if r[0] not in known]
            return dict(setting=me[0], in_catalogue=mine, on_comicvine=[v for v in found if v["volume_id"] not in hidden],
                        hidden=len(hidden), hidden_trades=[v for v in found if v["volume_id"] in hidden])
        return self._read(q)

    def series_formats(self) -> dict:
        """comic_id -> format, for every series."""
        return self._read(lambda c: dict(c.execute("select comic_id, format from series").fetchall()))

    def fill_trade_volumes(self, vols: list):
        """(comic_id, issue_id, volume) read from the library's files: set where the catalogue has none yet."""
        self._read(lambda c: c.executemany(
            "update issues set trade_volume = ? where comic_id = ? and issue_id = ? and annual = 0 "
            "and trade_volume is null", [(int(v), cid, iid) for cid, iid, v in vols]))

    def series_shape(self, comic_id: str) -> dict:
        """What reading a file for this series needs: its format, issue count (annuals aside) and name."""
        return self._read(lambda c: _shape(c, comic_id))

    def comics_info(self) -> dict:
        return self._read(lambda c: {
            cid: dict(comic_id=cid, name=name, year=year, publisher=pub, have=have, total=total)
            for cid, name, year, pub, have, total in
            c.execute("select comic_id, name, year, publisher, have, total from series order by rowid")})

    def series_volume(self, comic_id: str):
        return self._read(lambda c: _volume(c, comic_id))

    def comic_for_issue(self, issue_id: str):
        def q(c):
            # as mylar_db: the issues table first, then annuals
            r = c.execute("select comic_id from issues where issue_id = ? order by annual limit 1",
                          (issue_id,)).fetchone()
            return r[0] if r else None
        return self._read(q)

    def comic_location(self, comic_id: str):
        """The series folder issues are filed into, or None."""
        def q(c):
            r = c.execute("select location from series where comic_id = ?", (comic_id,)).fetchone()
            return str(r[0]) if r and r[0] else None
        return self._read(q)

    def filing_info(self, comic_id: str, issue_id: str, annual: int):
        """What filing an issue needs: its series name (an annual's own, "Batman Annual"), number, cover year and
        date (the library names files by cover year, falling back to the store date), and the series' publisher,
        name, start year, volume and folder. None when the issue isn't in the catalogue."""
        def q(c):
            r = c.execute("""
                select i.series_name, i.number, i.issue_date, i.release_date, s.volume, s.publisher, s.name, s.year,
                       s.location, i.trade_volume
                from issues i join series s on s.comic_id = i.comic_id
                where i.comic_id = ? and i.issue_id = ? and i.annual = ?""",
                          (comic_id, issue_id, 1 if annual else 0)).fetchone()
            if r is None:
                return None
            name, number, idate, rdate, volume, pub, sname, syear, loc, tvol = r
            date = next((d for d in (idate, rdate) if mylar_db._valid(d)), None)
            out = dict(series=name or sname, number=str(number), year=int(date[:4]) if date else None,
                       cover_date=date, volume=volume, publisher=pub, series_name=sname,
                       start_year=str(syear) if syear else None, location=str(loc) if loc else None, annual=annual,
                       trade_volume=tvol)
            return _with_shape(out, _shape(c, comic_id))
        return self._read(q)

    def record_searches(self, comic_id: str, outcomes, now: float):
        """[(issue_id, annual, found)] from one finished search."""
        self._read(lambda c: c.executemany(
            "insert into searches (comic_id, issue_id, annual, searched_at, found) values (?, ?, ?, ?, ?)",
            [(comic_id, iid, 1 if a else 0, now, 1 if found else 0) for iid, a, found in outcomes]))

    # ---------- the library index ----------

    def index_inputs(self):
        """(series rows, issue rows, assignments) as library_index.SeriesIndex.build takes them."""
        def q(c):
            series = c.execute("select comic_id, name, location, format from series").fetchall()
            issues = c.execute("select comic_id, issue_id, annual, number, issue_date, release_date, location "
                               "from issues").fetchall()
            assigned = {k: (cid, iid, a) for k, cid, iid, a in
                        c.execute("select key, comic_id, issue_id, annual from assignments")}
            return series, issues, assigned
        return self._read(q)

    def replace_files(self, rows: list, finished_at: float):
        """The whole index, swapped in at once: readers see the old one or the new one, never half."""
        def q(c):
            c.execute("begin immediate")
            try:
                c.execute("delete from files")
                c.executemany("insert into files (%s) values (%s)" % (", ".join(FILE_COLS), ", ".join("?" * len(FILE_COLS))),
                              [_file_values(r) for r in rows])
                c.execute("insert into meta (key, value) values ('library_indexed_at', ?) "
                          "on conflict(key) do update set value = excluded.value", (str(finished_at),))
                c.execute("commit")
            except BaseException:
                c.execute("rollback")
                raise
        self._read(q)

    def upsert_file(self, row: dict):
        def q(c):
            c.execute("insert or replace into files (%s) values (%s)" % (", ".join(FILE_COLS), ", ".join("?" * len(FILE_COLS))),
                      _file_values(row))
        self._read(q)

    def delete_files(self, keys):
        def q(c):
            c.executemany("delete from files where key = ?", [(k,) for k in keys])
        self._read(q)

    def files(self) -> list:
        def q(c):
            out = []
            for r in c.execute("select %s from files" % ", ".join(FILE_COLS)):
                d = dict(zip(FILE_COLS, r))
                d["tags"] = json.loads(d["tags"]) if d["tags"] else []
                out.append(d)
            return out
        return self._read(q)

    def library_indexed(self) -> bool:
        """Whether the library index has ever finished a pass: until then, counts come from Mylar's record."""
        return self._read(_indexed)

    def indexed_at(self):
        def q(c):
            r = c.execute("select value from meta where key = 'library_indexed_at'").fetchone()
            return float(r[0]) if r else None
        return self._read(q)

    def set_assignment(self, key: str, comic_id: str, issue_id: str, annual: int):
        self._read(lambda c: c.execute(
            "insert or replace into assignments (key, comic_id, issue_id, annual) values (?, ?, ?, ?)",
            (key, comic_id, issue_id, 1 if annual else 0)))

    def issue_key(self, issue_id: str):
        """(comic_id, annual) of an issue, the issues table first as comic_for_issue does, or None."""
        def q(c):
            r = c.execute("select comic_id, annual from issues where issue_id = ? order by annual limit 1",
                          (issue_id,)).fetchone()
            return (r[0], r[1]) if r else None
        return self._read(q)

    def has_issue(self, comic_id: str, issue_id: str, annual: int) -> bool:
        return self._read(lambda c: c.execute(
            "select 1 from issues where comic_id = ? and issue_id = ? and annual = ?",
            (comic_id, issue_id, 1 if annual else 0)).fetchone() is not None)

    def issue_info(self) -> dict:
        """(comic_id, issue_id, annual) -> series, number, year, status: for listing files by issue."""
        def q(c):
            out = {}
            for cid, iid, a, name, num, status, idate, rdate, deleted in c.execute(
                    "select comic_id, issue_id, annual, series_name, number, status, issue_date, release_date, deleted "
                    "from issues"):
                d = mylar_db._effective_date(rdate, idate)
                out[(cid, iid, a)] = dict(series=name, number=str(num), year=int(d[:4]) if d else None, status=status,
                                          deleted=bool(deleted))
            return out
        return self._read(q)

    # ---------- read models for the interface ----------

    def shelf(self, today: str, annuals_on: bool) -> list:
        """One row per series for the library home: total out, have, digital, wanted, scans, ongoing."""
        def q(c):
            from_disk = _indexed(c)
            files = _files_by_issue(c, None)
            wanted = {}
            for i in _missing(c, None, "wanted", annuals_on, today):
                wanted[i["comic_id"]] = wanted.get(i["comic_id"], 0) + 1
            lo, hi = _window(today)
            counts = {}
            for cid, iid, a, status, loc, idate, rdate in _issue_rows(c, None, annuals_on):
                n = counts.setdefault(cid, dict(total=0, have=0, digital=0, scans=0, ongoing=False))
                d = mylar_db._effective_date(rdate, idate)
                if d is not None and lo <= d <= hi:
                    n["ongoing"] = True
                if d is not None and d > today:
                    continue
                n["total"] += 1
                mine = files.get((cid, iid, a), ([], 0))[0]
                if from_disk:
                    if mine:
                        n["have"] += 1
                        kinds = {f["kind"] for f in mine}
                        n["digital"] += "digital" in kinds
                        n["scans"] += kinds == {"scan"}
                elif _mylar_has(status, loc):
                    n["have"] += 1
            out = []
            for cid, name, year, pub, status, skip, fmt, trades in c.execute(
                    "select comic_id, name, year, publisher, status, skip_annuals, format, trades from series "
                    "order by rowid"):
                n = counts.get(cid, dict(total=0, have=0, digital=0, scans=0, ongoing=False))
                out.append(dict(comic_id=cid, name=name, year=year, publisher=pub, status=status,
                                paused=status == PAUSED, skip_annuals=bool(skip), format=fmt, trades=trades,
                                wanted=wanted.get(cid, 0), **n))
            return out
        return self._read(q)

    def gallery(self, comic_id: str, today: str, annuals_on: bool, now=None) -> list:
        """Every issue of a series, issues then annuals, with its status, files, best file and variant count."""
        now = time.time() if now is None else now

        def q(c):
            from_disk = _indexed(c)
            files = _files_by_issue(c, comic_id)
            dead = _dead_end_history(c, comic_id)
            skip = c.execute("select skip_annuals from series where comic_id = ?", (comic_id,)).fetchone()
            skip_annuals = bool(skip and skip[0])
            shape = _shape(c, comic_id)
            vols = dict(c.execute("select issue_id, trade_volume from issues where comic_id = ? and annual = 0 "
                                  "and trade_volume is not null", (comic_id,)).fetchall())
            out = []
            for r, annual in _gallery_rows(c, comic_id, annuals_on):
                iid, cid, num, status, loc, idate, rdate, source = r
                a = 1 if annual else 0
                mine, variants = files.get((cid, iid, a), ([], 0))
                d = mylar_db._effective_date(rdate, idate)
                i = dict(issue_id=iid, comic_id=cid, annual=annual, number=str(num), year=int(d[:4]) if d else None,
                         cover_date=idate or None, release_date=rdate or None, source=source,
                         files=mine, best=_best(mine), variants=variants, retry_after=None,
                         format="issues" if annual else shape["format"], count=shape["count"],
                         trade_volume=None if annual else vols.get(iid))
                i["status"] = _issue_status(status, loc, mine, d, today, from_disk)
                if annual and skip_annuals and i["status"] in _SEARCHABLE:
                    i["status"] = "Skipped"
                if i["status"] in _SEARCHABLE:
                    retry = _dead_until(dead.get((cid, iid, a), []), now)
                    if retry is not None:
                        i["status"], i["retry_after"] = DEAD_END, retry
                out.append(i)
            return out
        return self._read(q)

    def dead_ends(self, today: str, annuals_on: bool, now=None) -> list:
        """Every dead end in every series, with how many times it has been searched."""
        now = time.time() if now is None else now

        def q(c):
            items = _missing(c, None, "all", annuals_on, today)
            _mark_dead_ends(c, None, items, now)
            names = dict(c.execute("select comic_id, name from series"))
            searched = {(cid, iid, a): n for cid, iid, a, n in c.execute(
                "select comic_id, issue_id, annual, count(*) from searches group by comic_id, issue_id, annual")}
            return [dict(comic_id=i["comic_id"], series=names.get(i["comic_id"], i["series"]), issue_id=i["issue_id"],
                         annual=i["annual"], number=i["number"], year=i["year"], retry_after=i["retry_after"],
                         searched=searched.get((i["comic_id"], i["issue_id"], 1 if i["annual"] else 0), 0))
                    for i in items if i["status"] == DEAD_END]
        return self._read(q)

    def issue_cover_url(self, comic_id: str, issue_id: str, annual) -> str:
        def q(c):
            r = c.execute("select cover_url from issues where comic_id = ? and issue_id = ? and annual = ?",
                          (comic_id, issue_id, 1 if annual else 0)).fetchone()
            return r[0] if r and r[0] else None
        return self._read(q)

    def series_cover_url(self, comic_id: str) -> str:
        def q(c):
            r = c.execute("select cover_url from series where comic_id = ?", (comic_id,)).fetchone()
            return r[0] if r and r[0] else None
        return self._read(q)

    def settings_get(self, key: str, default):
        def q(c):
            r = c.execute("select value from meta where key = ?", ("setting:" + key,)).fetchone()
            return json.loads(r[0]) if r else default
        return self._read(q)

    def cv_issue_cached(self, issue_id: str):
        r = self._read(lambda c: c.execute("select json from cv_issue_details where issue_id = ?",
                                           (str(issue_id),)).fetchone())
        return json.loads(r[0]) if r else None

    def cache_cv_issue(self, issue_id: str, details: dict, now: float):
        self._read(lambda c: c.execute(
            "insert into cv_issue_details (issue_id, json, fetched_at) values (?, ?, ?) on conflict(issue_id) do "
            "update set json = excluded.json, fetched_at = excluded.fetched_at", (str(issue_id), json.dumps(details), now)))

    def tag_later_add(self, comic_id: str, issue_id: str, annual, path: str, now: float):
        """A filed CBZ whose ComicInfo.xml waits for ComicVine's details."""
        self._read(lambda c: c.execute(
            "insert into tag_later (comic_id, issue_id, annual, path, at) values (?, ?, ?, ?, ?) on conflict "
            "(comic_id, issue_id, annual) do update set path = excluded.path, at = excluded.at",
            (str(comic_id), str(issue_id), 1 if annual else 0, path, now)))

    def tag_later_take(self, limit: int) -> list:
        return self._read(lambda c: [dict(comic_id=a, issue_id=b, annual=n, path=p) for a, b, n, p in c.execute(
            "select comic_id, issue_id, annual, path from tag_later order by at limit ?", (limit,))])

    def tag_later_done(self, comic_id: str, issue_id: str, annual):
        self._read(lambda c: c.execute("delete from tag_later where comic_id = ? and issue_id = ? and annual = ?",
                                       (str(comic_id), str(issue_id), 1 if annual else 0)))

    def settings_set(self, key: str, value):
        self._read(lambda c: c.execute(
            "insert into meta (key, value) values (?, ?) on conflict(key) do update set value = excluded.value",
            ("setting:" + key, json.dumps(value))))


EDITED = "setting:catalogue_edited"  # set by the first edit; from then on the Mylar sync refuses to run
SERIES_FIELDS = ("name", "year", "publisher", "location", "status", "skip_annuals", "format", "format_source", "trades")
FIELD_NAMES = dict(name="name", year="start year", publisher="publisher", location="folder", status="pause",
                   skip_annuals="skip annuals setting", format="format", format_source="format source",
                   trades="trades setting")


def _meaning(status) -> str:
    """What a stored status means for an issue with no file: Downloaded with no file is a missing file, wanted."""
    return "Wanted" if status in WANTED or status == "Downloaded" else "Skipped"


def _mark_edited(c):
    c.execute("insert into meta (key, value) values (?, 'true') on conflict(key) do update set value = 'true'",
              (EDITED,))


def _set_series_field(c, comic_id, field, old, new):
    c.execute("update series set %s = ? where comic_id = ?" % field, (new, comic_id))
    if field == "name":  # filing names files from the issues' series name; annuals keep their own
        c.execute("update issues set series_name = ? where comic_id = ? and annual = 0 and series_name = ?",
                  (new, comic_id, old))


def _revert_one(c, change):
    if change["kind"] == "issue":
        key = (change["comic_id"], change["issue_id"], change["annual"])
        r = c.execute("select status from issues where comic_id = ? and issue_id = ? and annual = ?", key).fetchone()
        if r is None or r[0] != change["new"]:
            return "%s has changed since; left as it is" % change["label"]
        c.execute("update issues set status = ? where comic_id = ? and issue_id = ? and annual = ?",
                  (change["old"],) + key)
        return None
    f = change["field"]
    if f not in SERIES_FIELDS:
        return "Can't undo a change to %s" % f
    r = c.execute("select %s from series where comic_id = ?" % f, (change["comic_id"],)).fetchone()
    if r is None or r[0] != change["new"]:
        return "The %s of %s has changed since; left as it is" % (FIELD_NAMES[f], change["label"])
    _set_series_field(c, change["comic_id"], f, change["new"], change["old"])
    return None


_SEARCHABLE = ("Wanted", MISSING_FILE)
HAVE, HAVE_DIGITAL, HAVE_SCAN, NOT_OUT = "Have", "Have digital", "Have scan", "Not out yet"


def _window(today):
    t = datetime.date.fromisoformat(today)
    return ((t - datetime.timedelta(days=ONGOING_WINDOW)).isoformat(),
            (t + datetime.timedelta(days=ONGOING_WINDOW)).isoformat())


def _mylar_has(status, location) -> bool:
    """Mylar's own idea of have, used until the library index has run."""
    return status == "Archived" or (status == "Downloaded" and bool(location))


def _issue_rows(c, comic_id, annuals_on):
    where, args = ("" if comic_id is None else " and comic_id = ?"), ([] if comic_id is None else [comic_id])
    cols = "comic_id, issue_id, annual, status, location, issue_date, release_date"
    rows = c.execute("select %s from issues where annual = 0%s" % (cols, where), args).fetchall()
    if annuals_on:
        rows += c.execute("select %s from issues where annual = 1 and deleted = 0%s" % (cols, where), args).fetchall()
    return rows


def _gallery_rows(c, comic_id, annuals_on):
    cols = "issue_id, comic_id, number, status, location, issue_date, release_date, source"
    out = [(r, False) for r in c.execute(
        "select %s from issues where comic_id = ? and annual = 0 order by int_number, rowid" % cols, (comic_id,))]
    if annuals_on:
        out += [(r, True) for r in c.execute(
            "select %s from issues where comic_id = ? and annual = 1 and deleted = 0 order by int_number, rowid"
            % cols, (comic_id,))]
    return out


def _files_by_issue(c, comic_id):
    """(comic_id, issue_id, annual) -> ([non-variant files], variant count), matched files only."""
    out = {}
    where, args = ("" if comic_id is None else " and comic_id = ?"), ([] if comic_id is None else [comic_id])
    for cid, iid, a, path, kind, height, grp, tags, size, variant in c.execute(
            "select comic_id, issue_id, annual, path, kind, height, grp, tags, size, variant from files "
            "where issue_id is not null" + where, args):
        e = out.setdefault((cid, iid, a), ([], 0))
        if variant is not None:
            out[(cid, iid, a)] = (e[0], e[1] + 1)
        else:
            e[0].append(dict(path=path, kind=kind, height=height, grp=grp,
                             tags=json.loads(tags) if tags else [], size=size))
    return out


def _best(files):
    """The copy to show and open: a digital one, then the tallest, then the largest."""
    if not files:
        return None
    return max(files, key=lambda f: (f["kind"] == "digital", f["height"] or 0, f["size"] or 0))


def _issue_status(status, loc, files, date, today, from_disk):
    if files:
        kinds = {f["kind"] for f in files}
        return HAVE_DIGITAL if "digital" in kinds else HAVE_SCAN if kinds == {"scan"} else HAVE
    if not from_disk and status == "Downloaded" and loc:
        return HAVE
    if date is not None and date > today:
        return NOT_OUT
    if from_disk and status == "Downloaded":
        return MISSING_FILE
    return wanted_state(status)


def wanted_state(status) -> str:
    """Mylar's issue statuses, read as the app's two: Wanted (Wanted, Snatched, Missing file) or Skipped."""
    return "Wanted" if status in WANTED else "Skipped"


def _dead_end_history(c, comic_id):
    hist = {}
    args = [] if comic_id is None else [comic_id]
    for cid, iid, a, t, found in c.execute(
            "select comic_id, issue_id, annual, searched_at, found from searches %s order by searched_at desc"
            % ("" if comic_id is None else "where comic_id = ?"), args):
        h = hist.setdefault((cid, iid, a), [])
        if len(h) < 2:
            h.append((t, found))
    return hist


def _dead_until(h, now):
    """The retry time when the two latest searches both found nothing and are recent, else None."""
    if len(h) == 2 and not h[0][1] and not h[1][1] and now < h[0][0] + DEAD_END_FOR:
        return h[0][0] + DEAD_END_FOR
    return None


def _file_values(r):
    return tuple(json.dumps(r.get("tags") or []) if k == "tags" else r.get(k) for k in FILE_COLS)


def _read_mylar(m):
    """Mylar's series and issue rows, shaped for the catalogue's upserts."""
    series = []
    ccols = [x[1] for x in m.execute("pragma table_info(comics)")]
    status = "Status" if "Status" in ccols else "null"
    cover = "nullif(ComicImageURL, '')" if "ComicImageURL" in ccols else "null"
    for cid, name, year, pub, loc, have, total, st, url in m.execute(
            "select ComicID, ComicName, ComicYear, ComicPublisher, ComicLocation, Have, Total, %s, %s from comics"
            % (status, cover)):
        series.append((str(cid), name, year, pub, loc, have, total, mylar_db._volume(m, cid), st, url))
    cols = "IssueID, ComicID, %s, Issue_Number, Int_IssueNumber, Status, Location, IssueDate, ReleaseDate"
    icover = ("nullif(ImageURL, '')" if "ImageURL" in [x[1] for x in m.execute("pragma table_info(issues)")]
              else "null")
    issues = [(str(r[0]), str(r[1])) + tuple(r[2:-1]) + (0, 0, r[-1])
              for r in m.execute("select %s, %s from issues" % (cols % "ComicName", icover))]
    acols = [x[1] for x in m.execute("pragma table_info(annuals)")]
    if acols:
        # Mylar keeps the parent series in ComicName and the annual's own title ("JLA Annual") in ReleaseComicName
        name = ("coalesce(nullif(ReleaseComicName, ''), ComicName || ' Annual')" if "ReleaseComicName" in acols
                else "ComicName || ' Annual'")
        deleted = ("case when Deleted is null or Deleted = 0 or Deleted = '' then 0 else 1 end"
                   if "Deleted" in acols else "0")
        issues += [(str(r[0]), str(r[1])) + tuple(r[2:-1]) + (1, r[-1], None)
                   for r in m.execute("select %s, %s from annuals" % (cols % name, deleted))]
    return series, issues


def _indexed(c) -> bool:
    return c.execute("select 1 from meta where key = 'library_indexed_at'").fetchone() is not None


def _candidates(c, comic_id, annuals_on):
    """Not-have issues as rows, issues first then annuals, each in issue-number order."""
    where = _CANDIDATE_DISK if _indexed(c) else _CANDIDATE
    args = list(EXCLUDED)
    if comic_id is not None:
        where += " and comic_id = ?"
        args.append(comic_id)
    cols = "issue_id, comic_id, series_name, number, int_number, status, issue_date, release_date"
    out = [(r, False) for r in c.execute(
        "select %s from issues where %s and annual = 0 order by int_number" % (cols, where), args)]
    if annuals_on:
        out += [(r, True) for r in c.execute(
            "select %s from issues where %s and annual = 1 and deleted = 0 order by int_number" % (cols, where), args)]
    return out


def _missing(c, comic_id, mode, annuals_on, today):
    res = []
    from_disk = _indexed(c)
    held = {}  # comic_id -> (paused, skip annuals): wanted mode leaves those out
    if mode == "wanted":
        held = {cid: (st == PAUSED, bool(sk)) for cid, st, sk in
                c.execute("select comic_id, status, skip_annuals from series")}
    for r, annual in _candidates(c, comic_id, annuals_on):
        iid, cid, name, num, _, status, idate, rdate = r
        d = mylar_db._effective_date(rdate, idate)
        if d is not None and d > today:
            continue
        if from_disk and status == "Downloaded":  # Mylar has it, the disk doesn't
            status = MISSING_FILE
        if status == "Snatched":
            status = "Wanted"
        if mode == "wanted":
            paused, skip_annuals = held.get(cid, (False, False))
            if status not in WANTED or paused or (annual and skip_annuals):
                continue
        year = int(d[:4]) if d else None
        res.append(dict(issue_id=iid, comic_id=cid, series=name, number=str(num),
                        year=year, status=status, annual=annual))
    return res


def _mark_dead_ends(c, comic_id, items, now):
    if not items:
        return
    hist = _dead_end_history(c, comic_id)
    for i in items:
        retry = _dead_until(hist.get((i["comic_id"], i["issue_id"], 1 if i["annual"] else 0), []), now)
        if retry is not None:
            i["status"], i["retry_after"] = DEAD_END, retry

def _shape(c, comic_id) -> dict:
    r = c.execute("select format, name from series where comic_id = ?", (comic_id,)).fetchone()
    n = c.execute("select count(*) from issues where comic_id = ? and annual = 0", (comic_id,)).fetchone()[0]
    return dict(format=r[0] if r else "issues", count=n, name=r[1] if r else None)


def _with_shape(i: dict, shape: dict) -> dict:
    """An issue dict with its series' format and count; a trade or one-shot is matched by the series' own name.
    An annual is always numbered like an issue."""
    annual = i.get("annual")
    i["format"] = "issues" if annual else shape["format"]
    i["count"] = shape["count"]
    if not annual and shape["format"] != "issues" and shape["name"]:
        i["series"] = shape["name"]
    return i


def _volume(c, comic_id):
    r = c.execute("select volume from series where comic_id = ?", (comic_id,)).fetchone()
    return r[0] if r else None


def import_formats_once(cat: Catalogue, mylar_path: str, feed) -> None:
    """At startup: each series' format from Mylar, once. A failure is said in the feed and tried at the next start."""
    if cat.settings_get("formats_imported", False):
        return
    try:
        n = cat.import_formats(mylar_path)
    except CatalogueError as e:
        feed.add("catalogue", "Couldn't read formats from Mylar: %s" % e, level="error")
        return
    cat.settings_set("formats_imported", True)
    feed.add("catalogue", "Formats read from Mylar for %d series" % n)


class CatalogueRefresh:
    """Keeps the catalogue current: a sync from Mylar every `sync_every` seconds and, every `cv_every` seconds,
    a ComicVine check of up to `batch` due series. tick() does one round; start() runs rounds on a thread."""

    def __init__(self, cat: Catalogue, mylar_path: str, cv, feed, sync_every: float = 120, cv_every: float = 600,
                 batch: int = 20, clock=time.time, today=lambda: datetime.date.today().isoformat(),
                 position=lambda: 1, roots=lambda: ()):
        self.cat, self.mylar_path, self.cv, self.feed = cat, mylar_path, cv, feed
        self.roots = roots  # library folders, for trades a Collect series adds
        self.position = position  # switchover: at 3 Mylar is off, so there's nothing to sync from
        self.sync_every, self.cv_every, self.batch = sync_every, cv_every, batch
        self.clock, self.today = clock, today
        self._last_sync = self._last_cv = None
        self._sync_error = None
        self._cv = "ok"  # status() says "off" while there's no key
        self._cv_added = 0
        self._lock = threading.Lock()

    def tick(self):
        now = self.clock()
        if self._last_sync is None or now - self._last_sync >= self.sync_every:
            self._last_sync = now
            self._sync()
        if comicvine.ready(self.cv) and (self._last_cv is None or now - self._last_cv >= self.cv_every):
            self._last_cv = now
            self._cv_pass(now)
            self._trades_pass(now)

    def _sync(self):
        if self.position() >= 3:
            self._sync_error = "off (switchover position 3)"
            return
        try:
            self.cat.sync_from_mylar(self.mylar_path)
        except CatalogueError as e:
            msg = str(e)
            if msg != self._sync_error:
                self.feed.add("catalogue", "Mylar sync failed: %s" % msg, level="error")
            self._sync_error = msg
            return
        if self._sync_error is not None:
            self.feed.add("catalogue", "Mylar sync working again")
        self._sync_error = None

    def _cv_pass(self, now):
        try:
            due = self.cat.due_for_refresh(now, self.today(), self.batch)
        except CatalogueError as e:
            log.warning("ComicVine pass skipped: %s", e)
            return
        # Failures are held back until something succeeds: if FAIL_STREAK lookups in a row fail, the problem is
        # ComicVine or the key, not those series, so the pass stops and none of them is marked as checked.
        pending = []
        for cid in due:
            try:
                issues = self.cv.volume_issues(cid, priority="refresh")
                added = self.cat.add_cv_issues(cid, issues, now)
            except comicvine.ComicVineBusy:
                self._cv = "busy"
                break
            except Exception as e:  # ComicVineError, or anything unexpected about this one series
                msg = str(e) if isinstance(e, comicvine.ComicVineError) else "%s: %s" % (type(e).__name__, e)
                pending.append((cid, msg))
                if len(pending) >= FAIL_STREAK:
                    self._cv = msg
                    return
                continue
            self._record_failures(pending, now)
            pending = []
            self._cv = "ok"
            if added:
                self._cv_added += added
                self.feed.add("catalogue", "ComicVine: %d new issue%s for %s"
                              % (added, "" if added == 1 else "s", self.cat.series_label(cid)))
        else:
            # a short pass that only failed still says so; one with any success is fine
            self._cv = pending[-1][1] if pending and len(pending) == len(due) else "ok"
        self._record_failures(pending, now)

    def _trades_pass(self, now):
        """Look up the trades of up to TRADES_PER_PASS series on ComicVine; a Collect series adds new ones. Stops at
        the first ComicVineBusy, leaving the rest due."""
        import trades
        try:
            due = self.cat.trades_due(now, TRADES_PER_PASS)
        except CatalogueError as e:
            log.warning("Trades lookup skipped: %s", e)
            return
        for parent in due:
            try:
                found = trades.lookup_filter(parent, self.cv.search_volumes(parent["name"], priority="refresh"))
            except comicvine.ComicVineBusy:
                self._cv = "busy"
                return
            except Exception as e:  # noqa: BLE001 - one series' lookup never stops the others
                log.warning("Trades lookup for %s failed: %s", parent["comic_id"], e)
                continue
            try:
                self.cat.save_trade_lookup(parent["comic_id"], found, now)
            except CatalogueError as e:
                log.warning("Trades lookup for %s not saved: %s", parent["comic_id"], e)
        self._collect()

    def _collect(self):
        """Collect series: add up to TRADES_PER_PASS of their looked-up trades that ComicVine's name or description
        says are collected editions (format and source from the guess); the rest stay in the strip for Add. Runs
        every pass from the saved lookups, so a series set to Collect, or an add that failed, catches up."""
        import trades
        budget = TRADES_PER_PASS
        try:
            for cid in self.cat.collect_series():
                for v in self.cat.trades_of(cid)["on_comicvine"]:
                    if trades.guess_format(v.get("name"), v.get("deck"), v.get("issues")) not in COLLECTED:
                        continue
                    if budget <= 0:
                        return
                    budget -= 1
                    try:
                        trades.add_from_cv(self.cv, self.cat, self.roots(), v["volume_id"], feed=self.feed, priority="refresh")
                    except trades.AddError as e:
                        log.warning("Couldn't collect trade %s: %s", v["volume_id"], e)
                        if e.status == 503:
                            return
        except CatalogueError as e:
            log.warning("Collecting trades skipped: %s", e)

    def _record_failures(self, failures, now):
        for cid, msg in failures:
            try:
                self.cat.cv_failed(cid, now, msg)
            except CatalogueError as e:
                log.warning("Couldn't record a ComicVine failure for %s: %s", cid, e)

    def status(self) -> dict:
        try:
            counts = self.cat.counts()
            due = len(self.cat.due_for_refresh(self.clock(), self.today(), 10 ** 9)) if comicvine.ready(self.cv) else 0
            synced = self.cat.synced_at()
        except CatalogueError as e:
            counts, due, synced = {"series": None, "issues": None}, 0, None
            log.warning("Catalogue status unreadable: %s", e)
        return dict(synced_at=synced, sync_error=self._sync_error, series=counts["series"],
                    issues=counts["issues"], cv=self._cv if comicvine.ready(self.cv) else "off", cv_due=due, cv_added=self._cv_added)

    def start(self):
        def loop():
            while True:
                try:
                    self.tick()
                except Exception:  # keep refreshing whatever one round hit
                    log.exception("Catalogue refresh round failed")
                time.sleep(5)
        threading.Thread(target=loop, name="catalogue-refresh", daemon=True).start()
