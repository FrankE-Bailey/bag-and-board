# Phase 1: Database and Catalogue Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The app gets its own catalogue in `data/app.db`, filled from `mylar.db` and topped up from ComicVine, and every page and background job reads from it instead of from `mylar.db`.

**Architecture:**
- `store.py` opens `data/app.db` (WAL mode) and applies numbered schema migrations.
- `catalogue.py` holds the series and issue tables:
  - `Catalogue.sync_from_mylar` copies Mylar's comics, issues and annuals in.
  - Query methods return exactly what the `mylar_db` functions return today, so callers change only where they read from.
- `comicvine.py` is a small, rate-aware ComicVine client.
- `CatalogueRefresh` (in `catalogue.py`) is a background thread. It re-syncs from Mylar every 2 minutes and asks ComicVine for new issues of due series.
- While side by side, Mylar's rows win. ComicVine only adds issues Mylar doesn't know yet, and only sets cover URLs.

**Tech Stack:** Python 3.10 (`D:\Programs\Python310\python.exe`), standard library only (`sqlite3` 3.39, `urllib`, `threading`, `unittest`).

**Spec:** `docs/specs/2026-12-22-standalone-app-design.md` (section 1, build order phase 1).

## Global Constraints

- Standard library only. Run tests with `D:\Programs\Python310\python.exe -m unittest discover -s tests` from the project folder.
- Keep each file's line endings:
  - **CRLF:** `downloads.py`, `mylar_db.py`, `tests/fakes.py`, `tests/test_downloads.py`, `tests/test_mylar_db.py`.
  - **LF:** `server.py`, `config.py`, `static/index.html`, `tests/test_server.py`, and all new files.
  - Edit CRLF files by reading bytes, converting to LF, changing, then writing CRLF back. Never `sed -i` them.
- `mylar.db` stays read-only: `file:…?mode=ro`, `timeout=30`. Nothing in this phase writes to it.
- The ComicVine key never appears in logs, activity lines, exceptions or API responses.
- ComicVine requests stay ≤ 180 per rolling hour and ≥ 1.1 s apart, and send `User-Agent: mylar-airdcpp/1.0`.
- The page keeps working at every step. `mylar_db.py` stays: the sync reads it, and `DownloadManager` still uses `mylar_db.issue_status` to see whether Mylar filed a download (Mylar files in switchover position 1).
- Mylar's rows win. A sync overwrites every Mylar-sourced field. ComicVine never changes a Mylar row's status, number, dates or location.

## Rulings made while planning

- **Covers:** cover *URLs* are stored now. Downloading cover images moves to phase 3 (the gallery), where they're first shown. If this is wrong, phase 3 adds a download step, which is no rework.
- **`issue_status` stays on `mylar_db`:** it asks "has Mylar filed this yet?", which only Mylar can answer while Mylar files. It goes away with switchover position 3. If this is wrong, the filing check would read a status up to 2 minutes stale.
- **Series removed from Mylar** are removed from the catalogue with all their issues, including ComicVine-added ones. While side by side, Mylar's series list is the master; the Add series page (phase 3) changes that.
- **Ongoing or ended:** a series is *ongoing* if its latest issue date is within 365 days of today. ComicVine has no reliable "ended" flag. Ongoing series refresh weekly, others every 90 days.

## Review Focus

1. **Mylar's DB is locked or unreadable during a sync.** Expected: the sync fails cleanly, the previous catalogue stays intact and readable, and `status()` and `/api/health` report the error. Tested in Task 2 (`test_failed_sync_keeps_old_catalogue`).
2. **Odd ComicVine issue numbers** (`"1/2"`, `"AU"`, `"-1"`, `"0"`, `None`). Expected: no crash, and they sort after numeric issues. Tested in Task 3 (`test_int_number_odd_values`) and Task 4.
3. **A page read during a sync.** Expected: no "database is locked"; the reader sees the old or the new data, never half. Tested in Task 2 (`test_read_during_sync`).
4. **The ComicVine key leaking** through an HTTP error message or URL. Expected: it's redacted everywhere. Tested in Task 3 (`test_errors_never_contain_key`).
5. **ComicVine adds an issue that Mylar adds later** under the same IssueID. Expected: one row, which becomes Mylar's with Mylar's status. Tested in Task 4 (`test_mylar_takes_over_cv_issue`).

---

### Task 1: The app database

**Files:**
- Create: `store.py`
- Test: `tests/test_store.py`

