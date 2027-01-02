"""The app's own catalogue of series and issues, kept in data/app.db and topped up from ComicVine.

Issue statuses keep the values the catalogue started with (Wanted, Skipped, Downloaded, Archived, Snatched...), read
as the app's two: Wanted or Skipped."""
import functools
import hashlib
import inspect
import datetime
import json
import logging
import os
import re
import sqlite3
import threading
import time

import bundles as bundle_ranges
import comicvine
import credits
import cvdb
import franchises
import languages
import matcher
import store

log = logging.getLogger(__name__)
CREDIT_BATCH = 200
CREDITS_BY = "cv_credits_made_by"  # the meta row naming the rules the credits were last rebuilt with
ONGOING_WINDOW = 365  # days: a series with an issue dated this close to today is ongoing
ONGOING_EVERY = 7 * 86400.0  # how often ongoing series are checked on ComicVine
ENDED_EVERY = 90 * 86400.0
RETRY_FAILED = 86400.0  # a series whose last ComicVine check failed is tried again a day later
FAIL_STREAK = 3  # this many failed lookups in a row means ComicVine itself (or the key) is the problem

EXCLUDED = ("Archived", "Ignored")
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}$")
_CANDIDATE = "(location is null or location = '' or status = 'Wanted') and status not in (?, ?)"
# once the library index has run, "have" means a matched file that isn't a variant is on disk (the issues table
# is named, not aliased, wherever this is used)
# ... or a bundle on disk covers it (a file holding several issues)
_ON_DISK = ("(exists (select 1 from files f where f.comic_id = issues.comic_id "
            "and f.issue_id = issues.issue_id and f.annual = issues.annual and f.variant is null) "
            "or exists (select 1 from bundles b join files f on f.key = b.key and f.variant is null "
            "where b.comic_id = issues.comic_id and b.issue_id = issues.issue_id and b.annual = issues.annual))")
_CANDIDATE_DISK = "status not in (?, ?) and not " + _ON_DISK
MISSING_FILE = "Missing file"  # recorded as Downloaded, but no file for it is on disk
WANTED = ("Wanted", "Snatched", MISSING_FILE)  # Snatched with no file: the grab never arrived, so still wanted
COLLECTED = ("trade", "gn", "hc")  # collected editions: matched and named as trades
FORMATS = ("issues", "trade", "oneshot", "gn", "hc")
TRADES_SETTINGS = ("off", "show", "collect")
TRADES_PER_PASS = 5  # series whose trades one refresh pass looks up on ComicVine
TRADES_EVERY = 30 * 86400  # how old a trades lookup gets before it is done again
PAUSED = "Paused"  # a series status: out of Wanted and searches until resumed
DEAD_END = "Dead end"  # the last two searches found nothing: skipped by series searches for a while
DAY = 86400.0
# how long to wait after a run of empty searches before the next try: 1 → a day (auto search only), 2 → a week
# (a Dead end, on the pages too), 3 or more → 30 days
WAIT_AFTER = {1: DAY, 2: 7 * DAY, 3: 30 * DAY}
FILE_COLS = ("key", "path", "size", "mtime", "height", "comic_id", "issue_id", "annual", "how", "reason", "tags",
             "grp", "kind", "variant", "seen_at")


class CatalogueError(Exception):
    pass


