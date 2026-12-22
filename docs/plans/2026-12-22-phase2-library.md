# Phase 2: Library and Wanted Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The app learns what's on disk by itself. Every comic file under the library roots is matched to its issue and described: digital or scan, tags, group, variant. "Have" and Wanted then come from those files, not from Mylar's record. Unmatched files, duplicates, variants and dead ends each get a list.

**Architecture:**
- **`variants.py`:** your fork's variant-cover detection, ported.
- **`library_index.py`:**
  - pure `match_file` and `describe` functions
  - `LibraryIndex`, which walks the roots, reuses the page-height cache, and writes one row per file into a new `files` table in `data/app.db`
- **`Catalogue`'s "have" test:** once the index has finished a pass, `missing_issues` and `list_series` ask "is there a matched, non-variant file?" instead of "does Mylar record a location?". Before the first pass they answer exactly as in phase 1.
- **Dead ends:** `JobRunner` reports each searched issue's outcome into a `searches` table, and the series search skips dead ends.
- **Retired:** `LibraryIndex` replaces `LibraryScan` and keeps its `scans`, `note`, `status` and `start` methods, so the Upgrade mode and `DownloadManager` hooks don't change. `LibraryScan` is deleted.

**Tech Stack:** Python 3.10 (`D:\Programs\Python310\python.exe`), standard library only.

**Spec:** `docs/specs/2026-12-22-standalone-app-design.md`, section 2, build order phase 2.

## What the real library showed (probe, 2026-12-22)

- **26,343 comic files** under `q:\Comics\! --- ! Mylar ! --- !`. Walking them takes 28 s. Every one of the 1,323 series has its own folder, and no two series share one.
- **Matching by folder + number** gives:
  - 24,238 files matched to exactly one issue
  - 14 ambiguous, all annuals sharing #1 across years (the year in the name settles 13 of them)
  - 38 numbers not found in the series
  - 2 with no number
  - 2,051 files in folders that aren't a Mylar series (e.g. `Avatar Press\Providence\V2015`)
- **Mylar's record vs the disk:**
  - **868 issues Mylar marks Downloaded have no file on disk.**
  - 38 issues have a file on disk that Mylar doesn't record.
- **Mylar's recorded filename** catches names the number rules miss: `Batman 616A`, `Spider-Man-Deadpool 001.MU`, and `The Terrifics Annual 001`, which is a series *named* Annual.
- **198 issues have two or more files**, mostly a `.cbr` and a `.cbz` of the same release.

## Global Constraints

- Standard library only. Run tests with `D:\Programs\Python310\python.exe -m unittest discover -s tests` from the project folder.
- Line endings:
  - **CRLF:** `downloads.py`, `search_job.py`, `tests/fakes.py`, `tests/test_downloads.py`, `tests/test_search_job.py`.
  - **LF:** `server.py`, `catalogue.py`, `store.py`, `library.py`, `config.py`, `static/index.html`, `tests/test_server.py`, `tests/test_catalogue.py`, `tests/test_library.py`, and all new files.
  - Edit CRLF files through bytes → LF → edit → CRLF.
- **The library is read-only in this phase.** Nothing renames, moves or deletes a library file: duplicates and variants are reported only (spec section 2, side by side).
- `mylar.db` stays read-only.
- All paths are compared through `_key(path) = os.path.normcase(os.path.normpath(path))`. Mylar's locations mix `/` and `\`.
- Comic files are names ending in `.cbr`, `.cbz`, `.cb7`, `.pdf`, `.zip` or `.rar`, in any case.
- **Variant files never count as having an issue**, and never make an issue a duplicate.

## Rulings made while planning

1. **Downloaded in Mylar, no file on disk.** These show status `Missing file`, count as missing, and are included in Wanted mode. Confirmed by Frank on 2026-12-22. *Cost if wrong:* searching them re-downloads files someone deleted on purpose.
2. **Matching order** for each file:
   1. a manual assignment
   2. Mylar's recorded filename for an issue of that folder's series
   3. folder + issue number (annual or not), with the year in the name breaking ties
   4. otherwise Unmatched, with a reason

   *Cost if wrong:* a file Mylar mis-recorded stays matched to Mylar's choice.