**Interfaces:**
- Produces:
  - `store.open_db(path: str) -> sqlite3.Connection`: creates the parent folder, sets `journal_mode=WAL`, `busy_timeout=30000` and `foreign_keys=ON`, and applies pending migrations.
  - `store.MIGRATIONS: list[str]`: SQL scripts, where index `i` brings `user_version` from `i` to `i+1`.
  - `store.StoreError(Exception)`.

**Schema v1:**
```sql
create table series (
  comic_id text primary key, name text not null, year text, publisher text, location text,
  have integer, total integer, volume integer,          -- volume: 1, 2, 3... or null (unknown)
  cv_refreshed_at real, cv_error text);
create table issues (
  issue_id text primary key, comic_id text not null references series(comic_id) on delete cascade,
  series_name text, number text, int_number integer, status text, location text,
  issue_date text, release_date text, annual integer not null default 0, deleted integer not null default 0,
  cover_url text, source text not null);                -- source: 'mylar' or 'comicvine'
create index issues_by_series on issues(comic_id, annual, int_number);
create table meta (key text primary key, value text);
```

- [ ] **Step 1: Write the failing tests**

```python
class TestStore(unittest.TestCase):
    def test_creates_schema_and_folder(self):
        p = os.path.join(self.tmp.name, "sub", "app.db")
        c = store.open_db(p)
        self.assertEqual(c.execute("pragma user_version").fetchone()[0], len(store.MIGRATIONS))
        self.assertEqual(c.execute("pragma journal_mode").fetchone()[0], "wal")
        names = {r[0] for r in c.execute("select name from sqlite_master where type='table'")}
        self.assertTrue({"series", "issues", "meta"} <= names)

    def test_reopen_is_idempotent(self):
        p = os.path.join(self.tmp.name, "app.db")
        store.open_db(p).close()
        c = store.open_db(p)
        self.assertEqual(c.execute("pragma user_version").fetchone()[0], len(store.MIGRATIONS))

    def test_deleting_series_deletes_its_issues(self):
        c = store.open_db(os.path.join(self.tmp.name, "app.db"))
        c.execute("insert into series (comic_id, name) values ('A', 'Series A')")
        c.execute("insert into issues (issue_id, comic_id, source) values ('a1', 'A', 'mylar')")
        c.execute("delete from series where comic_id = 'A'")
        self.assertEqual(c.execute("select count(*) from issues").fetchone()[0], 0)
```

- [ ] **Step 2: Run them and see them fail**

Run: `D:\Programs\Python310\python.exe -m unittest tests.test_store -v`
Expected: `ModuleNotFoundError: No module named 'store'`

- [ ] **Step 3: Implement `store.py`**

Each migration runs inside `executescript` followed by `pragma user_version = N`. `sqlite3.Error` while opening becomes `StoreError`.

- [ ] **Step 4: Run them and see them pass**

Run: `D:\Programs\Python310\python.exe -m unittest tests.test_store -v`
Expected: 3 tests OK

- [ ] **Step 5: Commit**

```bash
git add store.py tests/test_store.py
git commit -m "feat: app database with schema migrations"
```

---

### Task 2: Catalogue synced from Mylar

**Files:**
- Create: `catalogue.py`
- Test: `tests/test_catalogue.py`

**Interfaces:**
- Consumes:
  - `store.open_db`
  - `mylar_db._connect`, `mylar_db._volume`, `mylar_db.EXCLUDED`, `mylar_db._effective_date`, used as they are
  - `tests.fakes.make_fixture_db`
- Produces:
  - `catalogue.CatalogueError(Exception)`
  - `class Catalogue`:
    - `Catalogue(path: str)`
    - `.sync_from_mylar(mylar_path: str) -> dict`: returns `{"series": n, "issues": n}`
    - `.list_series(mode, annuals_on, today) -> list[dict]`
    - `.missing_issues(comic_id, mode, annuals_on, today) -> list[dict]`
    - `.downloaded_issues(comic_id, annuals_on) -> list[dict]`
    - `.comics_info() -> dict`
    - `.series_volume(comic_id)`
    - `.comic_for_issue(issue_id)`
    - `.comic_location(comic_id)`
    - `.synced_at() -> float | None`

  Each query method returns **exactly** what the `mylar_db` function of the same name returns for the same data: the same keys, value types and order.

**The sync:**
- It's one transaction on one connection.
- **Series:** upsert every Mylar comic, with `volume` from `mylar_db._volume`.
- **Issues and annuals:** upsert every row with `source='mylar'`.
  - Annuals get `annual=1`, `deleted` from Mylar's `Deleted` column (0 if the column is missing), and `series_name` worked out the way `mylar_db._rows` does it.
  - The upsert sets every Mylar field but leaves `cover_url` alone.