class Catalogue:
    def __init__(self, path: str):
        self.path = path
        self.franchise_rules = None  # how series are sorted into franchises; none until sync_franchises
        self.franchise_error = None  # why the franchise list couldn't be used, for Settings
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

    def _kept(self, key, fn, lasts=None):
        """_read, remembered until the database changes (store.remembered). The answer is shared: copy it to change it."""
        return store.remembered(self.path, key, lambda: self._read(fn), lasts)

    # ---------- edits (editing.Editor is the only caller) ----------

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
                    has = _has_file(c, comic_id, iid, a)
                else:
                    has = _recorded_have(old, loc)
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
                if f == "format" and cur["format_source"] != "you":  # set by hand: nothing else changes it
                    _set_series_field(c, comic_id, "format_source", cur["format_source"], "you")
                    changes.append(dict(kind="series", comic_id=comic_id, field="format_source",
                                        old=cur["format_source"], new="you", label=label))
            if changes:
                self._sort_again(c, changes)
                _mark_edited(c)
                if journal is not None:
                    journal(c, changes)
            return changes
        return self._write(q)

    def _sort_again(self, c, changes):
        """Sort the series whose name, year, publisher or franchises these changes touched again: all of them, when a
        franchise itself was edited."""
        if any(ch["kind"] == "franchise_edit" for ch in changes):
            return franchises.sort_series(c, self.franchise_rules, [r[0] for r in c.execute("select comic_id from series")])
        ids = {ch["comic_id"] for ch in changes if ch["kind"] == "franchise" or
               ch["kind"] == "series" and ch["field"] in ("name", "year", "publisher")}
        if ids:
            franchises.sort_series(c, self.franchise_rules, ids)

    def sync_franchises(self, rules) -> None:
        """Take on a franchise list: every series is sorted by it now, and each one added or edited from here on."""
        self._write(lambda c: franchises.sync(c, rules))
        self.franchise_rules = rules

    def start_franchises(self, path: str = franchises.PATH) -> None:
        """Sort by the shipped list as the app starts. A damaged list doesn't stop it: what was sorted stays."""
        try:
            self.sync_franchises(franchises.load(path))
            self.franchise_error = None
        except (franchises.FranchiseError, CatalogueError) as e:
            log.error("Franchises not sorted: %s", e)
            self.franchise_error = str(e)

    def franchise_list(self) -> list:
        return [dict(f) for f in self._kept("franchise_list", franchises.listing)]

    def set_franchises(self, comic_id: str, add: list, remove: list, create, journal=None) -> list:
        """Correct which franchises a series is in, by hand (franchises.correct). Returns one change per row written."""
        def q(c):
            r = c.execute("select name, year from series where comic_id = ?", (comic_id,)).fetchone()
            if r is None:
                raise CatalogueError("No such series")
            try:
                changes = franchises.correct(c, comic_id, "%s (%s)" % r if r[1] else r[0], add, remove, create)
            except franchises.FranchiseError as e:
                raise CatalogueError(str(e)) from e
            if changes:
                _mark_edited(c)
                if journal is not None:
                    journal(c, changes)
            return changes
        return self._write(q)

    def change_franchise(self, franchise_id: str, fields: dict, journal=None) -> list:
        """Rename a franchise, switch it on or off, or set its title words (franchises.change), and sort every series
        by the result. Returns one change per field that really changed."""
        def q(c):
            try:
                changes = franchises.change(c, franchise_id, fields)
            except franchises.FranchiseError as e:
                raise CatalogueError(str(e)) from e
            if changes:
                self._sort_again(c, changes)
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
        def q(c):
            out = [_revert_one(c, ch) for ch in changes]
            self._sort_again(c, changes)
            return out
        return self._write(q)

    def add_series(self, comic_id: str, name: str, year, publisher, location, cover_url) -> None:
        """A series the app adds itself, from ComicVine. Its issues come from
        add_cv_issues. Raises CatalogueError if the catalogue already has it."""
        def q(c):
            if c.execute("select 1 from series where comic_id = ?", (comic_id,)).fetchone():
                raise CatalogueError("%s is already in the catalogue" % name)
            c.execute("insert into series (comic_id, name, year, publisher, location, have, total, status, cover_url, "
                      "source) values (?, ?, ?, ?, ?, 0, 0, 'Active', ?, 'app')",
                      (comic_id, name, str(year) if year else None, publisher, location, cover_url))
            franchises.sort_series(c, self.franchise_rules, [comic_id])
        self._write(q)

    def import_series(self, series: list, issues: list):
        """Add series (and their issues) from another catalogue, Mylar's, in one transaction; a series already here
        is left exactly as it is. series: dicts (comic_id, name, year, publisher, location, have, total, volume,
        status, cover_url, format); issues: rows (issue_id, comic_id, series_name, number, int_number, status,
        location, issue_date, release_date, annual, deleted, cover_url). Returns ([(comic_id, location)] added,
        [names of those already here], issues added)."""
        def q(c):
            here = {r[0]: r[1] for r in c.execute("select comic_id, name from series")}
            added, skipped = [], []
            for s in series:
                if s["comic_id"] in here:
                    skipped.append(here[s["comic_id"]])
                    continue
                c.execute("insert into series (comic_id, name, year, publisher, location, have, total, volume, status, "
                          "cover_url, format, format_source) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'mylar')",
                          (s["comic_id"], s["name"], str(s["year"]) if s["year"] else None, s["publisher"],
                           s["location"], s["have"], s["total"], s["volume"], s["status"] or "Active",
                           s["cover_url"], s["format"] if s["format"] in FORMATS else "issues"))
                here[s["comic_id"]] = s["name"]
                added.append((s["comic_id"], s["location"]))
            new = {cid for cid, _ in added}
            franchises.sort_series(c, self.franchise_rules, new)
            rows = [i for i in issues if i[1] in new]
            c.executemany("insert or ignore into issues (issue_id, comic_id, series_name, number, int_number, status, "
                          "location, issue_date, release_date, annual, deleted, cover_url, source) "
                          "values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'mylar')", rows)
            return added, skipped, len(rows)
        return self._write(q)

    # ---------- ComicVine top-up ----------

    def add_cv_issues(self, comic_id: str, issues: list, now: float, mark_refreshed: bool = True,
                      status=None) -> int:
        """Add ComicVine's issues that the catalogue doesn't have yet (as Wanted), fill empty cover URLs, and
        mark the series refreshed (unless mark_refreshed is False: the pull list adds a few issues without
        putting off the series' own full check). Rows that are already there keep everything else. Returns how
        many were added. status ("Wanted" or "Skipped") overrides the default for the rows added: an import
        adds the issues it has no file for as Skipped."""
        c = self._conn()
        try:
            c.execute("begin immediate")
            r = c.execute("select name, status from series where comic_id = ?", (comic_id,)).fetchone()
            if r is None:
                c.execute("rollback")
                return 0
            if status is None:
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
            if mark_refreshed:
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

    def ongoing_series(self, today: str) -> set:
        """comic_ids of series with an issue dated within ONGOING_WINDOW days of today."""
        def q(c):
            t = datetime.date.fromisoformat(today)
            lo = (t - datetime.timedelta(days=ONGOING_WINDOW)).isoformat()
            hi = (t + datetime.timedelta(days=ONGOING_WINDOW)).isoformat()
            ongoing = set()
            for cid, idate, rdate in c.execute("select comic_id, issue_date, release_date from issues"):
                d = _effective_date(rdate, idate)
                if d is not None and lo <= d <= hi:
                    ongoing.add(cid)
            return ongoing
        return self._read(q)

    def due_for_refresh(self, now: float, today: str, limit: int) -> list:
        """Series due a ComicVine check: never checked first, then the longest ago. Ongoing series are due
        weekly, the rest every 90 days. Paused series are left alone."""
        ongoing = self.ongoing_series(today)

        def q(c):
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

    # ---------- releases ----------

    # ---------- import ----------

    def import_guess(self, key: str):
        """{"folder", "fingerprint", "state", "guess", "checked_at", "error"} for a folder's import guess, or None."""
        def q(c):
            r = c.execute("select folder, fingerprint, state, json, checked_at, error from import_guesses "
                          "where key = ?", (key,)).fetchone()
            return None if r is None else {"folder": r[0], "fingerprint": r[1], "state": r[2],
                                           "guess": json.loads(r[3]) if r[3] else None, "checked_at": r[4],
                                           "error": r[5]}
        return self._read(q)

    def import_guesses(self) -> dict:
        """Every folder's import guess, by key (as import_guess gives one)."""
        def q(c):
            return {k: {"folder": f, "fingerprint": fp, "state": st, "guess": json.loads(j) if j else None,
                        "checked_at": t, "error": e}
                    for k, f, fp, st, j, t, e in c.execute(
                        "select key, folder, fingerprint, state, json, checked_at, error from import_guesses")}
        return self._read(q)

    def save_import_guess(self, key: str, folder: str, fingerprint: str, state: str, guess, now: float, error):
        self._read(lambda c: c.execute(
            "insert into import_guesses (key, folder, fingerprint, state, json, checked_at, error) "
            "values (?, ?, ?, ?, ?, ?, ?) on conflict(key) do update set folder = excluded.folder, "
            "fingerprint = excluded.fingerprint, state = excluded.state, json = excluded.json, "
            "checked_at = excluded.checked_at, error = excluded.error",
            (key, folder, fingerprint, state, json.dumps(guess) if guess is not None else None, now, error)))

    def remove_series_many(self, comic_ids, undone_folders=(), now: float = 0.0) -> None:
        """remove_series for many series in one transaction (an Import from Mylar undone), and each of
        undone_folders [(key, folder)] marked undone so the importer never adds it back by itself."""
        ids = [(cid,) for cid in comic_ids]

        def q(c):
            for t in ("issues", "assignments", "searches", "series_trades", "hidden_trades", "gcd_series", "gcd_covers", "gcd_inside", "gcd_inside_done", "gcd_keys", "gcd_keys_done", "pile", "not_now", "swaps",
                      "metron_covers", "added"):
                c.executemany("delete from %s where comic_id = ?" % t, ids)
            c.executemany("update files set comic_id = null, issue_id = null, annual = null where comic_id = ?", ids)
            franchises.forget_series(c, [i for (i,) in ids])
            c.executemany("delete from series where comic_id = ?", ids)
            c.executemany("insert into import_guesses (key, folder, fingerprint, state, json, checked_at, error) "
                          "values (?, ?, '', 'undone', null, ?, null) on conflict(key) do update set "
                          "state = 'undone', checked_at = excluded.checked_at",
                          [(k, f, now) for k, f in undone_folders])
        self._write(q)

    def remove_series(self, comic_id: str) -> None:
        """Take a series out of the catalogue (an import undone): it, its issues, hand matches, search history,
        and trades rows, in one transaction. Its files stay where they are; the library index's rows
        are re-matched by the caller."""
        def q(c):
            if c.execute("select 1 from series where comic_id = ?", (comic_id,)).fetchone() is None:
                raise CatalogueError("No such series")
            for t in ("issues", "assignments", "searches", "series_trades", "hidden_trades", "gcd_series", "gcd_covers", "gcd_inside", "gcd_inside_done", "gcd_keys", "gcd_keys_done", "pile", "not_now", "swaps",
                      "metron_covers", "added"):
                c.execute("delete from %s where comic_id = ?" % t, (comic_id,))
            c.execute("update files set comic_id = null, issue_id = null, annual = null where comic_id = ?",
                      (comic_id,))
            franchises.forget_series(c, [comic_id])
            c.execute("delete from series where comic_id = ?", (comic_id,))
        self._write(q)

    def save_week(self, week: str, issues: list, truncated: bool, now: float):
        """ComicVine's issue list for the week starting `week` (a Monday), replacing any earlier copy."""
        self._read(lambda c: c.execute(
            "insert into cv_week (week, json, truncated, fetched_at) values (?, ?, ?, ?) on conflict(week) do update "
            "set json = excluded.json, truncated = excluded.truncated, fetched_at = excluded.fetched_at",
            (week, json.dumps(issues), 1 if truncated else 0, now)))

    def week_cached(self, week: str):
        """{"issues", "truncated", "fetched_at"} for a fetched week, or None."""
        def q(c):
            r = c.execute("select json, truncated, fetched_at from cv_week where week = ?", (week,)).fetchone()
            return None if r is None else {"issues": json.loads(r[0]), "truncated": bool(r[1]), "fetched_at": r[2]}
        return self._read(q)

    def save_early_week(self, week: str, issues: list, now: float):
        """TalkHard's list for the week starting `week`, replacing any earlier copy."""
        self._read(lambda c: c.execute("insert or replace into early_week (week, json, fetched_at) values (?, ?, ?)",
                                       (week, json.dumps(issues), now)))

    def early_week(self, week: str):
        """{"issues", "fetched_at"} as TalkHard last listed the week, or None."""
        def q(c):
            r = c.execute("select json, fetched_at from early_week where week = ?", (week,)).fetchone()
            return None if r is None else {"issues": json.loads(r[0]), "fetched_at": r[1]}
        return self._read(q)

    def save_early_covers(self, source: str, week: str, covers: list, now: float):
        """What one source (earlycovers.py) has of the week's covers, replacing its earlier list."""
        self._read(lambda c: c.execute("insert or replace into early_covers (source, week, json, fetched_at) values (?, ?, ?, ?)",
                                       (source, week, json.dumps(covers), now)))

    def early_covers(self, week: str) -> dict:
        """source -> {"covers", "fetched_at"} for the week."""
        return self._read(lambda c: {s: {"covers": json.loads(j), "fetched_at": t} for s, j, t in c.execute(
            "select source, json, fetched_at from early_covers where week = ?", (week,))})

    def series_numbers(self, ids: list) -> dict:
        """comic_id -> its name, publisher, whether it's paused, and every issue number it has."""
        def q(c):
            out = {}
            for cid in ids:
                r = c.execute("select name, publisher, status from series where comic_id = ?", (cid,)).fetchone()
                if r is not None:
                    out[cid] = {"name": r[0], "publisher": r[1], "paused": r[2] == "Paused", "numbers":
                                {str(n[0]) for n in c.execute("select number from issues where comic_id = ?", (cid,))}}
            return out
        return self._read(q)

    def release_days(self) -> list:
        """Every series of single issues that isn't paused, with its description and the day each issue came out (its
        store date alone: a cover date can be two months off). For guessing the next one (coming.py)."""
        def q(c):
            out = {}
            for cid, name, pub, deck, text in c.execute(
                    "select s.comic_id, s.name, s.publisher, a.deck, a.description from series s left join cv_volume_about a "
                    "on a.volume_id = s.comic_id where coalesce(s.status, '') <> 'Paused' and s.format = 'issues'"):
                out[cid] = dict(comic_id=cid, series=name, publisher=pub, about=" ".join(t for t in (deck, text) if t), issues=[])
            for cid, iid, num, day in c.execute("select comic_id, issue_id, number, release_date from issues "
                                                "where annual = 0 and deleted = 0"):
                if cid in out:
                    out[cid]["issues"].append(dict(issue_id=iid, number=num, date=day if _valid(day) else None))
            return list(out.values())
        return self._read(q)

    def publisher_names(self) -> list:
        """Every publisher as ComicVine writes it, the most used first."""
        return self._read(lambda c: [r[0] for r in c.execute(
            "select publisher from (select publisher from cv_volume_publisher union all select publisher from series) "
            "where publisher <> '' group by publisher order by count(*) desc, publisher")])

    VOLUME_KEEP = ("publisher", "name", "start_year", "issues", "deck", "cover_url")

    def volumes_cached(self, ids: list) -> dict:
        """volume_id -> its cached publisher and details, for the ids held."""
        def q(c):
            out = {}
            ids_ = list(ids)
            for i in range(0, len(ids_), 500):
                chunk = ids_[i:i + 500]
                for r in c.execute("select volume_id, %s from cv_volume_publisher where volume_id in (%s)"
                                   % (", ".join(self.VOLUME_KEEP), ", ".join("?" * len(chunk))), chunk):
                    out[r[0]] = dict(zip(self.VOLUME_KEEP, r[1:]))
            return out
        return self._read(q)

    def save_volumes(self, rows: list, now: float):
        """Volumes as ComicVine.volumes_by_ids gives them; one with no publisher is not kept, so it is asked again."""
        keep = [r for r in rows if r.get("publisher")]
        self._read(lambda c: c.executemany(
            "insert or replace into cv_volume_publisher (volume_id, %s, fetched_at) values (?, ?, ?, ?, ?, ?, ?, ?)"
            % ", ".join(self.VOLUME_KEEP),
            [(str(r["volume_id"]),) + tuple(r.get(k) for k in self.VOLUME_KEEP) + (now,) for r in keep]))

    def catalogue_volume_ids(self) -> set:
        """Every series' ComicVine volume id (its comic_id)."""
        return self._read(lambda c: {r[0] for r in c.execute("select comic_id from series")})

    def counts(self) -> dict:
        return self._read(lambda c: {"series": c.execute("select count(*) from series").fetchone()[0],
                                     "issues": c.execute("select count(*) from issues").fetchone()[0]})

    def series_detail(self, comic_id: str):
        """What the edit controls show: the series' details and its pause and skip-annuals flags."""
        def q(c):
            r = c.execute("select comic_id, name, year, publisher, location, status, skip_annuals, format, trades, alt_names, language "
                          "from series where comic_id = ?", (comic_id,)).fetchone()
            if r is None:
                return None
            return dict(comic_id=r[0], name=r[1], year=r[2], publisher=r[3], location=r[4],
                        paused=r[5] == PAUSED, skip_annuals=bool(r[6]), format=r[7], trades=r[8],
                        alt_names=json.loads(r[9]), language=r[10])
        return self._read(q)

    def series_label(self, comic_id: str) -> str:
        def q(c):
            r = c.execute("select name, year from series where comic_id = ?", (comic_id,)).fetchone()
            return ("%s (%s)" % r) if r and r[1] else (r[0] if r else comic_id)
        return self._read(q)

    # ---------- queries ----------

    def list_series(self, mode: str, annuals_on: bool, today: str) -> list:
        def q(c):
            counts = {}
            for i in _missing(c, None, "all", annuals_on, today):
                counts.setdefault(i["comic_id"], [0, 0])[0] += 1
            for i in _missing(c, None, "wanted", annuals_on, today):  # leaves out paused series, skipped annuals
                counts[i["comic_id"]][1] += 1
            held = _held_counts(c, annuals_on, today)
            out = []
            for cid, name, year, pub, have, total in c.execute(
                    "select comic_id, name, year, publisher, have, total from series order by rowid"):
                missing, wanted = counts.get(cid, (0, 0))
                have, total = held.get(cid, (have, total))
                if (wanted if mode == "wanted" else missing) > 0:
                    out.append(dict(comic_id=cid, name=name, year=year, publisher=pub,
                                    have=have, total=total, missing=missing, wanted=wanted))
            return out
        return [dict(r) for r in self._kept(("list_series", mode, annuals_on, today), q)]

    def missing_issues(self, comic_id: str, mode: str, annuals_on: bool, today: str, now=None) -> list:
        """Not-have issues; an issue searched twice in a row with nothing found shows "Dead end" with
        retry_after (epoch seconds), until 7 days after the latest of those searches (30 after three or more)."""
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

    NEW_DAYS = 60  # an issue out this recently and never searched goes first in an automatic run

    def auto_candidates(self, today: str, annuals_on: bool, now: float, limit: int) -> list:
        """The Wanted issues an automatic run searches, best first, at most limit: in series that aren't paused,
        out by today (undated ones last), and not waiting after empty searches (next_try). Issues out in the
        last NEW_DAYS and never searched first, then the never searched, then the oldest last search first.
        Each is shaped like missing_issues' issues, plus last_searched (epoch seconds or None)."""
        import datetime
        new_from = (datetime.date.fromisoformat(today) - datetime.timedelta(days=self.NEW_DAYS)).isoformat()

        def q(c):
            hist = _dead_end_history(c, None)
            ranked = []
            for i in _missing(c, None, "wanted", annuals_on, today, dated=True):
                h = hist.get((i["comic_id"], i["issue_id"], 1 if i["annual"] else 0), [])
                t = next_try(h)
                if t is not None and t > now:
                    continue
                last = h[0][0] if h else None
                d = i.pop("date")
                tier = (0 if d and d >= new_from else 1) if last is None else 2
                ranked.append(((tier, d is None, last or 0, i["comic_id"]), i, last))
            ranked.sort(key=lambda x: x[0])
            out, shapes, names = [], {}, _all_names(c)
            for _, i, last in ranked[:limit]:
                cid = i["comic_id"]
                if cid not in shapes:
                    shapes[cid] = (_volume(c, cid), _shape(c, cid, names))
                vol, shape = shapes[cid]
                i["volume"] = None if i["annual"] else vol
                i["last_searched"] = last
                out.append(_with_shape(i, shape))
            return out
        return self._read(q)

    def search_issues(self, comic_id: str, issue_ids, annuals_on: bool, today: str) -> list:
        """The issues of one series a search would build for these issue ids (missing_issues' shape)."""
        want = set(issue_ids)
        return [i for i in self.missing_issues(comic_id, "all", annuals_on, today) if i["issue_id"] in want]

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
                d = _effective_date(rdate, idate)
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
        import trades

        def q(c):
            c.execute("delete from series_trades where comic_id = ?", (comic_id,))
            c.executemany("insert or replace into series_trades (comic_id, volume_id, name, start_year, issues, "
                          "cover_url, deck) values (?, ?, ?, ?, ?, ?, ?)",
                          [(comic_id, v["volume_id"], v.get("name"), v.get("start_year"), v.get("issues"),
                            v.get("cover_url"), v.get("about") if trades.about_format(v.get("about")) and not (v.get("deck") or "").strip()
                            else v.get("deck")) for v in volumes])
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
                if t["format"] not in COLLECTED:
                    continue
                if trades.pick_parent(t, parents) != comic_id:
                    continue
                have = wanted = 0
                for iid, status, loc, vol in c.execute("select issue_id, status, location, trade_volume from issues "
                                                       "where comic_id = ? and annual = 0", (t["comic_id"],)).fetchall():
                    on_disk = _has_file(c, t["comic_id"], iid, 0)
                    got = on_disk or (not from_disk and _recorded_have(status, loc))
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
        got = self._kept("comics_info", lambda c: {
            cid: dict(comic_id=cid, name=name, year=year, publisher=pub, have=have, total=total)
            for cid, name, year, pub, have, total in
            c.execute("select comic_id, name, year, publisher, have, total from series order by rowid")})
        return {cid: dict(i) for cid, i in got.items()}

    def held_counts(self, today: str, annuals_on: bool) -> dict:
        """comic_id -> (issues had, issues out) as the library home counts them; {} before the library index has run."""
        return dict(self._kept(("held_counts", today, annuals_on), lambda c: _held_counts(c, annuals_on, today)))

    def series_volume(self, comic_id: str):
        return self._read(lambda c: _volume(c, comic_id))

    def comic_for_issue(self, issue_id: str):
        def q(c):
            # the issues first, then annuals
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
            date = next((d for d in (idate, rdate) if _valid(d)), None)
            out = dict(series=name or sname, number=str(number), year=int(date[:4]) if date else None,
                       cover_date=date, volume=volume, publisher=pub, series_name=sname,
                       start_year=str(syear) if syear else None, location=str(loc) if loc else None, annual=annual,
                       trade_volume=tvol)
            return _with_shape(out, _shape(c, comic_id))
        return self._read(q)

    # ---------- bundles: one file, several issues ----------

    def set_bundle(self, key: str, spec: str) -> dict:
        """Record that the file holds the issues in spec ("1-4, 6": numbers of its own series, not annuals), or
        nothing more than its own issue when spec is empty. KeyError for an unknown or unmatched file, ValueError
        for a range that can't be read or names no issue of the series."""
        spans = bundle_ranges.parse(spec)

        def q(c):
            f = c.execute("select comic_id, issue_id, annual from files where key = ? and issue_id is not null "
                          "and variant is null", (key,)).fetchone()
            if f is None:
                raise KeyError(key)
            cid, own, own_annual = f
            got = [(iid, num) for iid, num in c.execute(
                "select issue_id, number from issues where comic_id = ? and annual = 0 order by int_number, rowid",
                (cid,)) if bundle_ranges.covers(spans, num)]
            if spans and not got:
                raise ValueError("The series has no issue %s" % spec.strip())
            c.execute("delete from bundles where key = ?", (key,))
            c.execute("delete from bundle_specs where key = ?", (key,))
            if spans:
                c.executemany("insert into bundles (key, comic_id, issue_id, annual) values (?, ?, ?, 0)",
                              [(key, cid, iid) for iid, _ in got if not (iid == own and not own_annual)])
                c.execute("insert into bundle_specs (key, spec) values (?, ?)", (key, spec.strip()))
            return {"covers": [str(n) for _, n in got], "spec": spec.strip() if spans else ""}
        return self._write(q)

    def bundle_of(self, key: str):
        """The range a file was given as a bundle, or None."""
        r = self._read(lambda c: c.execute("select spec from bundle_specs where key = ?", (key,)).fetchone())
        return r[0] if r else None

    def record_auto_download(self, at: float, issue_id: str, source: str, how: str, issue: dict = None, session: float = None):
        """One download automatic search ("auto", or "upgrade" for a scan's digital copy), the RSS watch ("rss") or a
        retry ("retry") queued. issue is kept for the log; session is when the automatic run it belongs to started."""
        i = issue or {}
        self._read(lambda c: c.execute(
            "insert into auto_downloads (at, issue_id, source, how, session, comic_id, series, year, number, annual) "
            "values (?, ?, ?, ?, ?, ?, ?, (select year from series where comic_id = ?), ?, ?)",
            (at, issue_id, source, how, session, i.get("comic_id"), i.get("series"), i.get("comic_id"), i.get("number"),
             1 if i.get("annual") else 0)))

    def auto_log(self, annuals_on: bool, today: str):
        """(every automatic download, oldest first; comic_id -> the ids of the issues it still wants, as the Wanted page
        counts them, for each series in the catalogue)."""
        cols = ("at", "issue_id", "how", "session", "comic_id", "series", "year", "number", "annual")

        def q(c):
            rows = [dict(zip(cols, r)) for r in c.execute("select %s from auto_downloads order by at, rowid" % ", ".join(cols))]
            for r in rows:
                r["annual"] = bool(r["annual"])
            wanted = {cid: [] for cid, in c.execute(
                "select comic_id from series where comic_id in (select comic_id from auto_downloads)")}
            if wanted:
                for i in _missing(c, None, "wanted", annuals_on, today):
                    if i["comic_id"] in wanted:
                        wanted[i["comic_id"]].append(i["issue_id"])
            return rows, wanted
        rows, wanted = self._kept(("auto_log", annuals_on, today), q)
        return [dict(r) for r in rows], wanted

    def auto_queued_since(self, t: float, how: str = None) -> int:
        """Downloads queued automatically since t (all kinds, or one: auto, rss, retry)."""
        if how is None:
            return self._read(lambda c: c.execute("select count(*) from auto_downloads where at >= ?", (t,)).fetchone()[0])
        return self._read(lambda c: c.execute("select count(*) from auto_downloads where at >= ? and how = ?",
                                              (t, how)).fetchone()[0])

    def auto_ids_since(self, t: float) -> set:
        """The issues something was queued for automatically since t."""
        return {r[0] for r in self._read(lambda c: c.execute("select issue_id from auto_downloads where at >= ?", (t,)).fetchall())}

    def upgrade_searched(self) -> dict:
        """(issue_id, annual) -> when automatic search last looked for a digital copy of it."""
        return {(r[0], r[1]): r[2] for r in self._read(
            lambda c: c.execute("select issue_id, annual, at from upgrade_searches").fetchall())}

    def record_upgrade_searches(self, issues, now: float):
        """issues: [(issue_id, annual)] just looked for."""
        self._write(lambda c: c.executemany("insert or replace into upgrade_searches (issue_id, annual, at) values (?, ?, ?)",
                                            [(i, 1 if a else 0, now) for i, a in issues]))

    def not_to_upgrade(self) -> tuple:
        """(paused series' ids, bundle files' keys): what an automatic upgrade leaves alone."""
        return self._read(lambda c: ({r[0] for r in c.execute("select comic_id from series where status = ?", (PAUSED,))},
                                     {r[0] for r in c.execute("select key from bundle_specs")}))

    # ---------- the RSS watch and failed releases ----------

    def rss_unseen(self, guids, now: float, keep: float = 14 * 86400.0) -> list:
        """The guids not looked at before, in order; all of them are remembered from now (for keep seconds)."""
        def q(c):
            c.execute("delete from rss_seen where at < ?", (now - keep,))
            seen = set()
            for i in range(0, len(guids), 500):
                part = guids[i:i + 500]
                seen |= {g for (g,) in c.execute("select guid from rss_seen where guid in (%s)" % ",".join("?" * len(part)), part)}
            c.executemany("insert or ignore into rss_seen (guid, at) values (?, ?)", [(g, now) for g in guids])
            return [g for g in guids if g not in seen]
        return self._read(q)

    def record_bad_release(self, issue_id: str, annual: bool, name: str, source: str, why: str, at: float):
        self._read(lambda c: c.execute(
            "insert into bad_releases (issue_id, annual, name, source, why, at) values (?, ?, ?, ?, ?, ?)",
            (issue_id, 1 if annual else 0, name, source, why, at)))

    def bad_releases(self, issue_id: str, annual: bool) -> dict:
        """{lowercased release name: why it failed} for one issue."""
        return {n.lower(): w for n, w in self._read(lambda c: c.execute(
            "select name, why from bad_releases where issue_id = ? and annual = ? order by at",
            (issue_id, 1 if annual else 0)).fetchall())}

    def record_searches(self, comic_id: str, outcomes, now: float):
        """[(issue_id, annual, found)] from one finished search."""
        self._read(lambda c: c.executemany(
            "insert into searches (comic_id, issue_id, annual, searched_at, found) values (?, ?, ?, ?, ?)",
            [(comic_id, iid, 1 if a else 0, now, 1 if found else 0) for iid, a, found in outcomes]))

    # ---------- the library index ----------

    def index_inputs(self):
        """(series rows, issue rows, assignments) as library_index.SeriesIndex.build takes them."""
        def q(c):
            series = c.execute("select comic_id, name, location, format, language from series").fetchall()
            issues = c.execute("select comic_id, issue_id, annual, number, issue_date, release_date, location "
                               "from issues").fetchall()
            assigned = {k: (cid, iid, a) for k, cid, iid, a in
                        c.execute("select key, comic_id, issue_id, annual from assignments")}
            return series, issues, assigned
        return self._read(q)

    def match_signature(self) -> str:
        """Changes whenever a series or issue a file name could match is added, removed or renumbered."""
        def q(c):
            h = hashlib.sha1(repr(languages.wanted()).encode("utf-8"))
            for r in c.execute("select comic_id, name, year, format, language from series order by comic_id"):
                h.update(repr(tuple(r)).encode("utf-8"))
            h.update(repr(tuple(c.execute(
                "select count(*), max(rowid), total(int_number), count(issue_date), count(release_date) from issues"
            ).fetchone())).encode("utf-8"))
            return h.hexdigest()
        return self._read(q)

    DROP_COLS = ("key", "path", "size", "mtime", "kind", "reason", "comic_id", "issue_id", "annual", "basis", "tried_at")

    def drop_files(self) -> list:
        """What is remembered about the drop folder's files that couldn't be filed: dicts by DROP_COLS."""
        return self._read(lambda c: [dict(zip(self.DROP_COLS, r)) for r in
                                     c.execute("select %s from drop_files" % ", ".join(self.DROP_COLS))])

    def drop_remember(self, row: dict):
        self._write(lambda c: c.execute("insert or replace into drop_files (%s) values (%s)" % (
            ", ".join(self.DROP_COLS), ", ".join("?" * len(self.DROP_COLS))), [row[k] for k in self.DROP_COLS]))

    def drop_forget(self, keys):
        self._write(lambda c: c.executemany("delete from drop_files where key = ?", [(k,) for k in keys]))

    def extra_covers_done(self) -> set:
        """Keys of the comics whose extra covers were seen to, and not undone since."""
        return self._read(lambda c: {k for (k,) in c.execute(
            "select e.key from extra_covers e left join journal_batches b on b.id = e.batch "
            "where e.batch is null or b.undone_at is null")})

    def extra_covers_mark(self, key: str, batch):
        self._write(lambda c: c.execute("insert or replace into extra_covers (key, batch, at) values (?, ?, ?)",
                                        (key, batch, time.time())))

    def extra_covers_unmark(self, key: str):
        self._write(lambda c: c.execute("delete from extra_covers where key = ?", (key,)))

    def connecting_list(self) -> list:
        """The connecting covers' pictures saved by hand, oldest first."""
        return self._read(lambda c: [{"id": i, "pieces": json.loads(p)} for i, p in c.execute(
            "select id, pieces from connecting_pictures order by id")])

    def connecting_write(self, pieces: list, drop: list, change: dict) -> int:
        """In one go: remove the pictures in drop, give those in change (id -> pieces) their new pieces, add one."""
        def q(c):
            c.executemany("delete from connecting_pictures where id = ?", [(i,) for i in drop])
            c.executemany("update connecting_pictures set pieces = ? where id = ?",
                          [(json.dumps(p), i) for i, p in change.items()])
            return c.execute("insert into connecting_pictures (pieces, at) values (?, ?)",
                             (json.dumps(pieces), time.time())).lastrowid
        return self._write(q)

    def connecting_forget(self, pid: int) -> bool:
        return self._write(lambda c: c.execute("delete from connecting_pictures where id = ?", (pid,)).rowcount) > 0

    def replace_files(self, rows: list, finished_at: float, first_dates=None):
        """The whole index, swapped in at once: readers see the old one or the new one, never half. An issue not here
        before is dated now, or by first_dates (file key -> time) when this pass dates what was here already."""
        def q(c):
            c.execute("begin immediate")
            try:
                c.execute("delete from files")
                c.executemany("insert into files (%s) values (%s)" % (", ".join(FILE_COLS), ", ".join("?" * len(FILE_COLS))),
                              [_file_values(r) for r in rows])
                dates = first_dates or {}
                _date_added(c, sorted(((r, dates.get(r["key"], finished_at)) for r in rows), key=lambda x: x[1]))
                if first_dates:
                    c.execute("insert or ignore into meta (key, value) values ('added_dated', '1')")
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
            _date_added(c, [(row, row.get("seen_at") or time.time())])
        self._read(q)

    def filed_times(self):
        """[(path, when)] of every file the app filed and didn't take back, oldest first; None once the issues that were
        here before dates were kept have theirs."""
        def q(c):
            if c.execute("select 1 from meta where key = 'added_dated'").fetchone():
                return None
            return c.execute("select j.dst, b.at from journal j join journal_batches b on b.id = j.batch where b.kind = 'file' "
                             "and b.undone_at is null and j.op = 'move' and j.dst is not null order by b.at").fetchall()
        return self._read(q)

    def set_issue_file_name(self, comic_id: str, issue_id: str, annual, name: str):
        """The file name the catalogue records for an issue (what the library index matches by name), after a
        download is filed for it."""
        self._read(lambda c: c.execute(
            "update issues set location = ? where comic_id = ? and issue_id = ? and annual = ?",
            (name, comic_id, issue_id, 1 if annual else 0)))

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
        """Whether the library index has ever finished a pass: until then, counts come from the catalogue's record."""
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
        """(comic_id, issue_id, annual) -> series, number, year, status: for listing files by issue. Shared: not to be
        changed."""
        def q(c):
            out = {}
            for cid, iid, a, name, num, status, idate, rdate, deleted in c.execute(
                    "select comic_id, issue_id, annual, series_name, number, status, issue_date, release_date, deleted "
                    "from issues"):
                d = _effective_date(rdate, idate)
                out[(cid, iid, a)] = dict(series=name, number=str(num), year=int(d[:4]) if d else None, status=status,
                                          deleted=bool(deleted))
            return out
        return self._kept("issue_info", q)

    # ---------- read models for the interface ----------

    def shelf(self, today: str, annuals_on: bool, comic_id: str = None) -> list:
        """One row per series for the library home: total out, have, digital, wanted, scans, ongoing, read, begun, and when
        the newest of its issues here came in (added). Or one series' row alone (comic_id)."""
        def q(c):
            from_disk = _indexed(c)
            files = _copies_by_issue(c, comic_id)
            one, args = ("", ()) if comic_id is None else (" and a.comic_id = ?", (comic_id,))
            wanted = {}
            for i in _missing(c, comic_id, "wanted", annuals_on, today):
                wanted[i["comic_id"]] = wanted.get(i["comic_id"], 0) + 1
            opened = {(r[0], r[1], r[2]): r[3] for r in c.execute("select comic_id, issue_id, annual, finished from reading")}
            lo, hi = _window(today)
            counts = {}
            for cid, iid, a, status, loc, idate, rdate in _issue_rows(c, comic_id, annuals_on):
                n = counts.setdefault(cid, dict(total=0, have=0, digital=0, scans=0, ongoing=False, read=0, begun=0))
                d = _effective_date(rdate, idate)
                if d is not None and lo <= d <= hi:
                    n["ongoing"] = True
                if d is not None and d > today:
                    continue
                n["total"] += 1
                mine = files.get((cid, iid, a))
                if (mine or not from_disk) and (cid, iid, a) in opened:  # of the ones here
                    n["begun"] += 1
                    n["read"] += bool(opened[(cid, iid, a)])
                if from_disk:
                    if mine:
                        n["have"] += 1
                        kinds = {f["kind"] for f in mine}
                        n["digital"] += "digital" in kinds
                        n["scans"] += kinds == {"scan"}
                elif _recorded_have(status, loc):
                    n["have"] += 1
            out, grouped = [], franchises.by_series(c)
            added = dict(c.execute("select a.comic_id, max(a.at) from added a where exists (select 1 from files f where "
                                   "f.comic_id = a.comic_id and f.issue_id = a.issue_id and f.annual = a.annual and "
                                   "f.variant is null)" + one + " group by a.comic_id", args))
            own = {cid: (_best(files.get((cid, iid, a))) or {}).get("size") for cid, (iid, a) in _own_series(c).items()}
            for cid, name, year, pub, status, skip, fmt, trades in c.execute(
                    "select comic_id, name, year, publisher, status, skip_annuals, format, trades from series a where 1" + one +
                    " order by rowid", args):
                n = counts.get(cid, dict(total=0, have=0, digital=0, scans=0, ongoing=False, read=0, begun=0))
                out.append(dict(comic_id=cid, name=name, year=year, publisher=pub, status=status,
                                paused=status == PAUSED, skip_annuals=bool(skip), format=fmt, trades=trades,
                                own_cover=own.get(cid), wanted=wanted.get(cid, 0), added=added.get(cid),
                                franchises=grouped.get(cid, []), **n))
            return out
        return [dict(r) for r in self._kept(("shelf", today, annuals_on, comic_id), q)]

    def shelf_page(self, today: str, annuals_on: bool) -> str:
        """What the library page shows, as JSON that lacks its closing bracket: making it takes longer than sending it."""
        def work():
            rows = self.shelf(today, annuals_on)
            return json.dumps({
                "series": rows, "publishers": sorted({r["publisher"] for r in rows if r["publisher"]}, key=str.lower),
                "franchises": [{k: f[k] for k in ("id", "name", "kind", "count")} for f in self.franchise_list()
                               if f["count"] and not f["hidden"]]}, ensure_ascii=False)[:-1]
        return store.remembered(self.path, ("shelf_page", today, annuals_on), work)

    def week_issues(self, mon: str, sun: str, today: str, annuals_on: bool) -> list:
        """The catalogue's issues whose effective date (store date, else cover date) falls in [mon, sun], with the
        series page's status words, sorted by publisher, series and number (issues before annuals)."""
        def q(c):
            from_disk = _indexed(c)
            files = _files_by_issue(c, None)
            out = []
            for cid, iid, a, num, inum, status, loc, idate, rdate, cover, sname, pub in c.execute("""
                    select i.comic_id, i.issue_id, i.annual, i.number, i.int_number, i.status, i.location,
                           i.issue_date, i.release_date, i.cover_url, s.name, s.publisher
                    from issues i join series s on s.comic_id = i.comic_id
                    where i.deleted = 0 or i.annual = 0"""):
                if a and not annuals_on:
                    continue
                d = _effective_date(rdate, idate)
                if d is None or not mon <= d <= sun:
                    continue
                mine = files.get((cid, iid, a), ([], 0))[0]
                out.append(dict(comic_id=cid, series=sname, publisher=pub, issue_id=iid, annual=a, number=num,
                                date=d, cover_url=cover,
                                status=_issue_status(status, loc, mine, d, today, from_disk), _n=inum or 0))
            out.sort(key=lambda i: ((i["publisher"] or "").lower(), (i["series"] or "").lower(), i["annual"],
                                    i["_n"], str(i["number"])))
            for i in out:
                del i["_n"]
            return out
        return [dict(i) for i in self._kept(("week_issues", mon, sun, today, annuals_on), q)]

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
            own = {(i, a) for i, a in c.execute("select issue_id, annual from own_covers where comic_id = ?", (comic_id,))}
            urls = {(i, a): u for i, a, u in c.execute("select issue_id, annual, cover_url from issues where comic_id = ?", (comic_id,))}
            out = []
            for r, annual in _gallery_rows(c, comic_id, annuals_on):
                iid, cid, num, status, loc, idate, rdate, source = r
                a = 1 if annual else 0
                mine, variants = files.get((cid, iid, a), ([], 0))
                d = _effective_date(rdate, idate)
                i = dict(issue_id=iid, comic_id=cid, annual=annual, number=str(num), year=int(d[:4]) if d else None,
                         cover_date=idate or None, release_date=rdate or None, source=source,
                         files=mine, best=_best(mine), variants=variants, retry_after=None,
                         format="issues" if annual else shape["format"], count=shape["count"],
                         trade_volume=None if annual else vols.get(iid))
                i["own_cover"] = _own_mark(i["best"], urls.get((iid, a)), (iid, a) in own)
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
        timed, now = now is not None, time.time() if now is None else now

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
        return self._read(q) if timed else [dict(i) for i in self._kept(("dead_ends", today, annuals_on), q, lasts=60)]

    def issue_cover_url(self, comic_id: str, issue_id: str, annual) -> str:
        def q(c):
            r = c.execute("select cover_url from issues where comic_id = ? and issue_id = ? and annual = ?",
                          (comic_id, issue_id, 1 if annual else 0)).fetchone()
            return r[0] if r and r[0] else None
        return self._read(q)

    def set_own_covers(self, comic_id: str, keys, on: bool) -> int:
        """Show these issues, (issue_id, annual) pairs, with their own comic's first page, or with ComicVine's picture
        again. How many changed; ones that aren't in the series are passed over."""
        def q(c):
            n = 0
            for iid, a in keys:
                args = (comic_id, iid, 1 if a else 0)
                n += c.execute("insert or ignore into own_covers (comic_id, issue_id, annual) select comic_id, issue_id, annual "
                               "from issues where comic_id = ? and issue_id = ? and annual = ?" if on else
                               "delete from own_covers where comic_id = ? and issue_id = ? and annual = ?", args).rowcount
            return n
        return self._write(q)

    def cover_file(self, comic_id: str, issue_id: str, annual):
        """The issue's best copy, whose first page is its cover: {key, path, size, mtime}, or None. Never a bundle's file."""
        def q(c):
            return _best([dict(key=k, path=p, size=s, mtime=m, height=h, kind=kind) for k, p, s, m, h, kind in c.execute(
                "select key, path, size, mtime, height, kind from files where comic_id = ? and issue_id = ? and annual = ? "
                "and variant is null", (comic_id, issue_id, 1 if annual else 0))])
        return self._read(q)

    def own_cover(self, comic_id: str, issue_id: str, annual):
        """cover_file for an issue set to show its own comic's cover, else None."""
        on = self._read(lambda c: c.execute("select 1 from own_covers where comic_id = ? and issue_id = ? and annual = ?",
                                            (comic_id, issue_id, 1 if annual else 0)).fetchone())
        return self.cover_file(comic_id, issue_id, annual) if on else None

    def own_series_cover(self, comic_id: str):
        """(issue_id, annual) of the issue whose cover is the series' picture, when it shows its own comic's; else None."""
        return self._read(lambda c: _own_series(c, comic_id).get(comic_id))

    def series_cover_url(self, comic_id: str) -> str:
        def q(c):
            r = c.execute("select cover_url from series where comic_id = ?", (comic_id,)).fetchone()
            return r[0] if r and r[0] else None
        return self._read(q)

    def settings_get(self, key: str, default):
        # all of them at once: a page asks for dozens
        kept = self._kept("settings", lambda c: dict(c.execute("select key, value from meta where key like 'setting:%'")))
        r = kept.get("setting:" + key)
        return default if r is None else json.loads(r)

    def cv_issue_cached(self, issue_id: str):
        r = self._read(lambda c: c.execute("select json from cv_issue_details where issue_id = ?",
                                           (str(issue_id),)).fetchone())
        return json.loads(r[0]) if r else None

    def cache_cv_issue(self, issue_id: str, details: dict, now: float, version: int = comicvine.FIELDS_VERSION):
        """Keep an issue's details (one transaction, so later credit rows can join it)."""
        def w(c):
            c.execute(
                "insert into cv_issue_details (issue_id, json, fetched_at, fields_version) values (?, ?, ?, ?) "
                "on conflict(issue_id) do update set json = excluded.json, fetched_at = excluded.fetched_at, "
                "fields_version = excluded.fields_version", (str(issue_id), json.dumps(details), now, version))
            _write_credits(c, str(issue_id), details)
        self._write(w)

    def rebuild_cv_credits(self) -> int:
        """Re-derive every issue's credit rows from its stored details, CREDIT_BATCH issues per write so the write
        lock is never held for the whole cache; returns how many issues were done."""
        ids = self._read(lambda c: [r[0] for r in c.execute("select issue_id from cv_issue_details order by 1")])
        done = 0
        for i in range(0, len(ids), CREDIT_BATCH):
            chunk = ids[i:i + CREDIT_BATCH]
            raws = self._read(lambda c: c.execute(
                "select issue_id, json from cv_issue_details where issue_id in (%s)" % ",".join("?" * len(chunk)),
                chunk).fetchall())
            parsed = []
            for issue_id, raw in raws:
                try:
                    parsed.append((issue_id, json.loads(raw)))
                except ValueError:
                    log.warning("ComicVine details for issue %s are not valid JSON; its credits are left as they were",
                                issue_id)

            def w(c, parsed=parsed):
                for issue_id, d in parsed:
                    _write_credits(c, issue_id, d)
            self._write(w)
            done += len(parsed)
        return done

    def refresh_cv_credits(self) -> int:
        """Rebuild the credits only when the rules for reading them have changed since they were last rebuilt: every
        save keeps them right, and rewriting them all keeps the drive busy for minutes. How many issues were done."""
        rules = _credit_rules()
        kept = self._read(lambda c: c.execute("select value from meta where key = ?", (CREDITS_BY,)).fetchone())
        if kept and kept[0] == rules:
            return 0
        n = self.rebuild_cv_credits()
        self._write(lambda c: c.execute("insert into meta (key, value) values (?, ?) on conflict(key) do update set "
                                        "value = excluded.value", (CREDITS_BY, rules)))
        return n

    def cv_issue_versions(self) -> dict:
        """issue id -> fields_version of every stored details row."""
        return self._read(lambda c: {r[0]: r[1] for r in c.execute("select issue_id, fields_version from cv_issue_details")})

    def cv_issue_version(self, issue_id: str):
        r = self._read(lambda c: c.execute("select fields_version from cv_issue_details where issue_id = ?",
                                           (str(issue_id),)).fetchone())
        return r[0] if r else None

    def cv_issue_cached_ids(self) -> set:
        return self._read(lambda c: {r[0] for r in c.execute("select issue_id from cv_issue_details")})

    def settings_set(self, key: str, value):
        self._read(lambda c: c.execute(
            "insert into meta (key, value) values (?, ?) on conflict(key) do update set value = excluded.value",
            ("setting:" + key, json.dumps(value))))

    # ---------- the login (access.py): fingerprints only ----------

    def access_password(self, key: str, kept: dict):
        """Keep the new password's fingerprint and end every key, together."""
        def q(c):
            c.execute("insert into meta (key, value) values (?, ?) on conflict(key) do update set value = excluded.value",
                      ("setting:" + key, json.dumps(kept)))
            c.execute("delete from access_keys")
        self._write(q)

    def access_keys(self) -> list:
        cols = ("id", "kind", "hash", "name", "created", "used", "ends")
        return self._read(lambda c: [dict(zip(cols, r)) for r in
                                     c.execute("select %s from access_keys order by id" % ", ".join(cols))])

    def access_add(self, kind: str, fingerprint: str, name: str, now: float, ends):
        self._read(lambda c: c.execute("insert into access_keys (kind, hash, name, created, used, ends) "
                                       "values (?, ?, ?, ?, ?, ?)", (kind, fingerprint, name, now, now, ends)))

    def access_used(self, kid: int, now: float):
        self._read(lambda c: c.execute("update access_keys set used = ? where id = ?", (now, kid)))

    def access_forget(self, kid):
        """One key by its id, or every device's (None)."""
        self._read(lambda c: c.execute("delete from access_keys where kind = 'device'") if kid is None else
                   c.execute("delete from access_keys where id = ?", (kid,)))


