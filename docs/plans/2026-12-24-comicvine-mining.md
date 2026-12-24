# ComicVine Mining (Explore) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Look up comics by creator, character, team, story arc and first appearance, using ComicVine data kept in the app database. Add per-resource request budgets with backoff, an overnight volume-credits pass, and an Explore page with a strip on each series page.

**Architecture:** `comicvine.py` gets a sent-times list per bucket, a global 1.1 s gap, a shared backoff and new read methods (volume credits, entity search and detail, issue stubs, story arcs). Migration 11 adds the `cv_*` tables. `credits.py` (pure) turns issue details into credit and first-appearance rows. `Catalogue.cache_cv_issue` writes those rows in the same transaction as the details. `cvdb.CvStore` holds the SQL for the new tables and the catalogue intersection, and opens the app DB the way `journal.Journal` does. `volume_pass.VolumePass` runs the resumable bulk pass. `explore.Explore` and `explore.Jobs` run the fetches a person is waiting on. `server.py` gets `/api/explore/*`. The page gets a pure `static/js/explore.js`, a `views/explore.js`, a nav item, a series strip and a status line.

**Tech Stack:** Python 3.10 stdlib, sqlite3, plain ES modules (core.js `el()`/`api()`, no innerHTML), unittest, node --test.

**Spec:** `docs/specs/2026-12-24-comicvine-mining-design.md`. Its "Decisions" section is binding.

## Global Constraints

- **Metadata lives only in the app database.** Comic files are never opened for writing. On the DC++ hubs an altered archive is a repack.
- **The ComicVine key never appears** in logs, error text, stored error columns, API answers or page output. Every message goes through `ComicVine._redact`, and no URL is ever logged.
- **Be polite to ComicVine.** Keep the 1.1 s gap between any two requests. Treat HTTP 420/429 or status 107 as "back off". Use per-resource budgets kept under the documented 200/hour (`per_hour=180` per bucket).
- Python is `/d/Programs/Python310/python.exe`. Run tests with `PYTHONUTF8=1 /d/Programs/Python310/python.exe -m unittest tests.test_X` (stdlib unittest, no pytest). Run page tests with `node --test tests/js/*.test.mjs`.
- Standard library only, no new dependencies. Pages are plain ES modules using `el()`/`api()` from `core.js`. `replaceChildren()` does not skip `null`, so filter first. `grep -rc innerHTML static/js` must sum to 0.
- Tests never touch the network. ComicVine is always faked: either a `fetch(url, **kw)` handed to `comicvine.ComicVine`, or a small Fake class like `tests/test_issue_details.py FakeCV`.
- Line endings: `downloads.py`, `search_job.py`, `airdcpp.py`, `tests/fakes.py`, `tests/test_matcher.py` and `tests/test_search_job.py` are CRLF. No task should need them, but if one does, keep CRLF. `git diff --stat` must never show a whole-file rewrite.
- Schema: migration **11** is appended to `store.MIGRATIONS` (user_version 10 → 11). Shipped migrations are never edited. If master gains migration 11 first, take the next free number and renumber every "11" in this plan.
- Bucket names: `issue, volume, person, character, team, story_arc, search, other`. Entity kinds in `cv_entity`: `person, character, team, location, concept, object, arc`.
- Priorities: `FLOORS = {"user": 0, "filing": 10, "explore": 20, "releases": 30, "refresh": 40, "import": 60, "bulk": 80}`, applied per bucket.
- Backoff pauses are 600, 1800 and 3600 s (the cap). Long timeout: 120 s for `person` and `character` detail requests. Everything else keeps 30 s.
- Freshness: entity 90 days, arc 180 days, continuing-series volume credits 30 days, ended series 365 days.
- Explore job ids start with `x`. Search job ids start with `j`.
- Exact copy: `"ComicVine asked us to slow down; resuming at HH:MM"`, `"waiting for ComicVine — resuming ~HH:MM"`, `"ComicVine listed N of M issues"`, `"N issues without roles yet — about …"`, and a ComicVine search button labelled `"Search ComicVine (1 request)"`.

## Review Focus

1. **The same id twice in one ComicVine list** (`issue_credits` or `story_arc.issues` with repeats, or a person listed twice in `person_credits`). Expected: it is stored once, with no primary-key error and no lost save. Tests: Task 4 `test_duplicate_credit_once`, Task 6 `test_duplicate_issue_ids_in_credits`.
2. **Very long credit lists** (Stan Lee has thousands of issues). Expected: intersection and stub selection run as SQL joins on `cv_entity_issue`, never as `IN (?, ?, …)` lists that hit SQLite's variable limit. Test: Task 6 `test_large_entity`, with 5,000 ids.
3. **Odd reply shapes** (`first_appearance_*` set to `null`, `[]`, or one dict instead of a list; a credit item with no `id`). Expected: these count as "none", and the details row still saves. Tests: Task 4 `test_odd_shapes`, Task 7 `test_first_rows_odd_shapes`.
4. **Search text containing LIKE wildcards or quotes** (`100%`, `O'Neil`, `_`). Expected: a literal, case-insensitive substring match. Test: Task 3 `test_search_names_literal`.
5. **A typed or stale Explore address** (`#/explore?kind=person&id=999` for an entity never seen, `kind=volume`, or a non-numeric id). Expected: the route answers 404 or 400 with a plain message, the page offers "Fetch from ComicVine (1 request)" for an unknown but valid entity, and nothing crashes. Test: Task 8 `test_entity_unknown_and_bad_kind`.

---

### Task 1: Migration 11, the new issue fields, and fields_version

**Files:**
- Modify: `store.py` (append migration 11), `comicvine.py` (`ISSUE_FIELDS`, `FIELDS_VERSION`), `catalogue.py` (`cache_cv_issue`, new `cv_issue_versions`, `cv_issue_version`), `issue_details.py` (`_missing` → `_todo`, `_fetch`, `status`)
- Test: `tests/test_store.py`, `tests/test_issue_details.py`

**Interfaces:**
- Produces:
  - Every `cv_*` table used by later tasks (SQL below).
  - `comicvine.FIELDS_VERSION = 2`.
  - `Catalogue.cache_cv_issue(issue_id: str, details: dict, now: float, version: int = comicvine.FIELDS_VERSION) -> None`. This now writes inside `_write`, in one transaction. Task 4 adds its credit rows to that transaction.
  - `Catalogue.cv_issue_versions() -> dict[str, int]` and `Catalogue.cv_issue_version(issue_id: str) -> int | None`.
  - `Fetcher._todo() -> (list[str], int)`: the ids still to fetch (no details first, then version-1 rows), and the library total.
  - `Fetcher.status()` also returns `"old_fields": int`.

Migration 11 (exact):

```sql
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
```

Comment line above it: `# 11: ComicVine mining (Explore): who, what and which arc, kept in the app DB only; never written into files`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_store.py
def test_migration_11(self):  # on a copy of a v10 schema, like test_migration_5
    # build v10 with MIGRATIONS[:10], insert cv_issue_details('1', '{}', 5.0), then store.open_db
    self.assertEqual(c.execute("pragma user_version").fetchone()[0], 11)
    self.assertEqual(c.execute("select fields_version from cv_issue_details").fetchone()[0], 1)
    self.assertTrue({"cv_entity", "cv_entity_issue", "cv_issue_credit", "cv_volume_credit", "cv_volume_fetch",
                     "cv_issue_stub", "cv_arc_issue", "cv_first_appearance"} <= names)