- **Removals:**
  - delete series no longer in Mylar (their issues go with them)
  - delete `source='mylar'` issues no longer in Mylar
- **Last:** set `meta.mylar_synced_at = time.time()`.
- Any `sqlite3.Error` or `mylar_db.MylarDbError` rolls back and becomes `CatalogueError`.

**Queries** follow the rules in `mylar_db._rows`, `_missing` and `downloaded_issues`, applied to the new columns:
- Candidates: `(location is null or location = '' or status = 'Wanted') and status not in EXCLUDED`.
- Annuals only when `annuals_on`, and never when `deleted`.
- Issues come first, then annuals, each in `int_number` order.

- [ ] **Step 1: Write the failing tests**

```python
TODAY = "2026-11-30"

class TestCatalogueParity(unittest.TestCase):
    """Same fixture, same answers: the catalogue is a drop-in for mylar_db."""
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.mylar = os.path.join(self.tmp.name, "mylar.db")
        make_fixture_db(self.mylar)
        self.cat = catalogue.Catalogue(os.path.join(self.tmp.name, "app.db"))
        self.assertEqual(self.cat.sync_from_mylar(self.mylar), {"series": 2, "issues": 10})

    def test_list_series(self):
        for mode in ("wanted", "all"):
            for ann in (True, False):
                self.assertEqual(self.cat.list_series(mode, ann, TODAY), mylar_db.list_series(self.mylar, mode, ann, TODAY))

    def test_missing_issues(self):
        for mode in ("wanted", "all"):
            for ann in (True, False):
                self.assertEqual(self.cat.missing_issues("A", mode, ann, TODAY),
                                 mylar_db.missing_issues(self.mylar, "A", mode, ann, TODAY))

    def test_downloaded_issues(self):
        for cid in (None, "A", "B"):
            for ann in (True, False):
                self.assertEqual(self.cat.downloaded_issues(cid, ann), mylar_db.downloaded_issues(self.mylar, cid, ann))

    def test_lookups(self):
        self.assertEqual(self.cat.comics_info(), mylar_db.comics_info(self.mylar))
        for cid in ("A", "B", "nope"):
            self.assertEqual(self.cat.series_volume(cid), mylar_db.series_volume(self.mylar, cid))
            self.assertEqual(self.cat.comic_location(cid), mylar_db.comic_location(self.mylar, cid))
        for iid in ("a1", "aa1", "nope"):
            self.assertEqual(self.cat.comic_for_issue(iid), mylar_db.comic_for_issue(self.mylar, iid))


class TestCatalogueResync(unittest.TestCase):
    # setUp as above
    def test_resync_follows_mylar(self):
        c = sqlite3.connect(self.mylar)
        c.execute("update issues set Status='Downloaded', Location='Series A 002.cbz' where IssueID='a2'")
        c.execute("delete from issues where IssueID='a3'")
        c.execute("delete from comics where ComicID='B'")
        c.commit(); c.close()
        self.cat.sync_from_mylar(self.mylar)
        self.assertEqual(self.cat.list_series("all", True, TODAY), mylar_db.list_series(self.mylar, "all", True, TODAY))
        self.assertIsNone(self.cat.comic_for_issue("a3"))
        self.assertIsNone(self.cat.comic_for_issue("b1"))

    def test_resync_keeps_cover_urls(self):
        conn = store.open_db(self.cat.path)
        conn.execute("update issues set cover_url='https://cv/x.jpg' where issue_id='a1'"); conn.commit()
        self.cat.sync_from_mylar(self.mylar)
        self.assertEqual(conn.execute("select cover_url from issues where issue_id='a1'").fetchone()[0], "https://cv/x.jpg")

    def test_failed_sync_keeps_old_catalogue(self):
        before = self.cat.list_series("all", True, TODAY)
        with self.assertRaises(catalogue.CatalogueError):
            self.cat.sync_from_mylar(os.path.join(self.tmp.name, "missing.db"))
        self.assertEqual(self.cat.list_series("all", True, TODAY), before)

    def test_read_during_sync(self):
        # a reader on another thread while a sync runs sees whole data and no "database is locked"
        errors, stop = [], threading.Event()
        def read():
            while not stop.is_set():
                try:
                    n = len(self.cat.missing_issues("A", "all", True, TODAY))
                    if n != 4: errors.append(n)
                except Exception as e:
                    errors.append(e)
        t = threading.Thread(target=read); t.start()
        for _ in range(20):
            self.cat.sync_from_mylar(self.mylar)
        stop.set(); t.join()
        self.assertEqual(errors, [])

    def test_synced_at(self):
        self.assertIsNotNone(self.cat.synced_at())
```

