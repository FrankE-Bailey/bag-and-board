"""The app's own database, data/app.db: opened in WAL mode with its schema brought up to date."""
import os
import sqlite3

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
]


class StoreError(Exception):
    pass


def open_db(path: str) -> sqlite3.Connection:
    """A connection to the app database at path, created and migrated as needed."""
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
        raise StoreError(str(e)) from e