# tests/test_issue_details.py
def test_issue_fields_complete(self):
    for f in ("concept_credits", "object_credits", "characters_died_in", "first_appearance_characters",
              "first_appearance_teams", "first_appearance_locations", "first_appearance_objects",
              "first_appearance_concepts", "first_appearance_storyarcs", "teams_disbanded_in"):
        self.assertIn(f, comicvine.ComicVine.ISSUE_FIELDS.split(","))
def test_new_fetch_writes_version_2(self):
    self.f.prefetch("i1"); self.assertEqual(self.cat.cv_issue_versions(), {"i1": 2})
def test_old_version_refetched_last(self):
    self.cat.cache_cv_issue("i1", CV, 1.0, version=1)   # library has i1, i2, i3
    self.assertEqual(self.f._todo(), (["i2", "i3", "i1"], 3))
    self.assertEqual(self.f.fill_pass(), 3)
    self.assertEqual([c[0] for c in self.cv.calls], ["i2", "i3", "i1"])
    self.assertEqual(self.f.fill_pass(), 0)
def test_status_counts_old_fields(self):
    self.cat.cache_cv_issue("i1", CV, 1.0, version=1)
    st = self.f.status(); self.assertEqual((st["fetched"], st["old_fields"]), (1, 1))
```

- [ ] **Step 2: Run them and check they fail**

Run: `PYTHONUTF8=1 /d/Programs/Python310/python.exe -m unittest tests.test_store tests.test_issue_details -v`
Expected: FAIL. user_version is 10, `cv_issue_versions` and `_todo` raise AttributeError, and the field assertions fail.

- [ ] **Step 3: Implement**

`ISSUE_FIELDS` appends the ten fields, in the spec's order. `Fetcher._fetch` skips an issue only when `cv_issue_version(id) >= FIELDS_VERSION`. `_todo` returns the sorted ids with no row, then the sorted ids with an older version. `fill_pass` and `status` use `_todo`, and `estimate_hours = len(todo) / (per_hour - FLOORS["bulk"])`.

- [ ] **Step 4: Run the tests and check they pass**

Run: the same command as Step 2.
Expected: PASS. All of `test_issue_details`, including the existing tests, stays green.

- [ ] **Step 5: Commit**

`git add store.py comicvine.py catalogue.py issue_details.py tests/test_store.py tests/test_issue_details.py && git commit -m "feat: migration 11, all ComicVine issue fields, fields_version re-fetch last"`

---

### Task 2: Per-resource budgets, the explore priority, and backoff

**Files:**
- Modify: `comicvine.py`
- Test: `tests/test_comicvine.py` (update `test_floor_values`, and change `len(cv._sent)` to `len(cv._sent["search"])` in `test_get_is_thread_safe`)

**Interfaces:**
- Produces:
  - `comicvine.BUCKETS`, holding the eight names, and `comicvine.bucket(path: str) -> str`.
  - `FLOORS["explore"] = 20`, `BACKOFF = (600, 1800, 3600)`, `BACKOFF_RESET = 3600` and `LONG_TIMEOUT = 120`.
  - `ComicVineBusy(message: str, resume_at: float | None = None)`. `.resume_at` is a wall-clock epoch.
  - `ComicVine(api_key, fetch=None, clock=time.monotonic, sleep=time.sleep, per_hour=180, gap=1.1, wall=time.time)`.
  - `ComicVine._get(path, params, priority="user", timeout=None) -> dict`. When `timeout` is set it calls `self.fetch(url, timeout=timeout)`, otherwise `self.fetch(url)`. `_fetch(url, timeout=30)`.
  - `ComicVine.remaining(bucket: str | None = None) -> int`. With `None` it returns the smallest remaining over all buckets.
  - `ComicVine.budgets() -> {"buckets": {name: {"used": int, "left": int, "per_hour": int}}, "paused_until": float | None, "resume": "HH:MM" | None, "backoff_step": int}`. It lists all eight buckets.

- [ ] **Step 1: Write the failing tests**

```python
def test_bucket_names(self):
    for path, b in [("issue/4000-1", "issue"), ("issues", "issue"), ("volume/4050-1", "volume"), ("volumes", "volume"),
                    ("person/4040-1", "person"), ("people", "person"), ("character/4005-1", "character"),
                    ("characters", "character"), ("team/4060-1", "team"), ("teams", "team"),
                    ("story_arc/4045-1", "story_arc"), ("story_arcs", "story_arc"), ("search", "search"),
                    ("publisher/4010-1", "other")]:
        self.assertEqual(comicvine.bucket(path), b, path)
def test_buckets_independent(self):  # per_hour=2, gap=0
    # 2 x volume, 2 x issue OK; a 3rd of either -> ComicVineBusy; search still OK
def test_gap_is_global(self):  # a volume request, then an issue request at once -> slept == [1.1]
def test_floors_per_bucket(self):  # per_hour=100: 21 volume calls; volume at "bulk" -> Busy; issue at "bulk" OK
def test_floor_values(self):
    self.assertEqual(comicvine.FLOORS, {"user": 0, "filing": 10, "explore": 20, "releases": 30, "refresh": 40,
                                        "import": 60, "bulk": 80})
def test_backoff_steps_and_reset(self):  # fetch raises HTTPError 420 while self.limit is True
    # 420 at t=0 -> Busy; resume_at == wall()+600; a call at t=10 (any bucket) -> Busy and NO fetch
    # t=600 -> 420 -> pause 1800; t=2400 -> 420 -> 3600; t=6000 -> 420 -> 3600 (cap)
    # t=9600+3600 -> 420 -> 600 again (reset after an hour of quiet once the pause ended)
    # limit off, t past the pause -> request succeeds
def test_status_107_backs_off(self):  # {"status_code": 107} pauses every bucket for 600
def test_busy_message(self):
    self.assertRegex(str(e), r"^ComicVine asked us to slow down; resuming at \d\d:\d\d$")
def test_budgets_summary(self):
    b = cv.budgets(); self.assertEqual(set(b["buckets"]), set(comicvine.BUCKETS))
    self.assertEqual(b["buckets"]["volume"], {"used": 3, "left": 177, "per_hour": 180}); self.assertIsNone(b["resume"])
    # after a 420: b["resume"] matches r"\d\d:\d\d", b["backoff_step"] == 1
def test_timeout_passed_through(self):  # fetch(url, **kw) records kw
    cv._get("person/4040-1", {}, timeout=comicvine.LONG_TIMEOUT); cv._get("issues", {})
    self.assertEqual(self.kws, [{"timeout": 120}, {}])
def test_key_never_in_error_or_log(self):
    # fetch raises urllib.error.HTTPError(url, 500, "Server Error for " + url, {}, io.BytesIO(b""));
    # a handler on the root logger collects every record during the call
    self.assertNotIn("KEY123", str(e.exception)); self.assertFalse(any("KEY123" in r.getMessage() for r in records))
