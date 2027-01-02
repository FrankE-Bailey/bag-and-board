"""The app's own database, data/app.db: opened in WAL mode with its schema brought up to date."""
import os
import sqlite3
import threading
import time

# MIGRATIONS[i] takes the schema from user_version i to i + 1. Append only; never edit a shipped one.
MIGRATIONS = [
    """
    create table series (
      comic_id text primary key, name text not null, year text, publisher text, location text,
      have integer, total integer, volume integer,
      cv_refreshed_at real, cv_error text);
    create table issues (
      issue_id text not null,
      comic_id text not null references series(comic_id) on delete cascade,
      series_name text, number text, int_number integer, status text, location text,
      issue_date text, release_date text, annual integer not null default 0, deleted integer not null default 0,
      cover_url text, source text not null,
      -- Mylar can hold one IssueID twice: an issue of a standalone annual series and an annual of its parent
      primary key (issue_id, comic_id, annual));
    create index issues_by_series on issues(comic_id, annual, int_number);
    create table meta (key text primary key, value text);
    """,
    # Mylar's own state for the series (Active, Paused, Loading): paused series aren't topped up from ComicVine
    """
    alter table series add column status text;
    """,
    # The library index: every comic file under the library roots, matched to its issue (or not, with why);
    # files matched by hand; and each issue's search outcomes, which make dead ends
    """
    create table files (
      key text primary key, path text not null, size integer, mtime integer, height integer,
      comic_id text, issue_id text, annual integer,
      how text, reason text, tags text, grp text, kind text, variant text, seen_at real);
    create index files_by_issue on files(comic_id, issue_id, annual);
    create table assignments (key text primary key, comic_id text not null, issue_id text not null,
                              annual integer not null);
    create table searches (comic_id text not null, issue_id text not null, annual integer not null,
                           searched_at real not null, found integer not null);
    create index searches_by_issue on searches(comic_id, issue_id, annual, searched_at);
    """,
    # A cover for each series (Mylar's ComicImageURL), for the library home
    """
    alter table series add column cover_url text;
    """,
    # Filing: series the app added itself ('app'; the Mylar sync never deletes those), and the undo journal of
    # every folder made, file moved and file sent to the Recycle Bin
    """
    alter table series add column source text;
    create table journal_batches (id text primary key, kind text not null, title text not null,
                                  at real not null, undone_at real);
    create table journal (id integer primary key, batch text not null references journal_batches(id),
                          op text not null, src text, dst text);
    create index journal_by_batch on journal(batch);
    """,
    # Editing: a series whose annuals aren't wanted (pause uses Mylar's own series status, 'Paused')
    """
    alter table series add column skip_annuals integer not null default 0;
    """,
    # Trades: a format per series (where it came from: mylar, cv or you), its trades setting and the last ComicVine
    # trades lookup; a one-book trade's volume number; the trades ComicVine has for a series, and the ones hidden
    """
    alter table series add column format text not null default 'issues';
    alter table series add column format_source text;
    alter table series add column trades text not null default 'show';
    alter table series add column trades_checked_at real;
    alter table issues add column trade_volume integer;
    create table series_trades (comic_id text not null, volume_id text not null, name text, start_year text,
                                issues integer, cover_url text, primary key (comic_id, volume_id));
    create table hidden_trades (comic_id text not null, volume_id text not null, primary key (comic_id, volume_id));
    """,
    # 8: the ComicVine description of a series' trades, so Collect adds only collected editions
    """
    alter table series_trades add column deck text;
    """,
    # 9: parity 1 - old ComicInfo.xml kept for undo out of the journal's own rows; ComicVine issue details; files
    # whose tags wait for ComicVine
    """
    create table journal_blobs (entry_id integer primary key, data blob not null);
    create table cv_issue_details (issue_id text primary key, json text not null, fetched_at real not null);
    create table tag_later (comic_id text not null, issue_id text not null, annual integer not null default 0,
      path text not null, at real not null, primary key (comic_id, issue_id, annual));
    """,
    # 10: nothing writes into comic files any more (an altered download is a repack on the DC++ hubs), so the old
    # ComicInfo.xml store and the tag-later list go; ComicVine's issue details stay, in cv_issue_details
    """
    drop table journal_blobs;
    drop table tag_later;
    """,
    # 11: ComicVine mining (Explore): who, what and which arc, kept in the app DB only; never written into files
    """
    alter table cv_issue_details add column fields_version integer not null default 1;
    create table cv_entity (kind text not null, entity_id text not null, name text, site_url text, image_url text,
      issue_count integer, date_last_updated text, fetched_at real, cv_error text, primary key (kind, entity_id));
    create index cv_entity_by_name on cv_entity(name collate nocase);
    create table cv_entity_issue (kind text not null, entity_id text not null, issue_id text not null,
      primary key (kind, entity_id, issue_id));
    create index cv_entity_issue_by_issue on cv_entity_issue(issue_id);
    create table cv_issue_credit (issue_id text not null, kind text not null, entity_id text not null,
      role text not null default '', primary key (issue_id, kind, entity_id, role));
    create index cv_issue_credit_by_entity on cv_issue_credit(kind, entity_id, role);
    create table cv_volume_credit (volume_id text not null, kind text not null, entity_id text not null, count integer,
      primary key (volume_id, kind, entity_id));
    create index cv_volume_credit_by_entity on cv_volume_credit(kind, entity_id);
    create table cv_volume_fetch (volume_id text primary key, fetched_at real, cv_error text);
    create table cv_issue_stub (issue_id text primary key, volume_id text, volume_name text, number text,
      int_number integer, cover_date text, name text, fetched_at real not null);
    create table cv_arc_issue (arc_id text not null, issue_id text not null, position integer,
      primary key (arc_id, issue_id));
    create table cv_first_appearance (kind text not null, entity_id text not null, issue_id text not null,
      source text not null, primary key (kind, entity_id));
    create index cv_first_appearance_by_issue on cv_first_appearance(issue_id);
    """,
    # 12: which characters, teams and arcs have been asked where they first appeared (the series tag bar)
    """
    create table cv_first_checked (kind text not null, entity_id text not null, checked_at real not null,
      primary key (kind, entity_id));
    """,
    # 13: volume credits were asked for under an issue's field names (person_credits...), which a volume doesn't
    # have, so every fetch came back empty: forget those fetches so the pass and the series button ask again
    """
    delete from cv_volume_fetch where cv_error is null
      and volume_id not in (select volume_id from cv_volume_credit);
    """,
    # 14: an upgrade replaced an issue's file but left its old recorded name: take the newest file's name.
    # The basename is what follows the last backslash: rtrim strips the name's characters back to that slash.
    """
    update issues set location = (
        select replace(f.path, rtrim(f.path, replace(f.path, '\\', '')), '') from files f
        where f.comic_id = issues.comic_id and f.issue_id = issues.issue_id and f.annual = issues.annual
          and f.variant is null
        order by f.mtime desc limit 1)
    where location is not null and location <> ''
      and exists (select 1 from files f where f.comic_id = issues.comic_id and f.issue_id = issues.issue_id
                  and f.annual = issues.annual and f.variant is null)
      and not exists (select 1 from files f where f.comic_id = issues.comic_id and f.issue_id = issues.issue_id
                      and f.annual = issues.annual and f.variant is null
                      and lower(replace(f.path, rtrim(f.path, replace(f.path, '\\', '')), '')) = lower(issues.location));
    """,
    # 15: releases — ComicVine's week lists (past weeks kept) and the volumes they name, with their publisher.
    """
    create table cv_week (week text primary key, json text not null, truncated integer not null,
                          fetched_at real not null);
    create table cv_volume_publisher (volume_id text primary key, publisher text not null, name text,
                                      start_year text, issues integer, deck text, cover_url text,
                                      fetched_at real not null);
    """,
    # 16: import — each unmatched folder's ComicVine guess (name, candidates, match preview, confidence), kept until
    # its files change.
    """
    create table import_guesses (key text primary key, folder text not null, fingerprint text not null,
                                 state text not null, json text, checked_at real not null, error text);
    """,
    # 17: reading lists — hand-made ordered lists of ComicVine issue ids, and kept story arcs (a list with an arc_id
    # whose issues are the arc's own, in ComicVine's order).
    """
    create table lists (list_id integer primary key, name text not null, arc_id text unique,
                        created_at real not null);
    create table list_items (list_id integer not null references lists (list_id) on delete cascade,
                             position integer not null, issue_id text not null, primary key (list_id, issue_id));
    """,
    # 18: reading — where each issue was left in the reader, and whether it has been read; each file's page count
    # (for the OPDS feed), kept while the file is unchanged.
    """
    create table reading (comic_id text not null, issue_id text not null, annual integer not null,
                          page integer not null, pages integer not null, finished integer not null,
                          updated real not null, primary key (comic_id, issue_id, annual));
    create table page_counts (key text primary key, size integer not null, mtime integer not null,
                              pages integer not null);
    """,
    # 19: bundles — a file that holds several issues (a release group's own collection): the range it was given,
    # and each issue it covers besides the one it's matched to.
    """
    create table bundle_specs (key text primary key, spec text not null);
    create table bundles (key text not null, comic_id text not null, issue_id text not null, annual integer not null,
                          primary key (key, comic_id, issue_id, annual));
    create index bundles_by_issue on bundles(comic_id, issue_id, annual);
    """,
    # 20: automatic search — each download it (or the RSS watch) queued, for the daily cap; releases that failed
    # through their own fault, never picked again for that issue; RSS items already looked at.
    """
    create table auto_downloads (at real not null, issue_id text not null, source text not null, how text not null);
    create index auto_downloads_at on auto_downloads(at);
    create table bad_releases (issue_id text not null, annual integer not null, name text not null,
                               source text not null, why text not null, at real not null);
    create index bad_releases_by_issue on bad_releases(issue_id, annual);
    create table rss_seen (guid text primary key, at real not null);
    """,
    # 21: a series' own ComicVine blurb and description, fetched with its volume credits, for the series page
    """
    create table cv_volume_about (volume_id text primary key, deck text, description text, fetched_at real not null);
    """,
    # 22: what is known about each drop-folder file that couldn't be filed, so it isn't tried again until something
    # changes. kind: unmatched, mismatch, duplicate, damaged or problem; basis: what the verdict rested on.
    """
    create table drop_files (key text primary key, path text not null, size integer not null, mtime integer not null,
                             kind text not null, reason text not null, comic_id text, issue_id text,
                             annual integer not null default 0, basis text not null default '', tried_at real not null);
    """,
    # 23: comics seen to on the Extra covers page: batch is the filing-history batch its covers were saved in (undone:
    # it is up for review again), null when there was nothing to save.
    """
    create table extra_covers (key text primary key, batch text, at real not null);
    """,
    # 24: franchises (Star Trek) and hero families (Batman), and which series are in each. source: starter (the
    # shipped list) or own. how: auto (the title rules), added or removed (by hand: these always win), and edit marks
    # which correction wrote it, for undo. comic_id has no foreign key: the hand rows of a removed series wait for it
    # to be added again.
    """
    create table franchises (id text primary key, name text not null, kind text not null, source text not null,
                             enabled integer not null default 1);
    create table franchise_series (franchise_id text not null references franchises(id) on delete cascade,
                                   comic_id text not null, how text not null, edit text,
                                   primary key (franchise_id, comic_id));
    create index franchise_series_by_series on franchise_series(comic_id);
    """,
    # 25: what is set by hand on a franchise itself, kept apart from the shipped list's columns: its name, switched on
    # (1) or off (0), and for an own one the title words (a JSON list) that bring series in. edits (JSON, column to
    # mark) says which edit set each, for undo.
    """
    alter table franchises add column given_name text;
    alter table franchises add column switched integer;
    alter table franchises add column words text not null default '[]';
    alter table franchises add column edits text not null default '{}';
    """,
    # 26: a reading list that follows a franchise: its issues are those of the franchise's series, by cover date. No
    # foreign key: a franchise can go and come back with a list update, and the list waits.
    """
    alter table lists add column franchise_id text;
    create unique index lists_by_franchise on lists(franchise_id);
    """,
    # 27: connecting covers put together by hand: pieces is a JSON list of {comic_id, issue_id, annual, label, col, row}.
    # A cover is known by its issue and label, not its path, so a renamed file is still its piece. The pictures the app
    # joins by itself aren't kept.
    """
    create table connecting_pictures (id integer primary key, pieces text not null, at real not null);
    """,
    # 28: the other names a series goes by, a JSON list: each is searched, and a file named by any of them matches
    """
    alter table series add column alt_names text not null default '[]';
    """,
    # 29: possible bundles - the range each file's name and page names suggest ('' for none), and "it isn't one"
    """
    create table bundle_guesses (key text primary key, size integer not null, mtime integer not null, spec text not null,
                                 dismissed integer not null default 0);
    """,
    # 30: when automatic search last looked for a digital copy of an issue had as a scan
    """
    create table upgrade_searches (issue_id text not null, annual integer not null, at real not null,
                                   primary key (issue_id, annual));
    """,
    # 31: what the Grand Comics Database calls each issue's variant covers, read from a person's copy of it (gcd.py).
    # gcd_series says which of its series is ours (null: none found) and which copy it was looked for in
    """
    create table gcd_series (comic_id text primary key, gcd_id integer, dump text not null, at real not null);
    create table gcd_covers (id integer not null, comic_id text not null, number text not null, name text not null,
                             primary key (comic_id, id));
    create index gcd_covers_issue on gcd_covers (comic_id, number);
    """,
    # 32: how many pages of each comic are named as another cover ("cover-b"), for the Extra covers page
    """
    create table cover_guesses (key text primary key, size integer not null, mtime integer not null, covers integer not null);
    """,
    # 33: the library check: what's wrong with each file (null: it's whole), as it was at that size and date. left_alone:
    # a person said to leave it as it is
    """
    create table file_checks (key text primary key, size integer not null, mtime integer not null, wrong text, at real not null,
                              left_alone integer not null default 0);
    """,
    # 34: a week's releases as TalkHard lists them (talkhard.py), beside ComicVine's in cv_week
    """
    create table early_week (week text primary key, json text not null, fetched_at real not null);
    """,
    # 35: the variant covers Metron has pictures of (metron.py): json is [{name, image}], empty when it has none
    """
    create table metron_covers (issue_id text primary key, comic_id text not null, json text not null, at real not null);
    """,
    # 36: covers of a week's comics from before ComicVine lists them (earlycovers.py), as each source last had them
    """
    create table early_covers (source text not null, week text not null, json text not null, fetched_at real not null,
                               primary key (source, week));
    """,
    # 37: comics called cut short are tested again: some had only the repair data after their pages clipped (damage.py)
    """
    delete from file_checks where wrong like 'it''s cut short:%';
    """,
    # 38: the log of automatic downloads (autolog.py): the run each belongs to (when it started; null for the RSS watch
    # and older ones), and its series and issue as they were, so a series removed since keeps its name there
    """
    alter table auto_downloads add column session real;
    alter table auto_downloads add column comic_id text;
    alter table auto_downloads add column series text;
    alter table auto_downloads add column year text;
    alter table auto_downloads add column number text;
    alter table auto_downloads add column annual integer not null default 0;
    update auto_downloads set
      comic_id = (select i.comic_id from issues i where i.issue_id = auto_downloads.issue_id order by i.annual, i.rowid limit 1),
      number = (select i.number from issues i where i.issue_id = auto_downloads.issue_id order by i.annual, i.rowid limit 1),
      annual = coalesce((select i.annual from issues i where i.issue_id = auto_downloads.issue_id order by i.annual, i.rowid limit 1), 0);
    update auto_downloads set series = (select name from series s where s.comic_id = auto_downloads.comic_id),
      year = (select year from series s where s.comic_id = auto_downloads.comic_id);
    """,
    # 39: the issues shown with the first page of their own comic instead of ComicVine's picture
    """
    create table own_covers (comic_id text not null references series(comic_id) on delete cascade, issue_id text not null,
                             annual integer not null default 0, primary key (comic_id, issue_id, annual));
    """,
    # 40: devices that have logged in and reader apps' passwords, by fingerprint only (access.py). ends: when a device's
    # key ends whatever happens, for one not kept logged in
    """
    create table access_keys (id integer primary key autoincrement, kind text not null, hash text not null unique, name text not null,
                              created real not null, used real not null, ends real);
    """,
    # 41: reads — every time an issue was read, a row each (reads.py). It starts with what `reading` still knows: the last
    # time each issue was read (one page long: marked by hand), and what is part-way.
    """
    create table reads (id integer primary key autoincrement, comic_id text not null, issue_id text not null, annual integer not null,
                        started real, finished real, pages integer, by text not null, series text, number text);
    create index reads_by_issue on reads(comic_id, issue_id, annual);
    create index reads_by_date on reads(finished);
    insert into reads (comic_id, issue_id, annual, started, finished, pages, by, series, number)
      select r.comic_id, r.issue_id, r.annual, case when r.finished then null else r.updated end, case when r.finished then r.updated end,
             case when r.pages > 1 then r.pages end, case when r.finished and r.pages <= 1 then 'hand' else 'reader' end,
             (select name from series s where s.comic_id = r.comic_id),
             (select number from issues i where i.comic_id = r.comic_id and i.issue_id = r.issue_id and i.annual = r.annual)
      from reading r order by r.updated;
    """,
    # 42: gcd_inside — which books hold a whole issue, from the person's copy of the Grand Comics Database (collected.py);
    # gcd_books: those books; gcd_inside_done: what each series was last read from.
    """
    create table gcd_books (id integer primary key, series_id integer not null, name text, number text, title text, pages integer,
                            year integer, key text not null);
    create index gcd_books_by_series on gcd_books(series_id);
    create index gcd_books_by_key on gcd_books(key);
    create table gcd_inside (comic_id text not null, issue_id text not null, book integer not null, primary key (comic_id, issue_id, book)) without rowid;
    create index gcd_inside_by_book on gcd_inside(book);
    create table gcd_inside_done (comic_id text primary key, mark text not null);
    """,
    # 43: pile — what the person put on the Read next pile; not_now: series kept out of Continue reading until they're
    # opened again (pile.py).
    """
    create table pile (comic_id text not null, issue_id text not null, annual integer not null, place real not null, at real not null,
                       primary key (comic_id, issue_id, annual));
    create table not_now (comic_id text primary key, at real not null);
    """,
    # 44: swaps — replacements that are being fetched (swap_get.py): the series, the Grand Comics Database's number for the
    # book, and for a trade that was picked, which issue here it is
    """
    create table swaps (comic_id text not null, book integer not null, got_comic text, got_issue text, at real not null,
                        primary key (comic_id, book));
    """,
    # 45: reading orders brought in (orders.py): where a list is from (json), and what each issue is on it: its role (core,
    # tie-in, prologue, epilogue) and what the list says about it (json), for one that isn't in the catalogue. An issue
    # the list gives no ComicVine number for has an id starting with x until it's found here
    """
    alter table lists add column source text;
    alter table list_items add column role text;
    alter table list_items add column known text;
    """,
    # 46: gcd_keys — who first appears in which issue, by the person's copy of the Grand Comics Database (keys.py): the name,
    # what the note says beyond that, and how many stories they are in; gcd_keys_done: which series were read, and from what
    """
    create table gcd_keys (comic_id text not null, issue_id text not null, who text not null, said text not null, stories integer not null);
    create index gcd_keys_by_series on gcd_keys(comic_id);
    create table gcd_keys_done (comic_id text primary key, mark text not null);
    """,
    # 47: mine — the person's own stars, tags and note on an issue, or on a series (issue_id ''); mine_tags has each tag on a
    # row of its own. lists.smart: a smart list's rules (smart.py, json)
    """
    create table mine (comic_id text not null, issue_id text not null, annual integer not null, stars integer, tags text not null,
                       note text not null, at real not null, primary key (comic_id, issue_id, annual));
    create table mine_tags (comic_id text not null, issue_id text not null, annual integer not null, tag text not null,
                            primary key (comic_id, issue_id, annual, tag));
    create index mine_tags_by_tag on mine_tags(tag);
    alter table lists add column smart text;
    """,
    # 48: metron_covers.facts: the issue's price, order cutoff and reprints from the same answer (json); null: from before this
    "alter table metron_covers add column facts text;",
    # 49: series.language: the one its releases must be in, by its name in languages.py; null: whichever Settings says
    "alter table series add column language text;",
    # 50: added — when each issue's first file came in. Kept by issue, so a pass, a rename or an upgrade leaves it alone; what
    # was here before this gets its date at the next pass (LibraryIndex._first_dates)
    """
    create table added (comic_id text not null, issue_id text not null, annual integer not null, at real not null,
                        primary key (comic_id, issue_id, annual)) without rowid;
    """,
]