- [ ] **Step 2: Run them and see them fail**

Run: `D:\Programs\Python310\python.exe -m unittest tests.test_catalogue -v`
Expected: `ModuleNotFoundError: No module named 'catalogue'`

- [ ] **Step 3: Implement `catalogue.py`**

Use `Catalogue.path`, and open a connection per call with `store.open_db`. WAL gives readers a consistent snapshot while the single sync transaction writes.

- [ ] **Step 4: Run them and see them pass, then run the full suite**

Run: `D:\Programs\Python310\python.exe -m unittest tests.test_catalogue -v`, then the full suite.
Expected: all OK

- [ ] **Step 5: Commit**

```bash
git add catalogue.py tests/test_catalogue.py
git commit -m "feat: catalogue synced from Mylar, a drop-in for mylar_db reads"
```

---

### Task 3: ComicVine client

**Files:**
- Create: `comicvine.py`
- Test: `tests/test_comicvine.py`

**Interfaces:**
- Produces:
  - `comicvine.ComicVineError(Exception)`
  - `comicvine.ComicVineBusy(ComicVineError)`: the hourly budget is used up
  - `comicvine.int_number(number) -> int`
  - `class ComicVine`:
    - `ComicVine(api_key, fetch=None, clock=time.monotonic, sleep=time.sleep, per_hour=180, gap=1.1)`
    - `.volume_issues(volume_id: str) -> list[dict]`
  - `fetch(url: str) -> dict` does the HTTP GET and JSON decode. The default uses `urllib` with `User-Agent: mylar-airdcpp/1.0` and a 30 s timeout.
  - Each issue dict is `{issue_id: str, number: str|None, cover_date: str|None, store_date: str|None, cover_url: str|None, name: str|None}`. `cover_url` is `image.original_url`, or `None`.

**The request:**
`https://comicvine.gamespot.com/api/issues/?api_key=K&format=json&filter=volume:<id>&field_list=id,issue_number,cover_date,store_date,image,name&sort=id:asc&limit=100&offset=N`
It's repeated with a growing `offset` until `offset >= number_of_total_results`.

**Rules:**
- A response with `status_code != 1` raises `ComicVineError(error text)`.
- Before each request, wait so requests are ≥ `gap` apart. If `per_hour` requests have already happened in the last 3600 s, raise `ComicVineBusy` without waiting.
- Any other exception from `fetch` (`OSError`, `ValueError`, `urllib` errors) is re-raised as `ComicVineError`.
- Every exception message is passed through `_redact`, which replaces the key with `***`.
- `int_number`:
  - A string matching `^-?\d+(\.\d+)?` (leading part) gives `round(float(match) * 1000)`.
  - `"1/2"` gives 500. Check this before the leading-number rule, which would otherwise read it as 1.
  - Anything else, including `None`, gives `10**9`.

- [ ] **Step 1: Write the failing tests**

```python
def page(results, total, offset=0):
    return {"status_code": 1, "error": "OK", "number_of_total_results": total, "offset": offset, "results": results}

def cv_issue(i, num, date="2020-01-01", img=True):
    return {"id": i, "issue_number": num, "cover_date": date, "store_date": None, "name": None,
            "image": {"original_url": "https://cv/%d.jpg" % i} if img else None}

class TestComicVine(unittest.TestCase):
    def make(self, pages, **kw):
        self.urls, self.now, self.slept = [], 0.0, []
        it = iter(pages)
        def fetch(url):
            self.urls.append(url); return next(it)
        def sleep(s):
            self.slept.append(s); self.now += s
        return comicvine.ComicVine("KEY123", fetch=fetch, clock=lambda: self.now, sleep=sleep, **kw)

    def test_pages_through_results(self):
        cv = self.make([page([cv_issue(1, "1"), cv_issue(2, "2")], 3), page([cv_issue(3, "3", img=False)], 3, 2)])
        got = cv.volume_issues("796")
        self.assertEqual([g["issue_id"] for g in got], ["1", "2", "3"])
        self.assertEqual(got[0], {"issue_id": "1", "number": "1", "cover_date": "2020-01-01", "store_date": None,
                                  "cover_url": "https://cv/1.jpg", "name": None})
        self.assertIsNone(got[2]["cover_url"])
        self.assertIn("filter=volume:796", self.urls[0])
        self.assertIn("offset=2", self.urls[1])

    def test_requests_are_spaced(self):
        cv = self.make([page([cv_issue(1, "1")], 2), page([cv_issue(2, "2")], 2, 1)])
        cv.volume_issues("796")
        self.assertAlmostEqual(sum(self.slept), 1.1)

    def test_hourly_budget(self):
        cv = self.make([page([], 0)] * 3, per_hour=2, gap=0)
        cv.volume_issues("1"); cv.volume_issues("2")
        with self.assertRaises(comicvine.ComicVineBusy):
            cv.volume_issues("3")
        self.now += 3601
        cv.volume_issues("3")

    def test_api_error(self):
        cv = self.make([{"status_code": 100, "error": "Invalid API Key"}])
        with self.assertRaisesRegex(comicvine.ComicVineError, "Invalid API Key"):
            cv.volume_issues("796")

    def test_errors_never_contain_key(self):
        def fetch(url):
            raise OSError("HTTP 500 for %s" % url)
        cv = comicvine.ComicVine("KEY123", fetch=fetch, sleep=lambda s: None)
        with self.assertRaises(comicvine.ComicVineError) as e:
            cv.volume_issues("796")
        self.assertNotIn("KEY123", str(e.exception))

    def test_int_number_odd_values(self):
        self.assertEqual([comicvine.int_number(x) for x in ("1", "12.5", "-1", "0", "1/2", "AU", None, "5AU")],
                         [1000, 12500, -1000, 0, 500, 10**9, 10**9, 5000])
```