```

- [ ] **Step 2: Run them and check they fail**

Run: `PYTHONUTF8=1 /d/Programs/Python310/python.exe -m unittest tests.test_comicvine -v`
Expected: FAIL. `bucket`, `budgets` and `LONG_TIMEOUT` are missing, the floors dict differs, and buckets share one budget.

- [ ] **Step 3: Implement**

`self._sent` becomes `dict[bucket, list[float]]`, `self._last` holds the last send time across all buckets, and every check stays under `self._lock`. Inside `_get`, check in this order:

1. If `clock() < self._until`, raise `ComicVineBusy` with the resume message.
2. Check the floor for the bucket (skipped for `user`).
3. Check the hour cap for the bucket. Its `resume_at` is when the bucket's oldest request leaves the hour.
4. Sleep out the global gap.

Backoff when a rate-limit reply arrives at monotonic time `t`:

```
if self._step and t >= self._until + BACKOFF_RESET: self._step = 0
self._step = min(self._step + 1, len(BACKOFF))
self._until = t + BACKOFF[self._step - 1]
raise ComicVineBusy("ComicVine asked us to slow down; resuming at %s" % hhmm(wall-clock resume), resume_at=...)
```

The wall-clock resume time is `wall() + (self._until - clock())`, and `hhmm` uses `time.strftime("%H:%M", time.localtime(x))`. Backoff state lives in memory only. A restart starts at step 0.

- [ ] **Step 4: Run the tests and check they pass**

Run: the same command as Step 2, plus `-m unittest tests.test_issue_details`.
Expected: PASS.

- [ ] **Step 5: Commit**

`git commit -am "feat: ComicVine budgets per resource, explore priority, shared 10/30/60 min backoff"` (it includes the tests).

---

### Task 3: The volume pass (series credits)

**Files:**
- Create: `cvdb.py`, `volume_pass.py`, `tests/test_cvdb.py`, `tests/test_volume_pass.py`
- Modify: `comicvine.py` (`volume_credits`), `catalogue.py` (pull `ongoing_series` out of `due_for_refresh`), `server.py` `main()` (wiring only; the routes come in Task 8)

**Interfaces:**
- Consumes: Task 2 buckets and floors. `Catalogue.settings_get` / `settings_set`. The `series` table.
- Produces:
  - `ComicVine.volume_credits(volume_id: str, priority: str = "bulk") -> dict[str, list[dict]]`. Path `volume/4050-ID`, `field_list=id,person_credits,character_credits,team_credits,location_credits,concept_credits,object_credits`. Keys are `person, character, team, location, concept, object`. Items are `{"entity_id": str, "name": str, "count": int}`. A malformed reply raises ComicVineError.
  - `Catalogue.ongoing_series(today: str) -> set[str]`. `due_for_refresh` now uses it.
  - `cvdb.CvStore(db_path: str)`, with `_read`/`_write` built on `store.open_db` the way `journal.Journal._conn` is:
    - `save_volume_credits(volume_id: str, credits: dict, now: float) -> None` replaces that volume's `cv_volume_credit` rows. It adds name-only `cv_entity` rows with `fetched_at` null, and updates `name` only where `fetched_at is null`. It sets `cv_volume_fetch(fetched_at=now, cv_error=null)`.
    - `volume_failed(volume_id: str, now: float, message: str) -> None`.
    - `volume_fetches() -> dict[str, tuple[float | None, str | None]]`.
    - `entity_series(kind: str, entity_id: str) -> list[{"comic_id", "name", "year", "count"}]`: a join of `cv_volume_credit` with `series`, ordered by count desc, then name.
    - `series_credits(comic_id: str, top: int = 6) -> {"people": [...], "characters": [...]}`. Items are `{"entity_id", "name", "count"}`, ordered by count desc, then name.
    - `search_names(q: str, kind: str, limit: int = 20) -> list[{"kind", "entity_id", "name", "issue_count", "library_count", "fetched": bool}]`. It does a case-insensitive substring match with `like ? escape '\'`, escaping `\ % _`. Prefix matches come first, then `library_count` (the sum of `cv_volume_credit.count`) desc, then name.
  - `volume_pass.VolumePass(cat, cv, cvdb, clock=time.time, today=lambda: date.today().isoformat())`:
    - `SETTING = "volume_pass"` (default `False`), `set_running(on: bool) -> None`, `running() -> bool`.
    - `due(now: float) -> list[str]` and `no_volume_id() -> list[{"comic_id", "name"}]`.
    - `run_pass(limit: int = 200) -> int` and `start_background(sleep=time.sleep)`. The loop runs `run_pass` every `VOLUME_EVERY = 300` s and never dies.
    - `status() -> {"running": bool, "done": int, "total": int, "due": int, "failed": int, "no_volume_id": [...], "estimate_hours": float}`. The estimate is `due / (cv.per_hour - FLOORS["bulk"])`.
    - Constants `CONTINUING_EVERY = 30*86400`, `ENDED_EVERY = 365*86400`, `RETRY_FAILED = 86400`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_cvdb.py (a temp app.db; series rows inserted directly)
def test_save_replaces_volume_rows(self): ...   # second save without "Batman" leaves no Batman row for that volume
def test_names_never_overwrite_fetched(self): ...  # an entity with fetched_at set keeps its name
def test_entity_series_join(self):
    self.assertEqual(db.entity_series("person", "40439"),
                     [{"comic_id": "796", "name": "Batman", "year": "1940", "count": 12}])
def test_series_credits_top(self): ...   # 8 people -> 6, highest count first
def test_search_names_literal(self):
    # names "100% Marvel", "1000 Marvel", "O'Neil", "A_B", "AxB"
    self.assertEqual([r["name"] for r in db.search_names("100%", "person")], ["100% Marvel"])
    self.assertEqual([r["name"] for r in db.search_names("o'neil", "person")], ["O'Neil"])
    self.assertEqual([r["name"] for r in db.search_names("a_b", "person")], ["A_B"])

# tests/test_volume_pass.py
def test_volume_credits_request(self):  # real ComicVine + fake fetch
    # URL has /volume/4050-796/ and the exact field_list; count "12" -> 12; a list missing from the reply -> []
def test_resumes_after_restart(self):   # 3 series, run_pass(limit=2), then a NEW VolumePass on the same db -> fetches only the 3rd
def test_honours_bulk_floor(self):      # real ComicVine per_hour=100, gap=0, 25 series -> run_pass() == 20; 20 fetches
def test_skips_and_records_failures(self):
    # the fake raises ComicVineError for "2": "1" and "3" saved; volume_fetches()["2"][1] is the message
    # due(now) excludes "2" until now + 86400; never-fetched series come before stale ones