3. **Until the index has finished one pass**, "have" falls back to Mylar's record, so a restart never shows the whole library as missing. *Cost if wrong:* none. It's the phase 1 behaviour.
4. **Dead end** means the last two searches of an issue found no match. It lasts 14 days from the latest search, then the issue is searched again. A series search skips dead ends unless they're ticked explicitly, and any match clears the state. *Cost if wrong:* a newly posted release is found up to 14 days later.
5. **Library roots** default to the deepest folder that contains every series folder (`q:\Comics\! --- ! Mylar ! --- !` here), and can be set with `[library] roots` (`;`-separated). *Cost if wrong:* series kept elsewhere are missed until the setting is added.
6. **A file in a `Variants` subfolder of a series folder** belongs to that series.
7. **A variant** is a name matching the fork's rules *and* a file ≤ 13 MiB (the fork's size rule), or any file inside a `Variants` folder. *Cost if wrong:* a full issue with "variant" in its name and under 13 MiB stops counting as had. That's rare, because single-issue scans run 20–60 MB.
8. **Upgrade mode lists an issue** when it has matched files and every one of them is a scan.

## Review Focus

1. **A root folder that's missing or unreadable mid-walk** (the Q: drive asleep, a permission error). Expected: the pass fails, the previous `files` rows and "have" answers stay as they were, and `status()` shows the error. It must never record "every file vanished". Tested in Task 4 (`test_unreadable_root_keeps_last_index`).
2. **A file removed between the walk and the measure.** Expected: no crash, and the file is left out. Tested in Task 4 (`test_file_vanishes_mid_pass`).
3. **Odd names:** no extension, `"Annual Annual"`, `"000.5"`, `"616A"`, `"1.MU"`, non-ASCII. Expected: matched through Mylar's filename, or listed as Unmatched with a reason. Never a crash. Tested in Task 3 (`test_odd_names`).
4. **A series whose Mylar location changes between passes.** Expected: its files are re-matched on the next pass with no stale rows left. Tested in Task 4 (`test_moved_series_folder`).
5. **A page read during an index write.** Expected: consistent "have" answers and no "database is locked". Tested in Task 4 (`test_read_during_index_write`).

---

### Task 1: Schema v3, settings for the roots

**Files:**
- Modify: `store.py`, `config.py`, `config.ini.example`
- Test: `tests/test_store.py`, `tests/test_config.py`

**Interfaces:**
- Produces:
  - **Migration v3:**
    ```sql
    create table files (
      key text primary key,            -- _key(path)
      path text not null, size integer, mtime integer, height integer,
      comic_id text, issue_id text, annual integer,
      how text,                         -- 'assigned' | 'mylar' | 'number' | null (unmatched)
      reason text,                      -- why unmatched
      tags text,                        -- JSON list, as parsed from the name
      grp text, kind text,              -- kind: 'digital' | 'scan' | 'unknown'
      variant text,                     -- label, or null when not a variant
      seen_at real);
    create index files_by_issue on files(comic_id, issue_id, annual);
    create table assignments (key text primary key, comic_id text not null, issue_id text not null,
                              annual integer not null);
    create table searches (comic_id text not null, issue_id text not null, annual integer not null,
                           searched_at real not null, found integer not null);
    create index searches_by_issue on searches(comic_id, issue_id, annual, searched_at);
    ```
  - **`Config.library_roots: tuple = ()`**, read from `[library] roots`, split on `;`, with blanks stripped. An empty tuple means "work it out from the series folders" (ruling 5).

- [ ] **Step 1: Write the failing tests**
  - `test_store`: `test_v3_tables` asserts `{"files", "assignments", "searches"} <= tables`.
  - `test_config`:
    - `test_library_roots`: `"[library]\nroots = Q:\\A ; R:\\B\n"` gives `("Q:\\A", "R:\\B")`.
    - `test_library_roots_default`: the default is `()`.