- [ ] **Step 2: Run them and see them fail**

Run: `D:\Programs\Python310\python.exe -m unittest tests.test_comicvine -v`
Expected: `ModuleNotFoundError: No module named 'comicvine'`

- [ ] **Step 3: Implement `comicvine.py`**

- [ ] **Step 4: Run them and see them pass**

Expected: 6 tests OK

- [ ] **Step 5: Commit**

```bash
git add comicvine.py tests/test_comicvine.py
git commit -m "feat: rate-aware ComicVine client for a volume's issues"
```

---

### Task 4: ComicVine top-up and the refresh thread

**Files:**
- Modify: `catalogue.py`
- Test: `tests/test_catalogue.py`

**Interfaces:**
- Consumes: `comicvine.ComicVine.volume_issues`, `ComicVineError`, `ComicVineBusy`, `int_number`
- Produces:
  - `Catalogue.due_for_refresh(now: float, today: str, limit: int) -> list[str]`: comic_ids that have never been refreshed come first, then the oldest refreshed, with ties broken by comic_id. A series is due when it's ongoing and its last refresh was ≥ 7 days ago, or it's not ongoing and its last refresh was ≥ 90 days ago.
    - *Ongoing* means one of its issues has an effective date (release date, else issue date) within 365 days before or after `today`.
  - `Catalogue.add_cv_issues(comic_id, issues: list[dict], now: float) -> int`: returns how many new issues were added.
    - An issue_id that isn't known yet is inserted with `source='comicvine'`, `status='Wanted'`, `annual=0`, `issue_date=cover_date`, `release_date=store_date`, `int_number=int_number(number)` and `series_name` = the series name.
    - For known issue_ids, only `cover_url` is set, and only when it's empty.
    - Sets `cv_refreshed_at=now` and `cv_error=null`.
  - `Catalogue.cv_failed(comic_id, now, message)`: sets `cv_refreshed_at=now` and `cv_error=message`.
  - `class CatalogueRefresh`:
    - `CatalogueRefresh(cat, mylar_path, cv: ComicVine|None, feed, sync_every=120, cv_every=600, batch=20, clock=time.time, today=lambda: date.today().isoformat())`
    - `.tick()`: runs one sync and, when due, one ComicVine pass. Tests call it directly.
    - `.start()`: a daemon thread that loops `tick()` with a 5 s sleep.
    - `.status() -> dict`: `{"synced_at", "sync_error", "series", "issues", "cv": "off"|"ok"|"busy"|<error>, "cv_due", "cv_added"}`

**`tick()`:**
- A sync failure stores `sync_error` (the message) and posts one activity line; the next success clears it.
- On the ComicVine pass, for each due id:
  - `volume_issues` → `add_cv_issues`
  - `ComicVineBusy` sets `cv="busy"` and ends the pass.
  - Another `ComicVineError` → `cv_failed`.
- When a series gains issues, post an activity line: `ComicVine: 2 new issues for Batman (1940)`, or
  `1 new issue` for one.
- `mylar_path` is a public attribute, so it can be changed after construction.

- [ ] **Step 1: Write the failing tests**