def test_busy_stops_pass(self):         # ComicVineBusy -> stops; nothing recorded as failed
def test_paused_does_nothing(self):     # running() False -> run_pass() == 0, no calls
def test_no_key_no_calls(self):         # cv.api_key = "" -> 0, no calls, no stored errors
def test_no_volume_id_listed(self):     # comic_id "M12x" left out of due() and listed in status()["no_volume_id"]
def test_refetch_ages(self):            # continuing due after 30 d, ended after 365 d (ongoing_series decides)
def test_failure_redacted(self):        # fetch raises HTTPError whose msg holds the URL -> stored cv_error and log records lack the key
```

- [ ] **Step 2: Run them and check they fail**

Run: `PYTHONUTF8=1 /d/Programs/Python310/python.exe -m unittest tests.test_cvdb tests.test_volume_pass -v`
Expected: FAIL with `ModuleNotFoundError: cvdb`.

- [ ] **Step 3: Implement**

`due(now)` looks only at series whose `comic_id` fullmatches `\d{1,12}`, and orders them in three groups:

1. Never fetched, by comic_id.
2. Errored, where `now - fetched_at >= RETRY_FAILED`.
3. Successful but older than `CONTINUING_EVERY` (when the series is in `ongoing_series`) or `ENDED_EVERY`.

`run_pass` returns 0 unless `running()` is on and `comicvine.ready(cv)` is true. Then, for each due id up to `limit`: ComicVineBusy stops the pass. Another ComicVineError calls `volume_failed(id, now, str(e))`, which is already redacted. Any other exception calls `volume_failed(id, now, cv._redact("%s: %s" % (type(e).__name__, e)))`. In `main()`, add `cvdb = CvStore(cfg.app_db)`, then `vpass = VolumePass(cat, cv, cvdb)` and `vpass.start_background()`.

- [ ] **Step 4: Run the tests and check they pass**

Run: the same command as Step 2, plus `-m unittest tests.test_catalogue tests.test_comicvine`.
Expected: PASS.

- [ ] **Step 5: Commit**

`git add cvdb.py volume_pass.py comicvine.py catalogue.py server.py tests/test_cvdb.py tests/test_volume_pass.py && git commit -m "feat: resumable volume pass fills series credits at bulk priority"`

---

### Task 4: Issue credits derived from details

**Files:**
- Create: `credits.py`, `tests/test_credits.py`
- Modify: `catalogue.py` (`cache_cv_issue` writes credit rows, new `rebuild_cv_credits`), `issue_details.py` (`start_background` rebuilds once before its loop)

**Interfaces:**
- Consumes: Task 1 tables and `cache_cv_issue`.
- Produces:
  - `credits.LISTS = {"person_credits": "person", "character_credits": "character", "team_credits": "team", "location_credits": "location", "concept_credits": "concept", "object_credits": "object", "story_arc_credits": "arc"}`.
  - `credits.split_roles(role) -> list[str]`: split on commas, stripped, lower-cased, empties dropped. `None` or `""` gives `[""]`.
  - `credits.credit_rows(details: dict) -> list[tuple[str, str, str]]` gives `(kind, entity_id, role)`, deduplicated and sorted. Non-person kinds get role `""`, and items with no `id` are skipped.
  - `credits.names(details: dict) -> list[tuple[str, str, str]]` gives `(kind, entity_id, name)`.
  - `credits.as_list(v) -> list[dict]`: a list keeps its dict items, one dict becomes `[dict]`, and anything else becomes `[]`. Task 7 reuses it.
  - `Catalogue.rebuild_cv_credits() -> int`: rows rebuilt, idempotent.

- [ ] **Step 1: Write the failing tests**

```python
MOORE = {"id": 40439, "name": "Alan Moore", "role": "Writer, Artist"}
def test_roles_split_and_lowercased(self):
    self.assertEqual(credits.credit_rows({"person_credits": [MOORE]}),
                     [("person", "40439", "artist"), ("person", "40439", "writer")])
def test_non_person_role_blank(self):
    self.assertEqual(credits.credit_rows({"character_credits": [{"id": 1699, "name": "Batman"}]}),
                     [("character", "1699", "")])
def test_all_kinds(self): ...   # one item in each of the 7 lists -> 7 kinds, arc for story_arc_credits
def test_duplicate_credit_once(self):
    self.assertEqual(len(credits.credit_rows({"person_credits": [MOORE, MOORE]})), 2)
def test_odd_shapes(self):
    self.assertEqual(credits.credit_rows({"person_credits": None, "team_credits": {"id": 5, "name": "JLA"},
                                          "character_credits": [{"name": "no id"}, "junk"]}), [("team", "5", "")])
def test_cache_rebuilds_credits(self):   # cache_cv_issue twice with different person_credits -> only the second's rows
def test_rebuild_idempotent(self):       # rebuild_cv_credits() twice -> same row set; returns details rows done
def test_names_added_not_overwriting(self): ...  # cv_entity name-only row added; a fetched entity's name kept
```

- [ ] **Step 2: Run them and check they fail**

Run: `PYTHONUTF8=1 /d/Programs/Python310/python.exe -m unittest tests.test_credits -v`
Expected: FAIL with `ModuleNotFoundError: credits`.

- [ ] **Step 3: Implement**

In one `_write` transaction, `cache_cv_issue` upserts the details, deletes `cv_issue_credit where issue_id = ?`, inserts `credit_rows`, and runs `insert … on conflict(kind, entity_id) do update set name = excluded.name where cv_entity.fetched_at is null` for `names`. Put the per-row body in a module helper `_write_credits(c, issue_id, details)` so `rebuild_cv_credits` reuses it. `Fetcher.start_background`'s thread calls `cat.rebuild_cv_credits()` once, inside its try/except, before its first sleep.

- [ ] **Step 4: Run the tests and check they pass**

Run: `-m unittest tests.test_credits tests.test_issue_details tests.test_catalogue`
Expected: PASS.

- [ ] **Step 5: Commit**

`git add credits.py catalogue.py issue_details.py tests/test_credits.py && git commit -m "feat: issue credits (roles split) derived from ComicVine details in the same write"`

---

### Task 5: ComicVine entity search, entity detail and issue stubs (client)

**Files:**
- Modify: `comicvine.py`
- Test: `tests/test_comicvine.py` (new `TestEntities`)

**Interfaces:**
- Consumes: Task 2 `_get(..., timeout=)` and `LONG_TIMEOUT`.
- Produces:
  - `ComicVine.search_entities(query: str, priority: str = "user") -> list[{"kind", "entity_id", "name", "issue_count", "image_url", "deck"}]`. It sends `search` with `resources=person,character,team,story_arc`, `limit=20` and `field_list=id,name,count_of_issue_appearances,image,deck`. `resource_type` `story_arc` maps to kind `arc`, and other types are dropped. `image_url` is `image.small_url`.
  - `ComicVine.ENTITY_PATHS = {"person": "person/4040-", "character": "character/4005-", "team": "team/4060-"}`.
  - `ComicVine.entity(kind: str, entity_id: str, priority: str = "user") -> {"kind", "entity_id", "name", "site_url", "image_url", "issue_count", "issue_ids": [str], "arcs": [{"entity_id", "name"}], "first_issue_id": str | None, "date_last_updated"}`. It uses `field_list=id,name,site_detail_url,image,count_of_issue_appearances,issue_credits,volume_credits,story_arc_credits,first_appeared_in_issue,date_last_updated`, and `timeout=LONG_TIMEOUT` for person and character. Any other kind raises ValueError. `volume_credits` is requested but not stored, because the volume pass is the source for series.
  - `ComicVine.issues_by_ids(ids: list[str], priority: str = "user") -> list[{"issue_id", "volume_id", "volume_name", "number", "int_number", "cover_date", "name"}]`. It sends batches of 100 as `issues?filter=id:a|b|…&field_list=id,volume,issue_number,cover_date,name&limit=100`. An empty list sends nothing.

- [ ] **Step 1: Write the failing tests**

```python
from urllib.parse import urlparse, parse_qs
def test_search_entities_request_and_shape(self):
    q = parse_qs(urlparse(self.urls[0]).query)
    self.assertEqual(q["resources"], ["person,character,team,story_arc"])
    self.assertEqual(q["field_list"], ["id,name,count_of_issue_appearances,image,deck"])
    # results: person, story_arc (-> kind "arc"), volume (dropped)
def test_entity_person(self):
    # path /person/4040-40439/, exact field_list, kw == {"timeout": 120}
    # issue_credits [{"id": 1}, {"id": 2}] -> issue_ids ["1", "2"]; first_appeared_in_issue {"id": 9} -> "9"
def test_entity_team_default_timeout(self):  # kw == {}
def test_entity_kind_checked(self):
    with self.assertRaises(ValueError): cv.entity("volume", "1")
def test_issues_by_ids_batches(self):
    cv.issues_by_ids([str(i) for i in range(250)])
    self.assertEqual(len(self.urls), 3)
    self.assertEqual(parse_qs(urlparse(self.urls[0]).query)["filter"], ["id:" + "|".join(map(str, range(100)))])
    # stub: volume {"id": 796, "name": "Batman"} -> volume_id "796"; int_number == comicvine.int_number(number)