- [ ] **Step 2: Run them and see them fail.** Run `python -m unittest tests.test_store tests.test_config`. Expected: 3 failures.
- [ ] **Step 3: Implement.** Append migration v3. Add the Config field and its loading. Add `[library]` with a commented `roots =` line to `config.ini.example`.
- [ ] **Step 4: Run them and see them pass, then run the full suite.**
- [ ] **Step 5: Commit** with the message `feat: schema for the library index, searches and assignments`.

---

### Task 2: Variant detection

**Files:**
- Create: `variants.py`, `tests/test_variants.py`, `tests/fixtures/variant_filenames.txt`

**Interfaces:**
- Produces:
  - `variants.MAX_VARIANT_BYTES = 13 * 1024 * 1024`
  - `variants.is_variant_name(name) -> bool`
  - `variants.label(name) -> str | None`
  - `variants.is_variant(name, size) -> bool`: `is_variant_name(name) and size <= MAX_VARIANT_BYTES`

**Port** `VARIANT_EXCLUDE_RE`, `VARIANT_DETECT_RE`, `VARIANT_DESCRIPTOR_RE` and `COVER_ONLY_RE` unchanged, along with the logic of `is_variant_cover_filename` and `extract_variant_descriptor` from the fork. Read them from git rather than retyping:

```
git -C "F:/Projects/Github Repos/_mirror-backup/mylar3-easynews-ddl.git" show wip/variant-covers-uncommitted:mylar/variant_covers.py
git -C "F:/Projects/Github Repos/_mirror-backup/mylar3-easynews-ddl.git" show "wip/variant-covers-uncommitted:Variant filenames.txt" > tests/fixtures/variant_filenames.txt
git -C "F:/Projects/Github Repos/_mirror-backup/mylar3-easynews-ddl.git" show wip/variant-covers-uncommitted:tests/test_variant_covers.py
```

- [ ] **Step 1: Write the failing tests.** Port the fork's pytest cases to `unittest`:
  - `NON_VARIANT_FILENAMES` (all must give `is_variant_name` False)
  - `VARIANT_SAMPLES` (`is_variant_name` True and `label` equal to the second value)
  - every line of `variant_filenames.txt` that isn't in `NON_VARIANT_FILENAMES` gives True, matching what the fork's own list test asserts (read it and port that assertion as it is)

  Plus:
  ```python
  def test_size_rule(self):
      n = "Blood Hunt 001 (2024) Artgerm Variant (Digital) (MikeNY76).cbz"
      self.assertTrue(variants.is_variant(n, 5 * 2**20))
      self.assertFalse(variants.is_variant(n, 40 * 2**20))
      self.assertFalse(variants.is_variant("Batman 402 (1986) (digital) (Empire).cbz", 1000))
  ```
- [ ] **Step 2: Run them and see them fail.** Expected: `ModuleNotFoundError: No module named 'variants'`.
- [ ] **Step 3: Implement `variants.py`.**
- [ ] **Step 4: Run them and see them pass.** If a line of the fixture fails, compare it with the fork's own test expectations before changing a regex. A regex change is a ledger ruling.
- [ ] **Step 5: Commit** with the message `feat: variant cover detection, ported from the Mylar fork`.

---

### Task 3: Matching and describing one file

**Files:**
- Create: `library_index.py` (pure functions only in this task), `tests/test_library_index.py`