EDITED = "setting:catalogue_edited"  # set by the first edit made here
SERIES_FIELDS = ("name", "year", "publisher", "location", "status", "skip_annuals", "format", "format_source", "trades",
                 "alt_names", "language")
FIELD_NAMES = dict(name="name", year="start year", publisher="publisher", location="folder", status="pause",
                   skip_annuals="skip annuals setting", format="format", format_source="format source",
                   trades="trades setting", alt_names="other names", language="language")


def _credit_rules() -> str:
    """A fingerprint of the code that turns an issue's details into credits: a new one means they need rebuilding."""
    return hashlib.sha1((inspect.getsource(credits) + inspect.getsource(_write_credits)).encode("utf-8")).hexdigest()


def _write_credits(c, issue_id, details):
    """Replace one issue's credit rows with those its details give, and note the credited names."""
    c.execute("delete from cv_issue_credit where issue_id = ?", (issue_id,))
    c.executemany("insert or ignore into cv_issue_credit (issue_id, kind, entity_id, role) values (?, ?, ?, ?)",
                  [(issue_id, k, i, r) for k, i, r in credits.credit_rows(details)])
    cvdb.CvStore.touch_entities(c, credits.names(details) + credits.first_names(details))
    # the issue-sourced firsts of this issue are re-derived; an entity-sourced row is never replaced by one
    c.execute("delete from cv_first_appearance where issue_id = ? and source = 'issue'", (issue_id,))
    c.executemany("insert into cv_first_appearance (kind, entity_id, issue_id, source) values (?, ?, ?, 'issue') "
                  "on conflict (kind, entity_id) do update set issue_id = excluded.issue_id, source = 'issue' "
                  "where cv_first_appearance.source <> 'entity'",
                  [(k, i, issue_id) for k, i in credits.first_rows(details)])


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
    if change["kind"] in ("franchise", "franchise_new", "franchise_edit"):
        return franchises.revert(c, change)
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