def test_issues_by_ids_empty(self): self.assertEqual((cv.issues_by_ids([]), self.urls), ([], []))
def test_entity_malformed(self): ...  # results [] -> ComicVineError without the key
```

- [ ] **Step 2: Run them and check they fail**

Run: `PYTHONUTF8=1 /d/Programs/Python310/python.exe -m unittest tests.test_comicvine.TestEntities -v`
Expected: FAIL with AttributeError.

- [ ] **Step 3: Implement** the three methods as specified, parsing the way `_volume` and `volume_issues` do. Shape errors raise ComicVineError with `type(e).__name__`.

- [ ] **Step 4: Run the tests and check they pass**

Run: `-m unittest tests.test_comicvine`
Expected: PASS.

- [ ] **Step 5: Commit**

`git commit -am "feat: ComicVine entity search, entity detail and issue stubs by id"`

---

### Task 6: Explore service (entity fetch, intersection, roles queue, stubs, jobs)

**Files:**
- Create: `explore.py`, `tests/test_explore.py`
- Modify: `cvdb.py` (entity methods), `issue_details.py` (`queue`, a priority worker)
- Test: `tests/test_explore.py`, `tests/test_issue_details.py`

**Interfaces:**
- Consumes: Task 5 client methods. Task 4 `cv_issue_credit`. Task 1 `cv_issue_version`. `catalogue._meaning(status)`.
- Produces in `cvdb.CvStore`:
  - `save_entity(detail: dict, now: float) -> None` upserts the full `cv_entity` row (`fetched_at=now`, `cv_error=null`), replaces its `cv_entity_issue` rows with `insert or ignore`, and adds name-only `arc` rows from `detail["arcs"]`.
  - `entity_failed(kind, entity_id, now, message) -> None`.
  - `save_names(rows: list[dict], now: float) -> None` stores search results (name, issue_count, image_url) without touching fetched rows.
  - `entity(kind, entity_id) -> dict | None`. Keys: `kind, entity_id, name, site_url, image_url, issue_count, listed, fetched_at, date_last_updated, cv_error`.
  - `entity_groups(kind, entity_id) -> {"have": [Row], "wanted": [Row], "skipped": [Row], "missing": [{"issue_id", "stub": dict | None}]}`, where `Row = {"issue_id", "comic_id", "series", "year", "number", "int_number", "annual", "issue_date", "roles": list[str] | None}`. `roles` is `None` when the issue has no details row. For non-person kinds it is `[]` when details exist. Rows are ordered by series name, then int_number.
  - `save_stubs(stubs: list[dict], now: float) -> None` and `missing_without_stub(kind, entity_id) -> list[str]`.
- Produces in `explore.py`:
  - `Jobs(clock=time.time, sleep=time.sleep, inline=False)`: `submit(label: str, work: Callable[[], dict]) -> str` and `get(job_id: str) -> dict | None`, returning `{"id", "label", "state": "running" | "waiting" | "done" | "failed", "message", "result"}`. Ids are `"x%d-%s" % (n, run)`.
  - `Explore(cat, cv, cvdb, fetcher, jobs, clock=time.time)`:
    - `ENTITY_STALE = 90*86400`.
    - `fetch_entity(kind, entity_id) -> str`, a job whose result is `{"queued": int}`.
    - `entity_view(kind, entity_id) -> dict | None` returns `{"entity", "series", "groups", "stale": bool, "truncated": bool, "roles_pending": int}`, or `None` when `cv_entity` has no row for it.
    - `fetch_stubs(kind, entity_id) -> str`, a job whose result is `{"fetched": int}`.
    - `search_cv(q: str) -> list`.
- Produces in `issue_details.Fetcher`:
  - `queue(issue_ids: list[str], priority: str = "explore") -> int` returns how many were queued (those below `FIELDS_VERSION`).
  - The worker becomes a `queue.PriorityQueue` of `(rank, seq, issue_id, priority)`, ranked `filing=0, explore=1`. `_worker_once() -> bool` takes one item.
  - `Fetcher(..., sleep=time.sleep)`.

- [ ] **Step 1: Write the failing tests** (real Catalogue on a temp db, seeded with issue rows inserted directly; real CvStore; FakeCV with `entity`, `issues_by_ids` and `search_entities`; a FakeFetcher that records `queue` calls; `Jobs(inline=True, sleep=self.slept.append)`)

```python
def test_groups_before_index(self):
    # Downloaded+location -> have; Archived+location -> have; Archived no location -> skipped;
    # Downloaded no location -> wanted (missing file); Wanted, Snatched -> wanted; Skipped -> skipped; id not in issues -> missing
def test_groups_after_index_use_files(self):
    # meta library_indexed_at set; a non-variant files row -> have; Downloaded+location but no file -> wanted; variant-only -> not have
def test_issue_held_twice(self):  # same issue_id as annual of A (Skipped) and issue of B (Downloaded+loc) -> once, in have, comic_id B
def test_deleted_annual_ignored(self): ...  # annual=1, deleted=1 -> missing
def test_roles_unknown_until_details(self):
    # roles None; after cat.cache_cv_issue(id, {"person_credits": [{"id": 40439, "role": "writer, artist"}]}, 1.0) -> ["artist", "writer"]
def test_fetch_entity_saves_and_queues_roles(self):
    self.assertEqual(self.fetcher.calls, [(sorted([have_id, wanted_id, skipped_id]), "explore")])
    self.assertEqual(jobs.get(jid)["state"], "done")
def test_duplicate_issue_ids_in_credits(self):  # issue_ids ["1", "1", "2"] -> listed == 2, no error
def test_large_entity(self):  # 5,000 issue ids -> save_entity, entity_groups, missing_without_stub all work
def test_truncated_and_stale(self):  # issue_count 300, 200 ids -> truncated True; fetched_at older than 90 d -> stale True
def test_stubs_fetched_once(self):   # 250 missing -> cv.issues_by_ids got 250 ids; a 2nd fetch_stubs fetches none
def test_busy_job_waits_then_finishes(self):
    # cv.entity raises ComicVineBusy("…", resume_at=wall+120) once; a message seen while waiting matches
    # r"^waiting for ComicVine — resuming ~\d\d:\d\d$"; self.slept == [120]; final state "done"
def test_failure_stored_redacted(self):  # ComicVineError -> cv_entity.cv_error set, job "failed", message without the key
def test_search_cv_saves_names(self): ...