**Interfaces:**
- Consumes: `matcher.parse_filename`, `matcher.normalise_issue`, `matcher.is_digital`, `library.is_scan`, `variants.is_variant`, `variants.label`
- Produces:
  - `library_index._key(path) -> str`
  - **`class SeriesIndex`**, built from the catalogue by `SeriesIndex.build(rows_series, rows_issues, assignments)`.
    - `rows_series` holds `(comic_id, name, location)`.
    - `rows_issues` holds `(comic_id, issue_id, annual, number, issue_date, release_date, location)`.
    - `assignments` is `{key: (comic_id, issue_id, annual)}`.
    - It holds `by_folder: {_key(location): comic_id}`, `by_mylar_name: {(comic_id, filename.lower()): (issue_id, annual)}`, `by_number: {(comic_id, annual, normalised_number): [(issue_id, year)]}`, and `annual_series: set(comic_id)` (series whose name contains the word "annual").
  - **`match_file(path, idx) -> (comic_id, issue_id, annual, how, reason)`.** The rules, in order:
    1. `idx.assignments[_key(path)]` gives `how='assigned'`.
    2. The folder is `parent(path)`, or its parent when the parent is named `Variants` (any case). A folder not in `by_folder` gives `(None, None, None, None, "folder isn't a series")`.
    3. `by_mylar_name[(comic_id, basename.lower())]` gives `how='mylar'`.
    4. Parse the name. With no number: `reason="no issue number in the name"`.
    5. `annual = 1` if `\bannual\b` (case-insensitive) is in the name and the series isn't in `annual_series`, else 0.
    6. Look up the candidates in `by_number`.
       - None: `reason="no #%s in this series"`.
       - One: `how='number'`.
       - Several: pick the one whose year is nearest the parsed year. A tie, or no parsed year, gives `reason="#%s matches %d issues"`.
  - **`describe(path, size, height) -> dict(tags, grp, kind, variant)`:**
    - `tags`: `parse_filename(name).tags`, or `[]`.
    - `grp`: the last tag that isn't one of `digital`, `c2c`, `noads`, `webrip`, `hybrid`, `hd`, `f`, `fixed`, `cover only` (case-insensitive), or `None`.
    - `kind`:
      - `'digital'` if `matcher.is_digital(name)` or (`height` and not `is_scan(height)`)
      - `'scan'` if `height` is known and `is_scan(height)`
      - otherwise `'unknown'`
    - `variant`: `label(name) or "variant"` when `variants.is_variant(name, size)` or the file is inside a `Variants` folder, else `None`.

- [ ] **Step 1: Write the failing tests.** Build a small `SeriesIndex` by hand: series `A` at `q:\L\A`, a series `T` named "The Terrifics Annual" at `q:\L\T`, and issues for each.

```python
def test_mylar_name_first(self):          # "Batman 616A (2003).cbr" recorded by Mylar for issue a616
def test_number_match(self):              # "Series A 002 (2020).cbz" -> a2, how 'number'
def test_annual_by_name(self):            # "Series A Annual 001 (2020).cbz" -> aa1 (annual 1)
def test_series_named_annual(self):       # "The Terrifics Annual 001 (2018).cbr" in T -> issue t1, annual 0
def test_year_breaks_ties(self):          # two annual #1s dated 2021 and 2022; "(2022)" picks the 2022 one
def test_tie_is_unmatched(self):          # same, file without a year -> reason "#1 matches 2 issues"
def test_unknown_folder(self):            # q:\L\Other\x 001.cbz -> reason "folder isn't a series"
def test_variants_folder(self):           # q:\L\A\Variants\Series A 002 (2020) (VC - X).cbz -> a2, describe variant set
def test_assignment_wins(self):           # an assignment for an unknown-folder file -> how 'assigned'
def test_odd_names(self):                 # "Zot 000.5 (1986).cbr", "Batman Annual Annual 001 (2017).cbr",
                                          # "Ünïcode 003 (2001).cbz", "no extension", "1.MU": never raise; matched or reason set
def test_describe(self):
    d = library_index.describe(r"q:\L\A\Series A 002 (2020) (digital) (Marika-Empire).cbz", 30 * 2**20, 1500)
    self.assertEqual((d["kind"], d["grp"], d["variant"]), ("digital", "Marika-Empire", None))
    d = library_index.describe(r"q:\L\A\Series A 002 (2020) (c2c).cbr", 30 * 2**20, 1450)
    self.assertEqual((d["kind"], d["grp"]), ("scan", None))
    self.assertEqual(library_index.describe(r"q:\L\A\x 002.cbr", 30 * 2**20, None)["kind"], "unknown")
```

Each test asserts the full returned tuple.