@functools.lru_cache(maxsize=50000)  # every count asks it of every issue, and most dates come up many times
def _valid(d) -> bool:
    return bool(d) and bool(_DATE.match(d)) and d != "0000-00-00"


def _effective_date(release, issue):
    """The release date when it's a real date, else the cover date, else None."""
    if _valid(release):
        return release
    return issue if _valid(issue) else None


effective_date = _effective_date  # for trades.add_from_cv


def _recorded_have(status, location) -> bool:
    """Have by the catalogue's own record (status and filename), used until the library index has run."""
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
    where, args = ("" if comic_id is None else " and f.comic_id = ?"), ([] if comic_id is None else [comic_id])
    counted = "left join page_counts p on p.key = f.key and p.size = coalesce(f.size, 0) and p.mtime = coalesce(f.mtime, 0) "
    for cid, iid, a, path, kind, height, grp, tags, size, variant, key, pages in c.execute(
            "select f.comic_id, f.issue_id, f.annual, f.path, f.kind, f.height, f.grp, f.tags, f.size, f.variant, f.key, p.pages "
            "from files f " + counted + "where f.issue_id is not null" + where, args):
        e = out.setdefault((cid, iid, a), ([], 0))
        if variant is not None:
            out[(cid, iid, a)] = (e[0], e[1] + 1)
        else:
            e[0].append(dict(path=path, kind=kind, height=height, grp=grp,
                             tags=json.loads(tags) if tags else [], size=size, key=key, pages=pages))
    for cid, iid, a, path, kind, height, grp, tags, size, key, pages in c.execute(
            "select b.comic_id, b.issue_id, b.annual, f.path, f.kind, f.height, f.grp, f.tags, f.size, f.key, p.pages "
            "from bundles b join files f on f.key = b.key and f.variant is null " + counted
            + ("" if comic_id is None else " where b.comic_id = ?"), args):
        e = out.setdefault((cid, iid, a), ([], 0))
        e[0].append(dict(path=path, kind=kind, height=height, grp=grp, tags=json.loads(tags) if tags else [],
                         size=size, key=key, pages=pages, bundle=True))
    return out