# tests/test_issue_details.py
def test_queue_explore(self):  # inline: queue(["i1", "i2"]) -> calls at "explore"; i1 already at v2 is skipped -> returns 1
def test_filing_before_explore(self):  # non-inline, no thread: put explore i1, then filing i2 -> _worker_once fetches i2 first
def test_explore_busy_waits_and_retries(self):  # Busy(resume_at=now+90) once -> sleep(90), then the same id fetched
```

- [ ] **Step 2: Run them and check they fail**

Run: `PYTHONUTF8=1 /d/Programs/Python310/python.exe -m unittest tests.test_explore tests.test_issue_details -v`
Expected: FAIL with `ModuleNotFoundError: explore`.

- [ ] **Step 3: Implement**

The groups use one SQL join from `cv_entity_issue` (for `kind`, `entity_id`) to `issues`. Rows with `annual = 1 and deleted = 1` are skipped. There are no `IN` lists.

- **Have:** if `library_indexed_at` exists, a `files` row (same comic_id, issue_id and annual, `variant is null`). Otherwise status in (`Downloaded`, `Archived`) and `location <> ''`.
- **Wanted:** not have, and `_meaning(status) == "Wanted"`.
- **Skipped:** everything else in `issues`.

An issue id held twice takes its best group (have, then wanted, then skipped) and that row's comic_id. On a tie the non-annual row wins.

`Jobs` work loop:
- ComicVineBusy: set `waiting` with the message, `sleep(max(60, resume_at - wall()))` (60 when `resume_at` is None), then retry. After `MAX_WAITS = 6` waits the job fails with "ComicVine is still busy — try again later".
- ComicVineError: `failed` with `str(e)`.
- Any other exception: `failed` with `cv._redact`ed text.
- Non-inline jobs run on daemon threads.

`fetch_entity` saves the entity, then calls `fetcher.queue(sorted(have + wanted + skipped ids whose roles is None), "explore")`. On a failure it also calls `entity_failed`. `roles_pending` counts the have, wanted and skipped rows whose `roles is None`.

- [ ] **Step 4: Run the tests and check they pass**

Run: the same command as Step 2, plus `-m unittest tests.test_cvdb`.
Expected: PASS.

- [ ] **Step 5: Commit**

`git add explore.py cvdb.py issue_details.py tests/test_explore.py tests/test_issue_details.py && git commit -m "feat: explore service: entity fetch, have/wanted/skipped/missing, roles queued at explore priority, stubs"`

---

### Task 7: Story arcs and first appearances

**Files:**
- Modify: `comicvine.py` (`story_arc`), `credits.py` (`first_rows`), `catalogue.py` (`_write_credits` also writes firsts), `cvdb.py` (arc and firsts methods; `save_entity` stores the entity first appearance), `explore.py` (`fetch_arc`, `arc_view`)
- Test: `tests/test_credits.py`, `tests/test_explore.py`, `tests/test_comicvine.py`

**Interfaces:**
- Consumes: Task 4 `as_list` and `_write_credits`. Task 6 `Jobs` and groups SQL. Task 5 `entity()["first_issue_id"]`.
- Produces:
  - `ComicVine.story_arc(arc_id: str, priority: str = "user") -> {"arc_id", "name", "deck", "publisher", "issue_count", "issue_ids": [str]}`. It uses `story_arc/4045-ID` with `field_list=id,name,deck,publisher,count_of_issue_appearances,issues`, and keeps the API order.
  - `credits.FIRSTS = {"first_appearance_characters": "character", "first_appearance_teams": "team", "first_appearance_locations": "location", "first_appearance_objects": "object", "first_appearance_concepts": "concept", "first_appearance_storyarcs": "arc"}`.
  - `credits.first_rows(details) -> list[tuple[kind, entity_id]]`.
  - `cv_first_appearance` writes: `source='issue'` rows never replace an `'entity'` row, and `'entity'` rows replace anything.
  - `CvStore.save_arc(arc: dict, now) -> None` writes a `cv_entity` kind `arc` row and `cv_arc_issue` positions `0..n-1`, using `insert or ignore` (the first position wins).
  - `CvStore.arc_failed(arc_id, now, message)`.
  - `CvStore.arc_view(arc_id) -> {"arc": dict | None, "members": [{"issue_id", "position", "group", "comic_id", "series", "number", "cover_date"}], "order": "comicvine" | "cover date"}`. `group` is one of `have, wanted, skipped, missing`.
  - `CvStore.firsts(kind: str | None = None) -> list[{"kind", "entity_id", "name", "issue_id", "comic_id", "series", "number", "group", "source"}]` returns catalogue issues only.
  - `Explore.ARC_STALE = 180*86400`, `Explore.fetch_arc(arc_id) -> str` (a job), and `Explore.arc_view(arc_id) -> dict | None`, which adds `"stale"`.

- [ ] **Step 1: Write the failing tests**

```python
def test_story_arc_request_keeps_api_order(self):  # issues [{"id": 30}, {"id": 10}, {"id": 20}] -> issue_ids ["30", "10", "20"]
def test_first_rows(self):
    self.assertEqual(credits.first_rows({"first_appearance_characters": [{"id": 1699}],
                                         "first_appearance_storyarcs": [{"id": 55}]}), [("arc", "55"), ("character", "1699")])
def test_first_rows_odd_shapes(self):
    self.assertEqual(credits.first_rows({"first_appearance_teams": None, "first_appearance_objects": [],
                                         "first_appearance_concepts": {"id": 7}}), [("concept", "7")])
def test_entity_source_wins(self):  # issue-source row, then save_entity(first_issue_id=…) -> source "entity"; re-caching the issue keeps it
def test_arc_api_order_first(self):  # fetched arc: positions beat reversed cover dates; order == "comicvine"
def test_arc_fallback_cover_date_then_number(self):
    # unfetched arc: members from cv_issue_credit kind "arc"; same cover date, numbers "10" and "2" -> 2 first; order == "cover date"
def test_arc_members_groups(self): ...  # have / wanted / skipped / missing labels, same rules as Task 6
def test_firsts_only_catalogue(self): ...
def test_arc_stale_after_180_days(self): ...
```

- [ ] **Step 2: Run them and check they fail**

Run: `PYTHONUTF8=1 /d/Programs/Python310/python.exe -m unittest tests.test_credits tests.test_explore tests.test_comicvine -v`
Expected: FAIL with AttributeError on `first_rows`, `story_arc` and `arc_view`.

- [ ] **Step 3: Implement**

Arc order: a fetched arc (`cv_entity.fetched_at` set) uses `cv_arc_issue` members ordered by `(position, cover_date, int_number)`, and `order` is `"comicvine"`. An unfetched arc uses the `cv_issue_credit` rows (kind `arc`), with `position` set to None, ordered by `(cover_date, int_number)`, and `order` is `"cover date"`. `cover_date` and `int_number` come from `issues.issue_date` and `issues.int_number`, or from `cv_issue_stub`, and a missing cover date sorts last. Pull the group expression out of Task 6 into one helper so arcs and firsts share it.

- [ ] **Step 4: Run the tests and check they pass**

Run: the same command as Step 2.
Expected: PASS.

- [ ] **Step 5: Commit**

`git commit -am "feat: story arcs in ComicVine order with cover-date fallback; first appearances from issues and entities"`

---

### Task 8: Explore routes and wiring

**Files:**
- Modify: `server.py` (`make_server(..., explore=None, vpass=None)`, a new `route_explore`, the `/api/jobs/<id>` fallthrough, `main()` wiring)
- Test: `tests/test_server.py` (new `TestExploreRoutes(TestServer)`, using a real CvStore and Explore with a FakeCV and `Jobs(inline=True)`)

**Interfaces:**
- Consumes: Tasks 3, 6 and 7, `cv.budgets()` and `details.status()`.
- Produces (all JSON; a POST body must be a dict, else 400; every route answers 503 "Explore isn't set up" when `explore is None`):
  - `GET /api/explore/search?q=&kind=person|character|team|arc` returns `{"results": search_names(...)}`. It answers 400 when `q` has fewer than 2 letters or the kind is unknown.
  - `POST /api/explore/search-cv {"q"}` returns `{"results": [...]}`. It answers 503 with no key ("Searching ComicVine needs a ComicVine key (Settings → Library)"), 503 on Busy, 502 on another ComicVineError, and 400 for a short `q`.
  - `GET /api/explore/entity/<kind>/<id>`, where kind is `(person|character|team)` and id is `\d{1,12}`, returns `entity_view`. It answers 404 "ComicVine entity not known here yet" and 400 for a bad kind or id.
  - `POST /api/explore/entity/<kind>/<id>/fetch` and `POST /api/explore/entity/<kind>/<id>/stubs` each return `{"job": id}`, and answer 503 with no key.
  - `GET /api/explore/arc/<id>` returns `arc_view` (404 when unknown). `POST /api/explore/arc/<id>/fetch` returns `{"job"}`.
  - `GET /api/explore/firsts?kind=` returns `{"firsts": [...]}`.
  - `GET /api/explore/series/<comic_id>` returns `series_credits`.
  - `GET /api/explore/status` returns `{"budgets": cv.budgets() | None, "volume_pass": vpass.status() | None, "details": details.status() | None}`.
  - `POST /api/explore/volume-pass {"run": bool}` calls `vpass.set_running` and returns `vpass.status()`. It answers 400 unless `run` is a bool.
  - `GET /api/jobs/x…` returns `explore.jobs.get(id)` (404 "No such job"). Other ids still go to `runner.get`.

- [ ] **Step 1: Write the failing tests**

```python
def test_local_search(self): ...                 # seeded names -> results; q "a" -> 400; kind "volume" -> 400
def test_search_cv_needs_key_and_saves(self): ... # cv None -> 503; FakeCV -> results; then the local search finds them
def test_entity_fetch_job_and_view(self):
    jid = self.call("/api/explore/entity/person/40439/fetch", {})[1]["job"]
    self.assertTrue(jid.startswith("x")); self.assertEqual(self.call("/api/jobs/" + jid)[1]["state"], "done")
    v = self.call("/api/explore/entity/person/40439")[1]; self.assertEqual(set(v["groups"]), {"have", "wanted", "skipped", "missing"})