- [ ] **Step 2: Run them and see them fail.** Expected: `ModuleNotFoundError: No module named 'library_index'`.
- [ ] **Step 3: Implement** `_key`, `SeriesIndex`, `match_file` and `describe`.
- [ ] **Step 4: Run them and see them pass.**
- [ ] **Step 5: Commit** with the message `feat: match a library file to its issue and describe it`.

---

### Task 4: The library index

**Files:**
- Modify: `library_index.py`, `catalogue.py` (read helpers only)
- Test: `tests/test_library_index.py`

**Interfaces:**
- Consumes: `Catalogue`, `store.open_db`, `library.page_height`, and Task 3's functions.
- Produces:
  - `Catalogue.index_inputs() -> (rows_series, rows_issues, assignments)`, the shapes `SeriesIndex.build` takes.
  - `Catalogue.replace_files(rows: list[dict], finished_at: float)`: replaces the whole `files` table in one transaction and sets `meta.library_indexed_at`.
  - `Catalogue.upsert_file(row: dict)`
  - `Catalogue.indexed_at() -> float | None`
  - **`class LibraryIndex`**, built as `LibraryIndex(cat, roots=(), json_cache=None, measure=page_height, feed=None, every=6*3600, workers=2, walk=os.walk)`:
    - `.roots`: the given roots, or (ruling 5) the deepest common folder of all series locations.
    - **`.run_once()`:**
      1. Walk the roots, collecting comic files. A walk error on a root (`onerror`) aborts the pass: `state='error'`, and the table is untouched.
      2. `stat` each file. A missing file is skipped.
      3. Find the height: a `files` row with the same size and mtime → the JSON cache (`json_cache`, `{normcased path: [size, mtime, height]}`) → `measure(path)`. Measuring uses `workers` threads, as `LibraryScan` does now.
      4. `match_file`, then `describe`.
      5. `replace_files(rows)`.
      6. Post one activity line: `Library: 26,343 files — 24,238 matched, 2,105 unmatched, 9,870 scans, 198 duplicates`.
    - **`.status() -> dict`:** `state, done, total, finished_at, error, files, matched, unmatched, scans, digital, unknown, variants, duplicates`. The `scans`, `digital` and `unknown` counts cover matched, non-variant files only. The page's `#libstat` line reads `state`, `done`, `total`, `scans` and `digital`, as before.
    - **`.scans(comic_id=None) -> list[dict]`:** issues whose matched non-variant files are all `kind='scan'` (ruling 8). Same keys as `LibraryScan.scans()`: `issue_id, comic_id, series, number, year, annual, status, path, height`. When there are several files, `path` and `height` come from the tallest.
    - **`.note(issue_id, path, height)`:** an upgraded file is recorded at once, with `comic_id` from `cat.comic_for_issue` and `how='assigned'`.
    - `.unmatched() -> list[dict(path, reason, size)]`
    - `.duplicates() -> list[dict(comic_id, issue_id, annual, series, number, files=[dict(path, kind, height, grp, size)])]`
    - `.variants(comic_id=None) -> list[dict(path, comic_id, issue_id, number, label)]`
    - `.assign(path, comic_id, issue_id, annual=False)`: stores the assignment and updates that file's row at once.
    - `.start()`: a daemon thread running `run_once` every `every` seconds.

- [ ] **Step 1: Write the failing tests.** Build a temp library tree (empty files are fine), a Mylar fixture whose `ComicLocation`s point into it, a synced `Catalogue`, and a fake `measure` that returns heights from a dict.

```python
def test_indexes_and_matches(self):        # counts in status(); a2 matched; Other\x.cbz unmatched with reason
def test_heights_reused(self):             # second run_once: measure not called for unchanged files
def test_json_cache_imported(self):        # json_cache gives the height; measure not called
def test_scans_and_upgrade_shape(self):    # an issue with one scan file -> scans() row with the old keys
def test_digital_file_is_not_a_scan(self):
def test_variant_not_counted(self):        # a variant file only -> not in scans(), listed in variants()
def test_duplicates(self):                 # .cbr + .cbz of a2 -> duplicates() one entry with two files
def test_assign(self):                     # assign an unmatched file -> matched, survives the next run_once
def test_note(self):                       # note() a new path -> scans()/rows reflect it before the next pass
def test_unreadable_root_keeps_last_index(self):   # walk raising on the root -> state 'error', rows unchanged
def test_file_vanishes_mid_pass(self):     # measure deletes the file and raises OSError -> pass completes, file skipped
def test_moved_series_folder(self):        # change ComicLocation, re-sync, run_once -> rows follow, none stale
def test_read_during_index_write(self):    # reader thread on cat.missing_issues while run_once x10 -> no errors
def test_default_roots(self):              # roots=() -> the common parent of the series folders
```