```python
class FakeCV:
    def __init__(self, by_volume=None, fail=None):
        self.by_volume, self.fail, self.calls = by_volume or {}, fail or {}, []
    def volume_issues(self, vid):
        self.calls.append(vid)
        if vid in self.fail: raise self.fail[vid]
        return self.by_volume.get(vid, [])

def cvi(iid, num, date="2020-03-01"):
    return {"issue_id": iid, "number": num, "cover_date": date, "store_date": None,
            "cover_url": "https://cv/%s.jpg" % iid, "name": None}

class TestComicVineTopUp(unittest.TestCase):
    # setUp: fixture mylar db, synced catalogue (as TestCatalogueParity)
    def test_adds_new_issues_as_wanted(self):
        n = self.cat.add_cv_issues("A", [cvi("a1", "1"), cvi("a7", "7")], now=100.0)
        self.assertEqual(n, 1)
        wanted = self.cat.missing_issues("A", "wanted", True, TODAY)
        self.assertIn(("a7", "7", 2020), [(i["issue_id"], i["number"], i["year"]) for i in wanted])
        self.assertEqual([i["number"] for i in self.cat.missing_issues("A", "all", False, TODAY)], ["2", "3", "6", "7"])

    def test_cv_never_changes_mylar_rows(self):
        before = self.cat.missing_issues("A", "all", True, TODAY)
        self.cat.add_cv_issues("A", [cvi("a2", "99", "1999-01-01")], now=1.0)
        self.assertEqual(self.cat.missing_issues("A", "all", True, TODAY), before)

    def test_mylar_takes_over_cv_issue(self):
        self.cat.add_cv_issues("A", [cvi("a7", "7")], now=1.0)
        c = sqlite3.connect(self.mylar)
        c.execute("insert into issues values ('a7','A','Series A','7',7000,'Skipped',null,'2020-03-01','')")
        c.commit(); c.close()
        self.cat.sync_from_mylar(self.mylar)
        self.assertEqual(self.cat.missing_issues("A", "all", True, TODAY),
                         mylar_db.missing_issues(self.mylar, "A", "all", True, TODAY))

    def test_resync_keeps_cv_issues(self):
        self.cat.add_cv_issues("A", [cvi("a7", "7")], now=1.0)
        self.cat.sync_from_mylar(self.mylar)
        self.assertEqual(self.cat.comic_for_issue("a7"), "A")

    def test_due_for_refresh(self):
        day = 86400.0
        self.assertEqual(self.cat.due_for_refresh(now=0.0, today=TODAY, limit=10), ["A", "B"])
        self.cat.add_cv_issues("A", [], now=0.0)
        self.cat.add_cv_issues("B", [], now=0.0)
        # A and B have nothing dated within 365 days of TODAY, so they're "ended": due after 90 days
        self.assertEqual(self.cat.due_for_refresh(now=89 * day, today=TODAY, limit=10), [])
        self.assertEqual(self.cat.due_for_refresh(now=91 * day, today=TODAY, limit=10), ["A", "B"])

    def test_ongoing_series_due_weekly(self):
        self.cat.add_cv_issues("A", [cvi("a8", "8", "2026-11-01")], now=0.0)
        self.cat.add_cv_issues("B", [], now=0.0)
        self.assertEqual(self.cat.due_for_refresh(now=8 * 86400.0, today=TODAY, limit=10), ["A"])

class TestRefresh(unittest.TestCase):
    # setUp: fixture mylar db, Catalogue, Activity feed, fake clock self.now = 0.0
    def make(self, cv):
        return catalogue.CatalogueRefresh(self.cat, self.mylar, cv, self.feed,
                                          clock=lambda: self.now, today=lambda: TODAY)

    def test_tick_syncs_then_tops_up(self):
        cv = FakeCV({"A": [cvi("a7", "7")]})
        r = self.make(cv); r.tick()
        self.assertEqual(sorted(cv.calls), ["A", "B"])
        self.assertEqual(r.status()["cv_added"], 1)
        self.assertTrue(any("1 new issue for Series A (2020)" in e["msg"] for e in self.feed.since(0)))

    def test_busy_ends_the_pass(self):
        cv = FakeCV(fail={"A": comicvine.ComicVineBusy("budget")})
        r = self.make(cv); r.tick()
        self.assertEqual(cv.calls, ["A"])
        self.assertEqual(r.status()["cv"], "busy")

    def test_error_is_recorded_and_not_retried_at_once(self):
        cv = FakeCV(fail={"A": comicvine.ComicVineError("Object Not Found")})
        r = self.make(cv); r.tick()
        self.now += 700; r.tick()
        self.assertEqual(cv.calls.count("A"), 1)

    def test_no_key_means_no_comicvine(self):
        r = self.make(None); r.tick()
        self.assertEqual(r.status()["cv"], "off")

    def test_sync_error_is_reported_then_cleared(self):
        r = catalogue.CatalogueRefresh(self.cat, os.path.join(self.tmp.name, "gone.db"), None, self.feed,
                                       clock=lambda: self.now, today=lambda: TODAY)
        r.tick()
        self.assertTrue(r.status()["sync_error"])
        r.mylar_path = self.mylar; self.now += 200; r.tick()
        self.assertIsNone(r.status()["sync_error"])
```