def test_entity_unknown_and_bad_kind(self):
    self.assertEqual(self.call("/api/explore/entity/person/999")[0], 404)
    self.assertEqual(self.call("/api/explore/entity/volume/1")[0], 400)
    self.assertEqual(self.call("/api/explore/entity/person/abc")[0], 400)
def test_arc_and_firsts(self): ...
def test_status_and_volume_pass_switch(self):
    self.assertEqual(self.call("/api/explore/volume-pass", {"run": True})[1]["running"], True)
    self.assertEqual(self.call("/api/explore/volume-pass", {"run": "yes"})[0], 400)
    self.assertEqual(set(self.call("/api/explore/status")[1]), {"budgets", "volume_pass", "details"})
def test_series_strip_route(self): ...
def test_key_never_in_answers(self):  # FakeCV error text includes "KEY123…" passed through _redact -> no response body contains the key
def test_search_jobs_unaffected(self): ...  # /api/jobs/j1-… still goes to FakeRunner
```

- [ ] **Step 2: Run them and check they fail**

Run: `PYTHONUTF8=1 /d/Programs/Python310/python.exe -m unittest tests.test_server.TestExploreRoutes -v`
Expected: FAIL with 404 "Not found" or a TypeError on the `explore=` keyword.

- [ ] **Step 3: Implement**

Add `route_explore(method, path, q, body)`, called from `route()` before the catch-all. In `main()`, build `jobs = explore.Jobs()` and `exp = explore.Explore(cat, cv, cvdb, details, jobs)`, and pass `explore=exp, vpass=vpass` to `make_server`. Errors go out as `ApiError(…, str(e))` only for ComicVineError, which is already redacted. Anything else goes through `cv._redact`.

- [ ] **Step 4: Run the tests and check they pass**

Run: `PYTHONUTF8=1 /d/Programs/Python310/python.exe -m unittest tests.test_server` in the background (about 6 min).
Expected: OK.

- [ ] **Step 5: Commit**

`git commit -am "feat: /api/explore routes, explore jobs on /api/jobs, wiring"`

---

### Task 9: Page helpers and the explore route

**Files:**
- Create: `static/js/explore.js` (pure, no DOM), `tests/js/explore.test.mjs`
- Modify: `static/js/route.js` (`VIEWS` gains `"explore"`), `tests/js/route.test.mjs`

**Interfaces:**
- Consumes: the Task 8 JSON shapes, and `estimateText` from `static/js/filing.js`.
- Produces:
  - `TABS = [["creators", "Creators", "person"], ["characters", "Characters", "character"], ["teams", "Teams", "team"], ["arcs", "Arcs", "arc"], ["firsts", "First appearances", null]]`.
  - `ROLE_CHIPS = [["any", "Any"], ["writer", "Writer"], ["artist", "Artist"], ["penciler", "Penciler"], ["inker", "Inker"], ["colorist", "Colorist"], ["letterer", "Letterer"], ["cover", "Cover"], ["editor", "Editor"]]`.
  - `roleMatches(roles: string[] | null, chip: string) -> boolean`. `any` is always true. A `null` roles value is false for every other chip. `artist` matches artist, penciler or inker. The rest match exactly.
  - `rolesNote(groups) -> string` and `truncatedNote(entity) -> string`.
  - `bySeries(rows) -> [{comic_id, series, year, rows}]`, ordered by series name (case-insensitive).
  - `missingBySeries(missing) -> {series: [{volume_id, name, rows}], unknown: number}`.
  - `stubRequests(n) -> number`.
  - `statusLines(s) -> string[]`, from `/api/explore/status`.

- [ ] **Step 1: Write the failing tests**

```js
// tests/js/route.test.mjs: add ["explore", {}], ["explore", {tab: "arcs"}], ["explore", {kind: "person", id: "1234"}] to the round trip
test("explore addresses", () => {
  assert.deepEqual(parse("#/explore?kind=person&id=1234"), {view: "explore", params: {kind: "person", id: "1234"}});
  assert.equal(href("explore", {tab: "creators"}), "#/explore?tab=creators");
});
// tests/js/explore.test.mjs
test("role chips", () => {
  assert.equal(roleMatches(["penciler"], "artist"), true);
  assert.equal(roleMatches(["inker"], "penciler"), false);
  assert.equal(roleMatches(["cover"], "artist"), false);
  assert.equal(roleMatches(null, "writer"), false);
  assert.equal(roleMatches(null, "any"), true);
});
test("notes", () => {
  const r = (roles) => ({roles});
  assert.equal(rolesNote({have: Array(40).fill(r(null)), wanted: Array(8).fill(r(null)), skipped: [r(["writer"])], missing: []}),
               "48 issues without roles yet — about 20 min");
  assert.equal(rolesNote({have: [], wanted: [], skipped: [], missing: []}), "");
  assert.equal(truncatedNote({listed: 200, issue_count: 300}), "ComicVine listed 200 of 300 issues");
  assert.equal(truncatedNote({listed: 300, issue_count: 300}), "");
});
test("grouping", () => { /* bySeries sorts "batman" before "Swamp Thing"; missingBySeries puts stub-less ids in unknown */ });
test("stub requests", () => { assert.equal(stubRequests(1000), 10); assert.equal(stubRequests(1), 1); assert.equal(stubRequests(0), 0); });
test("status lines", () => {
  const b = (u) => ({used: u, left: 180 - u, per_hour: 180});
  assert.deepEqual(statusLines({budgets: {buckets: {issue: b(12), volume: b(95), search: b(0)}, resume: null},
                                volume_pass: {running: true, done: 412, total: 1300, due: 888, failed: 3, no_volume_id: [{}, {}], estimate_hours: 8.9}}),
    ["ComicVine this hour: issues 12/180 · series 95/180",
     "Series credits: 412 of 1300 series · about 9 h to go · 3 failed, retried tomorrow · 2 series have no ComicVine id"]);
  assert.deepEqual(statusLines({budgets: {buckets: {issue: b(0)}, resume: "14:05"}, volume_pass: {running: false, done: 1300, total: 1300, due: 0, failed: 0, no_volume_id: []}}),
    ["ComicVine this hour: nothing used yet", "ComicVine asked us to slow down — resuming at 14:05", "Series credits: all 1300 series · paused"]);
});
```

The bucket labels in `statusLines`, in `BUCKETS` order, are `issue→issues, volume→series, person→creators, character→characters, team→teams, story_arc→arcs, search→searches, other→other`. A bucket with `used: 0` is left out. `rolesNote` uses `estimateText(n / 160)`.

- [ ] **Step 2: Run them and check they fail**

Run: `node --test tests/js/*.test.mjs`
Expected: FAIL with an import error for `explore.js`, and `#/explore` parses to home.

- [ ] **Step 3: Implement** the interfaces above.

- [ ] **Step 4: Run the tests and check they pass**

Run: the same command as Step 2.
Expected: 0 fail.

- [ ] **Step 5: Commit**

`git add static/js/explore.js static/js/route.js tests/js && git commit -m "feat: explore route and page helpers (role chips, groups, notes, status lines)"`

---

### Task 10: The Explore page

**Files:**
- Create: `static/js/views/explore.js`
- Modify: `static/js/main.js` (add the `explore` loader to `VIEWS`, and `["explore", "Explore"]` to `NAV` right after Library), `static/js/addseries.js` (`openAddSeries(prefill = "", volume = null)`), `static/app.css` (tabs, chips, groups)

**Interfaces:**
- Consumes: the Task 8 routes and the Task 9 helpers. `href("series", {id})`.
- Produces:
  - `render(root, params)` in `views/explore.js` returns a cleanup function that stops job polling and timers.
  - `openAddSeries(prefill, volume)`. When `volume = {volume_id, name}` is given, the dialog opens on that one volume's row (Format + Add, via `/api/series/add`) without sending a ComicVine search. The search box still holds `prefill` for a manual search.

- [ ] **Step 1: Build the page**, following spec §7.
  - Tabs come from `TABS`, and `#/explore` means `tab=creators`.
  - Each tab has a search box. Local suggestions come from `GET /api/explore/search`, debounced 200 ms and only from 2 letters. A `"Search ComicVine (1 request)"` button sends POST search-cv. Every result links to `href("explore", {kind, id})`.
  - The firsts tab lists `GET /api/explore/firsts` by group.
  - **Entity page** (`kind` person, character or team):
    - Header: image (only `https://` URLs), name, ComicVine link, and `"ComicVine lists N issues · fetched <ago> · Refresh"`, plus `truncatedNote`.
    - "Series in your library" (no role or issue list; says so), linking `#/series/<comic_id>`.
    - Role chips, shown only for `person`, with `rolesNote`.
    - Groups Have / Wanted / Skipped (collapsed) / Not in catalogue, each `bySeries` with counts. Not in catalogue shows `"N issues · Show (about K requests)"` until it is expanded, then POSTs stubs. Its series rows get an "Add series" button calling `openAddSeries(name, {volume_id, name})`.
  - Opening an entity with `fetched_at` null, or with `stale` true, POSTs fetch at once. The cached answer stays on screen.
  - A 404 shows `"Not known here yet"` with a `"Fetch from ComicVine (1 request)"` button.
  - **Arc page** (`kind=arc`): members in order, each with its group label, and the note `"ComicVine order"` or `"Ordered by cover date (not fetched from ComicVine yet)"`. The fetch and stale behaviour match the entity page.
  - Jobs are polled at `/api/jobs/<id>` every 2 s. A `waiting` message is shown as given, and `done` reloads the view.
  - Build DOM with `el()` only, and filter out `null` before `replaceChildren`.

- [ ] **Step 2: Check it**

Run: `node --test tests/js/*.test.mjs` and `grep -rc innerHTML static/js`
Expected: 0 fail, and the innerHTML counts sum to 0.

- [ ] **Step 3: Commit**

`git add static && git commit -m "feat: Explore page (tabs, entity and arc pages, groups, role chips) and Add series from a volume"`

---

### Task 11: Series strip and status line

**Files:**
- Modify: `static/js/views/series.js` (a credits strip under the trades strip), `static/js/views/settings.js` (a status block in the ComicVine details section), `static/js/views/explore.js` (footer), `static/js/explore.js` (`creditLabel`)
- Test: `tests/js/explore.test.mjs`

**Interfaces:**
- Consumes: `GET /api/explore/series/<id>`, `GET /api/explore/status`, `POST /api/explore/volume-pass`, and `statusLines`.
- Produces: `creditLabel({name, count}) -> "Alan Moore (12)"`.

- [ ] **Step 1: Write the failing test**

`assert.equal(creditLabel({name: "Alan Moore", count: 12}), "Alan Moore (12)")`

- [ ] **Step 2: Run it and check it fails**

Run: `node --test tests/js/explore.test.mjs`
Expected: FAIL, because `creditLabel` is not exported.

- [ ] **Step 3: Implement**
  - **Series strip:** after `reload()`, fetch the series credits. It is hidden when both lists are empty, or on error. Otherwise it shows two rows, "Creators" and "Characters", each with up to 6 `creditLabel` links to `href("explore", {kind: "person" | "character", id})`.
  - **Settings** (ComicVine details): `statusLines` as `div.small` lines, plus a "Start series credits" / "Pause series credits" button that POSTs `{run}` and redraws. It refreshes every 30 s while Settings is open, and the timer is cleared in cleanup.
  - **Explore footer:** the same lines, refreshed every 30 s.

- [ ] **Step 4: Run the tests and check they pass**

Run: `node --test tests/js/*.test.mjs` and `grep -rc innerHTML static/js`
Expected: 0 fail, and the sum is 0.

- [ ] **Step 5: Commit**

`git add static tests/js && git commit -m "feat: creators/characters strip on series pages; ComicVine budgets and volume pass in Settings and Explore"`

---

### Task 12: Whole check, dev server and live checks

- [ ] Run the full suite in the background: `PYTHONUTF8=1 /d/Programs/Python310/python.exe -m unittest discover -s tests` should give OK. `node --test tests/js/*.test.mjs` should give 0 fail. `grep -rc innerHTML static/js` should sum to 0. `git diff --stat master` should show no whole-file rewrites of CRLF files.
- [ ] Dev server (`tools/devserver.py <scratch>`, over a copy of app.db): seed `cv_volume_credit` / `cv_entity` rows and a few `cv_issue_details` rows in the copy by hand. Do not start the volume pass. Then check:
  - Explore tabs, suggestions and the entity page with Have / Wanted / Skipped / Not in catalogue.
  - Role chips filter, and the roles note shows.
  - The arc page and its fallback-order note.
  - The series strip links into Explore.
  - Settings shows the budget lines.
  - The browser console shows no errors.
- [ ] Final review (most capable model) on the branch, then one fix pass.
- [ ] Ask Frank before merging and restarting. **Only with his go-ahead**, run the spec's one-off live checks by hand at "user" priority (about 6 requests): search limit 20, the length of Stan Lee's `issue_credits` against his count, whether arc order is curated, `first_appearance_*` on Batman's first appearance, and whether `characters` accepts an `id:` filter. Record the answers in the spec's Testing section. After the restart, Frank starts the volume pass from Settings.
- [ ] Not built in this plan: the optional `characters?filter=id:…` bulk fill of first appearances (spec §6). It waits on the live check's answer and gets its own small plan if the check succeeds.