class StoreError(Exception):
    pass


def open_db(path: str) -> sqlite3.Connection:
    """A connection to the app database at path, created and migrated as needed."""
    c = None
    try:
        folder = os.path.dirname(os.path.abspath(path))
        os.makedirs(folder, exist_ok=True)
        c = sqlite3.connect(path, timeout=30, check_same_thread=False)
        c.execute("pragma journal_mode=wal")
        c.execute("pragma busy_timeout=30000")
        c.execute("pragma synchronous=normal")  # safe with WAL; a power cut can only lose the last commits
        c.execute("pragma foreign_keys=on")
        version = c.execute("pragma user_version").fetchone()[0]
        for i in range(version, len(MIGRATIONS)):
            c.executescript("begin;" + MIGRATIONS[i] + "pragma user_version = %d; commit;" % (i + 1))
        return c
    except (sqlite3.Error, OSError) as e:
        if c is not None:
            c.close()  # Windows keeps an open file from being replaced by a good one
        raise StoreError(str(e)) from e


# ---------- remembered answers ----------
# Counting a whole library takes seconds, and nothing changes between most requests. While a database is watched, an
# answer worked out from it is kept until something is written to it. Unwatched (as in the tests), it's always worked
# out again.

KEPT = 64  # answers kept for one database


class _Watch:
    def __init__(self, path):
        self.lock = threading.Lock()
        self.conn = open_db(path)  # only ever asked whether another connection has written
        self.answers = {}          # key -> (the database's version before it was worked out, when, the answer)
        self.working = {}          # key -> held by whoever is working its answer out

    def version(self):
        return self.conn.execute("pragma data_version").fetchone()[0]