- [ ] **Step 2: Run them and see them fail**

Run: `D:\Programs\Python310\python.exe -m unittest tests.test_catalogue -v`
Expected: failures on the new tests (`AttributeError: ... add_cv_issues` / `CatalogueRefresh`)

- [ ] **Step 3: Implement**

- [ ] **Step 4: Run them and see them pass, then run the full suite**

Expected: all OK

- [ ] **Step 5: Commit**

```bash
git add catalogue.py tests/test_catalogue.py
git commit -m "feat: ComicVine tops up the catalogue on a refresh thread"
```

---

### Task 5: Settings

**Files:**
- Modify: `config.py`, `config.ini.example`
- Test: `tests/test_config.py` (create; if config tests already live elsewhere, e.g. `tests/test_mylar_db.py`, add them there instead)

**Interfaces:**
- Produces two new `Config` fields, both with defaults so existing `Config(...)` calls still work:
  - `app_db: str = os.path.join(HERE, "data", "app.db")`
  - `comicvine_key: str = ""`
- Loading: `[app] app_db`; `[comicvine] api_key`, falling back to Mylar's ini key `comicvine_api`, then `""`.
- `config.ini.example` gains `[comicvine]` with `api_key =` and a comment saying it's optional, because Mylar's key is used when blank.

- [ ] **Step 1: Write the failing tests**

```python
def test_comicvine_key_from_tool_ini(self):
    cfg = self.load(tool="[comicvine]\napi_key = TOOLKEY\n", mylar="comicvine_api = MYLARKEY\n")
    self.assertEqual(cfg.comicvine_key, "TOOLKEY")

def test_comicvine_key_falls_back_to_mylar(self):
    cfg = self.load(tool="", mylar="comicvine_api = MYLARKEY\n")
    self.assertEqual(cfg.comicvine_key, "MYLARKEY")

def test_app_db_default_and_override(self):
    self.assertTrue(self.load(tool="", mylar="").app_db.endswith(os.path.join("data", "app.db")))
    self.assertEqual(self.load(tool="[app]\napp_db = X:\\a.db\n", mylar="").app_db, "X:\\a.db")
```

`self.load` writes both ini files to a temp folder and calls `config.load(tool_ini, mylar_ini)`. The tool ini always includes the `[mylar]` and `[airdcpp]` sections `load` needs.

- [ ] **Step 2: Run them and see them fail** (Expected: `AttributeError: 'Config' object has no attribute 'comicvine_key'`)
- [ ] **Step 3: Implement**
- [ ] **Step 4: Run them and see them pass, then run the full suite**
- [ ] **Step 5: Commit**

```bash
git add config.py config.ini.example tests/test_config.py
git commit -m "feat: settings for the app database and ComicVine key"
```

---

### Task 6: Read from the catalogue everywhere

**Files:**
- Modify: `server.py`, `downloads.py` (CRLF), `static/index.html`
- Test: `tests/test_server.py`, `tests/test_downloads.py` (CRLF)

**Interfaces:**
- Consumes: `Catalogue`, `CatalogueRefresh`, `CatalogueError`, `ComicVine`, and `Config.app_db` / `comicvine_key`.
- Produces:
  - `make_server(cfg, airdc, mylar_api, runner, downloads, host=..., port=None, feed=None, library=None, catalogue=None, refresh=None)`.
    - Every `mylar_db.*` call in `server.py` becomes the same-named `catalogue` method.
    - `db_call` becomes `cat_call`, which maps `CatalogueError` to `ApiError(503, "Catalogue unreadable: …")`.
  - `GET /api/catalogue` returns `refresh.status()`, or 503 `"The catalogue refresh isn't running"` when `refresh` is None.
  - `/api/health` swaps its `mylar_db` key for `catalogue`:
    - `"ok"` when `refresh.status()["sync_error"]` is None
    - otherwise `"Mylar sync failed: <error>"`
    - with no `refresh`, a catalogue read succeeding counts as `"ok"`
  - `DownloadManager(..., store=None)`: when `store` is given, `comic_location` and `comic_for_issue` come from it. `issue_status` always stays `mylar_db.issue_status(self.db, …)` (see the rulings).
  - `main()`:
    - builds `Catalogue(cfg.app_db)`
    - runs one `sync_from_mylar` before serving, logging and carrying on if it fails
    - builds `ComicVine(cfg.comicvine_key)` only when the key is set
    - starts `CatalogueRefresh`
    - passes `store=cat` to `DownloadManager` and `catalogue=cat, refresh=refresh` to `make_server`
    - points `LibraryScan` at `lambda: cat.downloaded_issues(None, cfg.annuals_on)`
  - `static/index.html`: the health chip "Mylar DB" becomes "Catalogue" and reads `h.catalogue`, and the fallback object uses `catalogue`.