def _copies_by_issue(c, comic_id):
    """(comic_id, issue_id, annual) -> its files' kind, height and size: all that counting needs of them."""
    out = {}
    where, args = ("", ()) if comic_id is None else (" and f.comic_id = ?", (comic_id,))
    rows = c.execute("select f.comic_id, f.issue_id, f.annual, f.kind, f.height, f.size from files f "
                     "where f.issue_id is not null and f.variant is null" + where, args).fetchall()
    rows += c.execute("select b.comic_id, b.issue_id, b.annual, f.kind, f.height, f.size from bundles b "
                      "join files f on f.key = b.key and f.variant is null where 1" + where.replace("f.", "b."), args).fetchall()
    for cid, iid, a, kind, height, size in rows:
        out.setdefault((cid, iid, a), []).append(dict(kind=kind, height=height, size=size))
    return out


def _has_file(c, comic_id, issue_id, annual) -> bool:
    """A matched file that isn't a variant is on disk for the issue, its own or a bundle's."""
    return c.execute("select 1 from files where comic_id = ? and issue_id = ? and annual = ? and variant is null "
                     "union all select 1 from bundles b join files f on f.key = b.key and f.variant is null "
                     "where b.comic_id = ? and b.issue_id = ? and b.annual = ? limit 1",
                     (comic_id, issue_id, annual) * 2).fetchone() is not None