- [ ] **Step 2: Run them and see them fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run them and see them pass, then run the full suite.**
- [ ] **Step 5: Commit** with the message `feat: library index of every file on disk, matched to its issue`.

---

### Task 5: "Have" comes from the disk

**Files:**
- Modify: `catalogue.py`
- Test: `tests/test_catalogue.py`

**Interfaces:**
- Produces the same method signatures as phase 1, with new answers once `indexed_at()` is set:
  - **Have:** an issue is had when a `files` row with its `(comic_id, issue_id, annual)` has `variant is null`.
  - **Candidates (missing):** issues not had, and `status not in ('Archived', 'Ignored')`.
  - **Status shown:** Mylar's status, except `Downloaded` with no file, which shows `Missing file` (ruling 1).
  - **Wanted mode:** includes `Wanted` and `Missing file`.
  - **`list_series` counts** follow the same rules. A dead end (Task 6) still counts as wanted; only the search skips it.
  - **Before the first index pass:** exactly phase 1's answers (ruling 3). All phase 1 parity tests keep passing unchanged.

- [ ] **Step 1: Write the failing tests.** In `TestCatalogueParity`'s setup, nothing is indexed, so the existing tests are the "before" proof. New class `TestHaveFromDisk`:

```python
def test_file_on_disk_means_have(self):      # replace_files with a matched row for a2 -> a2 not in missing_issues
def test_downloaded_without_file_is_missing_file(self):
    # index pass with no file for a1 (Mylar: Downloaded) -> a1 in missing ("all" and "wanted") with status "Missing file"
def test_variant_file_doesnt_count(self):    # only a variant row for a2 -> a2 still missing
def test_archived_still_excluded(self):      # a5 (Archived, no file) stays out of missing
def test_list_series_counts_from_disk(self): # counts follow the same rules
```

- [ ] **Step 2: Run them and see them fail.**
- [ ] **Step 3: Implement.** Branch in `_candidates`/`_missing` on `indexed_at()`. Use `not exists (select 1 from files f where f.comic_id = issues.comic_id and f.issue_id = issues.issue_id and f.annual = issues.annual and f.variant is null)`.
- [ ] **Step 4: Run them and see them pass, then run the full suite.**
- [ ] **Step 5: Commit** with the message `feat: have and Wanted come from the files on disk`.

---

### Task 6: Dead ends

**Files:**
- Modify: `search_job.py` (CRLF), `catalogue.py`
- Test: `tests/test_search_job.py` (CRLF), `tests/test_catalogue.py`

**Interfaces:**
- Produces:
  - **`JobRunner(..., on_searched=None)`:** when a job ends `done` (not cancelled or errored), it calls `on_searched(comic_id, outcomes)` once. `outcomes` is `[(issue_id, annual: bool, found: bool)]`, with one entry for every slot whose `query` is not None.
  - **`Catalogue.record_searches(comic_id, outcomes, now)`:** stores one `searches` row per outcome, with `annual` as 0/1 and `found` as 0/1.
  - **Dead end:** `Catalogue.missing_issues` sets `status = "Dead end"` and adds `retry_after` (epoch seconds) for an issue whose two latest searches both have `found = 0` and whose latest is less than 14 days before `now`. `missing_issues` takes `now=None` and uses `time.time()` when None. An issue with any later `found = 1` isn't a dead end.
  - **In the server**, `POST /api/series/<id>/search` with no `issue_ids` drops issues with status `Dead end`. With `issue_ids`, they're kept. That's done in Task 7.