- [ ] **Step 1: Write the failing tests**

In `tests/test_server.py`:
- `setUp` builds a `Catalogue` in the temp folder, syncs it from the fixture DB and passes `catalogue=self.cat`.
- Existing series and issue tests then run unchanged against the catalogue.
- Two existing tests change meaning:
  - the health test asserting `b["mylar_db"] == "ok"` now asserts `b["catalogue"] == "ok"`
  - the test that removes `self.cfg.mylar_db` to get a 503 now points the catalogue at a corrupt file
    (write `b"not a database"` to it), and expects a 503 starting `Catalogue unreadable`
- New tests:

```python
def test_health_reports_catalogue(self):
    h = self.get("/api/health")
    self.assertEqual(h["catalogue"], "ok")
    self.assertNotIn("mylar_db", h)

def test_catalogue_status(self):
    # setUp variant with refresh=FakeRefresh({"synced_at": 1.0, "sync_error": None, "series": 2, "issues": 10,
    #                                          "cv": "off", "cv_due": 0, "cv_added": 0})
    self.assertEqual(self.get("/api/catalogue")["series"], 2)

def test_catalogue_status_without_refresh(self):
    self.assertEqual(self.get_status("/api/catalogue"), 503)

def test_series_read_from_catalogue_not_mylar(self):
    os.remove(self.db)  # the Mylar DB is gone, the catalogue still answers
    self.assertEqual([s["comic_id"] for s in self.get("/api/series?mode=wanted")["series"]], ["A"])
```

Use the helper names that `tests/test_server.py` already has for GET requests and status codes.

In `tests/test_downloads.py`, add a test where a `DownloadManager` built with `store=cat` files into `cat.comic_location(...)`, even after the series' `ComicLocation` is changed in the Mylar fixture without a re-sync. That shows the location is read from the store.

- [ ] **Step 2: Run them and see them fail**

Run: `D:\Programs\Python310\python.exe -m unittest tests.test_server tests.test_downloads -v`
Expected: the new tests fail (`KeyError: 'catalogue'`, 404 for `/api/catalogue`, `TypeError: unexpected keyword 'store'`)

- [ ] **Step 3: Implement** (server, downloads, page, `main()`)

- [ ] **Step 4: Run the full suite**

Expected: all OK (the 147 existing tests plus the new ones)

- [ ] **Step 5: Commit**

```bash
git add server.py downloads.py static/index.html tests/test_server.py tests/test_downloads.py
git commit -m "feat: pages and jobs read the app's own catalogue"
```

---

### Task 7: Live check

**Files:** none committed. Scratch script in the session scratchpad.

- [ ] **Step 1: Parity against the real Mylar DB**

Write a scratch script that:
- syncs a fresh `Catalogue` in a temp folder from `Q:\Mylar3\mylar.db`
- compares `list_series` (both modes), `comics_info`, `downloaded_issues(None, annuals_on)`, and `missing_issues` for every series in both modes against `mylar_db`, using today's date and `annuals_on` from the live config
- times the sync

Expected: every comparison equal; sync under 30 s. Report any series that differ, with the first differing row.

- [ ] **Step 2: Restart the finder**

First check `/api/activity` for a running search, and ask Frank before restarting if one is running. Restart the finder, and check:
- `/api/health` shows `catalogue: ok`
- `/api/catalogue` shows the series and issue counts
- the page lists the same Wanted series as before

- [ ] **Step 3: One real ComicVine refresh**

Only if a key is configured. Watch `/api/catalogue` for `cv` and `cv_added` after the first pass, and check the activity pane for "ComicVine: … new issues" lines. Expected: `cv` is `ok` or `busy`, never an error mentioning the key.

- [ ] **Step 4: Report** the parity result, sync time, counts and the first ComicVine pass to Frank. Nothing to commit.