def _own_series(c, comic_id=None) -> dict:
    """comic_id -> (issue_id, annual): the series whose picture on ComicVine is the cover of an issue shown with its own
    comic's (the same picture, whatever its size)."""
    where, args = ("", ()) if comic_id is None else (" where o.comic_id = ?", (comic_id,))
    out = {}
    for cid, iid, a, mine, whole in c.execute(
            "select o.comic_id, o.issue_id, o.annual, i.cover_url, s.cover_url from own_covers o "
            "join issues i on i.comic_id = o.comic_id and i.issue_id = o.issue_id and i.annual = o.annual "
            "join series s on s.comic_id = o.comic_id" + where, args):
        if mine and whole and mine.rpartition("/")[2] == whole.rpartition("/")[2]:
            out[cid] = (iid, a)
    return out


def _own_mark(best, url, on):
    """What the pages are told: None with nothing to choose between, 0 for ComicVine's cover, else the comic's own (its
    size, so that a new copy's cover has a new address and isn't taken from the browser's cache)."""
    if not best or best.get("bundle") or not url:
        return None
    return (best["size"] or 1) if on else 0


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
    """The catalogue's issue statuses, read as the app's two: Wanted (Wanted, Snatched, Missing file) or Skipped."""
    return "Wanted" if status in WANTED else "Skipped"