- [ ] **Step 1: Write the failing tests.**
  - `test_search_job`:
    - `test_on_searched_reports_outcomes`: a job with one issue found and one not reports `[(a2, False, True), (a3, False, False)]`.
    - `test_cancelled_job_reports_nothing`.
  - `test_catalogue`:
    - `test_two_empty_searches_make_a_dead_end`
    - `test_one_empty_search_isnt`
    - `test_dead_end_expires_after_14_days`
    - `test_a_find_clears_it`
- [ ] **Step 2: Run them and see them fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run them and see them pass, then run the full suite.**
- [ ] **Step 5: Commit** with the message `feat: issues searched twice with no match become dead ends for 14 days`.

---

### Task 7: Wire it in

**Files:**
- Modify: `server.py`, `library.py` (delete `LibraryScan` and its JSON cache code; keep page measuring), `static/index.html` (status text only)
- Test: `tests/test_server.py`, `tests/test_library.py` (drop the `LibraryScan` tests whose behaviour moved to `tests/test_library_index.py`; the page-measuring tests stay)

**Interfaces:**
- **`main()`:**
  - builds `LibraryIndex(cat, cfg.library_roots, json_cache=HERE/data/library-cache.json)`
  - passes `on_searched=lambda cid, out: cat.record_searches(cid, out, time.time())` to `JobRunner`
  - keeps `on_upgrade=index.note`
  - starts the index
- **New endpoints** (read-only, apart from assign):
  - `GET /api/library` → `index.status()`
  - `GET /api/library/unmatched` → `{"files": [...]}`
  - `GET /api/library/duplicates` → `{"issues": [...]}`
  - `GET /api/library/variants?comic_id=` → `{"files": [...]}`
  - `POST /api/library/assign {path, comic_id, issue_id, annual}` → `{"ok": true}`. It's 400 when the path isn't in the index, or the issue isn't in that series.
- **Search:** without `issue_ids`, dead ends are dropped (Task 6). If that leaves nothing, the 400 reads `All of this series' missing issues are dead ends — tick them to search anyway`.
- **The page:** a `Dead end` issue shows `Dead end · retry after 5 Jan`, built from `retry_after`. `Missing file` needs no change, because the status text is already shown.

- [ ] **Step 1: Write the failing tests.** `test_server` uses a `FakeIndex` that offers `status`, `scans`, `unmatched`, `duplicates`, `variants` and `assign`:
  - `test_library_lists`
  - `test_assign_validates`
  - `test_search_skips_dead_ends`
  - `test_search_all_dead_ends_400`
  - `test_ticked_dead_end_is_searched`
- [ ] **Step 2: Run them and see them fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run the full suite.**
- [ ] **Step 5: Commit** with the message `feat: library index replaces the page-size check; library lists in the API`.

---

### Task 8: Live check

**Files:** none committed. Scratch scripts go in the session scratchpad.

- [ ] **Step 1: Index the real library into a temp copy of `app.db`.** Expected, within a few percent of the probe:
  - 26,343 files
  - about 24,250 matched, counting those Mylar's filenames rescue
  - about 2,050 unmatched for "folder isn't a series"
  - fewer than 60 for other reasons
  - about 198 duplicates

  Time the pass, measuring as little as possible thanks to the imported JSON cache.
- [ ] **Step 2: Compare "have" with Mylar.** Expected: the differences are the 868 `Missing file` issues plus the 38 files on disk that Mylar doesn't record (now had). List any other difference with its first ten examples.
- [ ] **Step 3: Restart the finder** (check `/api/activity` for a running search first, and ask Frank if one is running). Then check:
  - `/api/library` counts
  - the Wanted page now lists the `Missing file` issues
  - Upgrade mode lists about the same number of scans as before (11,450 measured scans in phase 1's check, fewer once duplicates and variants are left out)
- [ ] **Step 4: Report to Frank:**
  - the counts
  - the `Missing file` series with the most issues
  - the top unmatched folders (for the Add series page in phase 3)