_watches = {}


def _name(path):
    return os.path.normcase(os.path.abspath(path))


def watch(path: str) -> None:
    """Remember answers about this database from now on. One connection stays open for it."""
    if _name(path) not in _watches:
        _watches[_name(path)] = _Watch(path)


def unwatch(path: str) -> None:
    w = _watches.pop(_name(path), None)
    if w is not None:
        with w.lock:
            w.conn.close()


def version(path: str):
    """A number that moves with every change to a watched database; None when it isn't watched."""
    w = _watches.get(_name(path))
    if w is None:
        return None
    with w.lock:
        return w.version()


def remembered(path: str, key, work, lasts: float = None, clock=time.monotonic):
    """work()'s answer, kept until the database changes, or for `lasts` seconds when it also depends on the time. key
    says everything else it depends on. The answer is shared: whoever changes it must copy it first."""
    w = _watches.get(_name(path)) if _watches and path else None
    if w is None:
        return work()

    def kept():
        now = w.version()
        got = w.answers.get(key)
        return now, got if got and got[0] == now and (lasts is None or clock() - got[1] < lasts) else None
    try:
        with w.lock:
            got = kept()[1]
            turn = w.working.setdefault(key, threading.Lock())
        if got:
            return got[2]
        with turn:  # many asking at once: one works it out, the rest wait for it
            with w.lock:
                now, got = kept()
            if got:
                return got[2]
            at = clock()
            out = work()
            with w.lock:
                w.answers[key] = (now, at, out)  # now is from before: a write meanwhile makes this one stale
                at_most = list(w.answers)[:-KEPT]
                for k in [k for k, a in w.answers.items() if a[0] != now or k in at_most]:  # the stale ones go, as does the oldest
                    del w.answers[k]
                    w.working.pop(k, None)
            return out
    except sqlite3.ProgrammingError:  # unwatched a moment ago
        return work()