def _dead_end_history(c, comic_id):
    hist = {}
    args = [] if comic_id is None else [comic_id]
    for cid, iid, a, t, found in c.execute(
            "select comic_id, issue_id, annual, searched_at, found from searches %s order by searched_at desc"
            % ("" if comic_id is None else "where comic_id = ?"), args):
        h = hist.setdefault((cid, iid, a), [])
        if len(h) < 3:
            h.append((t, found))
    return hist


def _empty_run(h) -> int:
    """How many of the latest searches (newest first, up to 3) in a row found nothing."""
    n = 0
    for _, found in h:
        if found:
            break
        n += 1
    return n


def next_try(h):
    """When an issue with this search history (newest first) is next worth searching, or None for now."""
    n = _empty_run(h)
    return h[0][0] + WAIT_AFTER[min(n, 3)] if n else None


def _dead_until(h, now):
    """The retry time while two or more searches in a row found nothing and the wait isn't over, else None."""
    if _empty_run(h) >= 2 and now < next_try(h):
        return next_try(h)
    return None


def _file_values(r):
    return tuple(json.dumps(r.get("tags") or []) if k == "tags" else r.get(k) for k in FILE_COLS)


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


def _missing(c, comic_id, mode, annuals_on, today, dated=False):
    res = []
    from_disk = _indexed(c)
    held = {}  # comic_id -> (paused, skip annuals): wanted mode leaves those out
    if mode == "wanted":
        held = {cid: (st == PAUSED, bool(sk)) for cid, st, sk in
                c.execute("select comic_id, status, skip_annuals from series")}
    for r, annual in _candidates(c, comic_id, annuals_on):
        iid, cid, name, num, _, status, idate, rdate = r
        d = _effective_date(rdate, idate)
        if d is not None and d > today:
            continue
        if from_disk and status == "Downloaded":  # recorded as had, but not on disk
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
        if dated:
            res[-1]["date"] = d
    return res


def _date_added(c, dated):
    """Give each (file row, time)'s issue that time as its date added, unless it has one. Variant covers don't count."""
    c.executemany("insert or ignore into added (comic_id, issue_id, annual, at) values (?, ?, ?, ?)",
                  [(r["comic_id"], r["issue_id"], 1 if r.get("annual") else 0, at) for r, at in dated
                   if r.get("issue_id") and not r.get("variant")])


def _held_counts(c, annuals_on, today):
    """comic_id -> (issues on disk, issues out); the counts kept with a series are only what Mylar last recorded."""
    out = {}
    if _indexed(c):
        for cid, annual, idate, rdate, had in c.execute(
                "select comic_id, annual, issue_date, release_date, " + _ON_DISK + " from issues where annual = 0 or deleted = 0"):
            d = _effective_date(rdate, idate)
            if annual and not annuals_on or d is not None and d > today:
                continue
            have, total = out.get(cid, (0, 0))
            out[cid] = (have + had, total + 1)
    return out


def _mark_dead_ends(c, comic_id, items, now):
    if not items:
        return
    hist = _dead_end_history(c, comic_id)
    for i in items:
        retry = _dead_until(hist.get((i["comic_id"], i["issue_id"], 1 if i["annual"] else 0), []), now)
        if retry is not None:
            i["status"], i["retry_after"] = DEAD_END, retry

# manga publishers: ComicVine lists a manga's volumes as its issues, and releases name them "v13"
MANGA_PUBLISHERS = ("viz", "kodansha", "yen press", "seven seas", "vertical", "tokyopop", "square enix", "ghost ship",
                    "udon", "denpa", "j-novel", "one peace", "digital manga", "del rey manga", "shueisha", "shogakukan",
                    "kadokawa", "hakusensha", "futabasha", "airship", "dark horse manga", "cmx")
VOLUME_GAP_DAYS = 75  # monthly comics come out about 30 days apart; manga volumes, months apart


def by_volume(dates) -> bool:
    """Whether a series' issues are volumes (manga: "v13" is #13), by how far apart they come out: the middle gap
    between issue dates is VOLUME_GAP_DAYS or more. Needs three dated issues to tell."""
    import datetime
    days = []
    for d in dates:
        try:
            days.append(datetime.date.fromisoformat(d[:10]).toordinal())
        except (TypeError, ValueError):
            pass  # undated, "0000-00-00", or a month alone
    days.sort()
    gaps = sorted(b - a for a, b in zip(days, days[1:]))
    return len(gaps) >= 2 and gaps[len(gaps) // 2] >= VOLUME_GAP_DAYS


def manga_publisher(publisher) -> bool:
    p = (publisher or "").lower()
    return any(p == m or p.startswith(m + " ") for m in MANGA_PUBLISHERS)


def _names(name, alt) -> frozenset:
    return frozenset(k for n in [name or "", *json.loads(alt or "[]")] for k in
                     (matcher.normalise_series(n), matcher.normalise_series(n, False)) if k)


def _all_names(c) -> dict:
    """{comic_id: the names it can be read by} of the series of single issues."""
    return {cid: _names(name, alt) for cid, name, alt in
            c.execute("select comic_id, name, alt_names from series where format = 'issues'")}


def _years(c, comic_ids) -> dict:
    """{(annual, number): the cover and store years of that issue in any of these series}."""
    out = {}
    for cid in comic_ids:
        for num, annual, idate, rdate in c.execute("select number, annual, issue_date, release_date from issues "
                                                   "where comic_id = ? and deleted = 0", (cid,)):
            years = {int(d[:4]) for d in (idate, rdate) if _valid(d)}
            if years:
                out.setdefault((bool(annual), matcher.normalise_issue(str(num))), set()).update(years)
    return out


def _rivals(c, comic_id, names=None):
    """(this series' years, those of the other series in the catalogue called the same), both by issue as _years has
    them; None when no other is. Only the year tells their files apart."""
    names = _all_names(c) if names is None else names
    mine = names.get(comic_id)
    others = [cid for cid, n in names.items() if cid != comic_id and n & mine] if mine else []
    return (_years(c, [comic_id]), _years(c, others)) if others else None


def _shape(c, comic_id, names=None) -> dict:
    """names: _all_names(c), when many series are read in one go."""
    r = c.execute("select format, name, publisher, alt_names, language from series where comic_id = ?", (comic_id,)).fetchone()
    dates = [rd if _valid(rd) else idate for rd, idate in c.execute(
        "select release_date, issue_date from issues where comic_id = ? and annual = 0", (comic_id,))]
    fmt = r[0] if r else "issues"
    both = _rivals(c, comic_id, names) if fmt == "issues" else None  # books are told apart by more than the year
    return dict(({"rivals": both} if both else {}), format=fmt, count=len(dates), name=r[1] if r else None, aliases=json.loads(r[3]) if r else [],
                language=r[4] if r else None,
                volumes=fmt == "issues" and manga_publisher(r[2] if r else None) and by_volume(dates))


def _with_shape(i: dict, shape: dict) -> dict:
    """An issue dict with its series' format and count; a trade or one-shot is matched by the series' own name.
    An annual is always numbered like an issue."""
    annual = i.get("annual")
    i["format"] = "issues" if annual else shape["format"]
    i["count"] = shape["count"]
    if shape.get("language"):
        i["language"] = shape["language"]
    i["volumes"] = not annual and shape.get("volumes", False)
    if shape.get("aliases"):
        i["aliases"] = [n + " Annual" if annual else n for n in shape["aliases"]]
    if shape.get("rivals"):
        key = (bool(annual), matcher.normalise_issue(str(i["number"])))
        mine, theirs = (sorted(years.get(key, ())) for years in shape["rivals"])
        if mine and theirs:
            i["years"], i["rivals"] = mine, theirs
    if not annual and shape["format"] != "issues" and shape["name"]:
        i["series"] = shape["name"]
    return i


def _volume(c, comic_id):
    r = c.execute("select volume from series where comic_id = ?", (comic_id,)).fetchone()
    return r[0] if r else None


class CatalogueRefresh:
    """Keeps the catalogue current: every `cv_every` seconds, a ComicVine check of up to `batch` due series.
    tick() does one round; start() runs rounds on a thread."""

    def __init__(self, cat: Catalogue, cv, feed, cv_every: float = 600, batch: int = 20, clock=time.time,
                 today=lambda: datetime.date.today().isoformat(), roots=lambda: ()):
        self.cat, self.cv, self.feed = cat, cv, feed
        self.roots = roots  # library folders, for trades a Collect series adds
        self.cv_every, self.batch = cv_every, batch
        self.clock, self.today = clock, today
        self._last_cv = None
        self._cv = "ok"  # status() says "off" while there's no key
        self._cv_added = 0
        self._lock = threading.Lock()

    def tick(self):
        now = self.clock()
        if comicvine.ready(self.cv) and (self._last_cv is None or now - self._last_cv >= self.cv_every):
            self._last_cv = now
            self._cv_pass(now)
            self._trades_pass(now)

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
                              % (added, "" if added == 1 else "s", self.cat.series_label(cid)), event="new_issues")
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
        except CatalogueError as e:
            counts, due = {"series": None, "issues": None}, 0
            log.warning("Catalogue status unreadable: %s", e)
        return dict(series=counts["series"],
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
