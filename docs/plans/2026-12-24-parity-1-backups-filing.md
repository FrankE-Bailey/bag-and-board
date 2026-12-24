# Parity 1: groundwork, backups, CBZ and ComicInfo — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans (chosen: Native) to implement this
> plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Back up the app database daily, and make every filed comic a verified CBZ with a full ComicVine
ComicInfo.xml — plus a library tool that converts and tags what's already there, undoably.

**Architecture:** New focused modules (`backups.py`, `convert.py`, `comicinfo.py`, `tools.py`) wired into the
existing Filer, Journal, ComicVine client, CatalogueRefresh and server. The Journal gains two undoable operations
(`created`, `retag`); the ComicVine client gains per-priority budget floors.

**Tech Stack:** Python 3.10 standard library (sqlite3, zipfile, xml.etree, threading); vanilla JS modules with
`el()`; unittest + node --test.

**Spec:** `docs/specs/2026-12-24-mylar-parity-core-design.md` (revision 3, adf3609) — sections 0a, 0b, 1, 2.

**Approved** by the Opus adjudicator standing in for Frank, with P1–P6 and S1–S5 applied.

## Global Constraints

- Standard library only. Pages build DOM with `el()`; `grep -rc innerHTML static/js` sums to 0.
- Everything that changes the library goes through the journal and can be undone from Filing history.
- Converted originals go to `<library root>\.bagboard-originals\<batch id>\`, never the Windows Recycle Bin;
  originals older than `originals_keep_days` (default 30) go to the Recycle Bin.
- Free-space floor `min_free_gb` default 20; settings live in `meta` via `settings_get`/`settings_set`.
- ComicVine floors: user 0, filing 10, releases 30, refresh 40, import 60, bulk 80 calls left this hour.
- Notes field exactly `Tagged by Bag & Board on <YYYY-MM-DD> [CVDB<issue_id>]`.
- Backups: `app-YYYY-MM-DD-HHMM.db`, keep newest 7 daily + newest of each of last 4 ISO weeks; daily after 03:00
  local, and at startup if newest is > 24 h old.
- Secrets never in logs, errors or the activity pane. New library features act only at switchover position 3.
- Line endings: keep each file's own (CRLF files listed in the repo notes: downloads.py, mylar_api.py, mylar_db.py,
  airdcpp.py, search_job.py, tests/fakes.py, tests/test_downloads.py, tests/test_search_job.py,
  tests/test_matcher.py, tests/test_mylar_api.py, tests/test_mylar_db.py).
- Tests: `PYTHONUTF8=1 python -m unittest discover -s tests` (≈10 min, run in background) and
  `node --test tests/js/*.test.mjs`.

## Review Focus

1. A CBR whose RAR is password-protected, multi-volume or truncated → conversion fails cleanly, the CBR is filed
   as it is, nothing half-written is left (Task 4 test `test_bad_rar_leaves_original`).
2. Disk full or an exception midway through writing the CBZ → temp file removed, original untouched (Task 4
   `test_write_failure_cleans_up`).
3. A library file locked by another program during the library tool → that file skipped with a message, batch
   continues, journal only lists what changed (Task 7 `test_locked_file_skipped`).
4. Non-ASCII text from ComicVine (é, ü, Japanese, `&`, `<`) → valid UTF-8 XML that `filing._info` reads back
   (Task 5 `test_non_ascii_and_markup`).
5. A ".cbz" that is really a RAR (common from Usenet) → sniffed, renamed .cbr, then converted, not held as
   "can't be opened" (Task 6 `test_misnamed_rar_is_converted`).

---

### Task 1: ComicVine budget priorities (spec 0a)

**Files:** Modify `comicvine.py`, `catalogue.py` (CatalogueRefresh `_cv_pass`, `_trades_pass`, `_collect`),
`trades.py` (`add_from_cv`, `lookup` callers pass priority). Test `tests/test_comicvine.py`.

**Interfaces — Produces:**
- `comicvine.FLOORS = {"user": 0, "filing": 10, "releases": 30, "refresh": 40, "import": 60, "bulk": 80}`
- `ComicVine.remaining() -> int` (per_hour minus requests in the last 3600 s).
- `search_volumes(name, limit=20, priority="user")`, `volume(id, priority="user")`,
  `volume_issues(id, priority="user")` — and every later CV method — take `priority`; `_get(path, params,
  priority="user")` raises `ComicVineBusy("ComicVine budget kept for other work (<n> left)")` when
  `remaining() <= FLOORS[priority]` and priority != "user" (user only stops at 0, as today).

- [ ] **Step 1: Failing tests** `TestBudget` (fake clock and fetch, per_hour=100): after 15 requests
  `remaining() == 85`; after 21, `remaining() == 79`, `volume("1", priority="bulk")` raises ComicVineBusy and
  `volume("1", priority="refresh")` succeeds; with 99 sent, `priority="user"` still succeeds; an unknown priority
  raises `ValueError`.
- [ ] **Step 2: Run** `python -m unittest tests.test_comicvine.TestBudget` → FAIL (no `remaining`).
- [ ] **Step 3: Implement**; CatalogueRefresh passes `priority="refresh"` for its CV calls, `_collect`'s
  `add_from_cv` passes it through (`add_from_cv(..., priority="user")` new kwarg forwarded to `cv.volume` and
  `cv.volume_issues`).
- [ ] **Step 4: Run** `tests.test_comicvine tests.test_catalogue tests.test_trades` → PASS.
- [ ] **Step 5: Commit** `feat: ComicVine budget priorities`.

### Task 2: Journal kinds and undoable create/retag (spec 0b)

**Files:** Modify `journal.py`, `static/js/filing.js` (`describeBatch`). Test `tests/test_journal.py`,
`tests/js/filing.test.mjs`.

**Interfaces — Produces:**
- `KINDS` gains `"convert", "tag", "import"`.
- `Journal.created(batch, path, park_dir)` — records op `created` (src=path, dst=park_dir). Undo moves `path`
  into `park_dir` (made if needed, `safe_move`, name kept; on clash suffix ` (2)`); a missing file → problem
  "<path> is no longer there; left as it is".
- Migration 9 (shared with Task 5, which adds its tables to the same migration) adds `create table journal_blobs
  (entry_id integer primary key, data blob not null)` [P3].
- `Journal.retag(batch, path, previous: bytes | None)` — op `retag`, src=path, dst=`"none"` or `"blob"`; when
  there are previous bytes they are zlib-compressed into `journal_blobs` keyed by the entry id. `batches()` never
  reads `journal_blobs`. Undo reads the blob and calls `self._write_info(path, previous)` (constructor kwarg `write_info=None`, a callable
  `(zip_path, bytes|None) -> None`, wired to `comicinfo.restore`); if the file is gone → problem
  "<path> was renamed, converted or removed since; its old ComicInfo.xml wasn't put back".
- `Journal.entries(batch_id) -> list[dict(op, src, dst)]` for one batch; `Filer.undo` uses it instead of
  `batches(10**6)` [P3].
- `describeBatch` renders kinds convert/tag/import with the batch title as given ("Converted 12 files in …").

- [ ] **Step 1: Failing tests** `TestCreatedAndRetag`: batch("convert") accepted; created+undo moves the file to
  park; retag+undo calls write_info with the original bytes (and with None for `""`); missing file → problem text
  above; `test_batches_hold_no_blobs` (a retag with 50 KB previous bytes: `batches()` JSON is under 2 KB and has
  no blob); `Journal.entries` returns only that batch. Node: `describeBatch({kind:"convert", title:"Converted 2 files in X"})` contains that title.
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `tests.test_journal`, node tests → PASS.
- [ ] **Step 5: Commit** `feat: journal convert/tag/import kinds, undoable created and retag`.

### Task 3: Backups (spec 1)

**Files:** Create `backups.py`; modify `server.py` (start thread, routes), `static/js/views/settings.js`
(Backups block in Library section), `README.md` (restore + privacy note). Test `tests/test_backups.py`.

**Interfaces — Produces:**
- `backups.backup_now(db_path, folder, now: datetime) -> dict{path, size, at}`; raises `BackupError` (copy
  deleted) when `pragma integrity_check` isn't `ok`.
- `backups.prune(folder, now) -> list[str]` deleted paths (keep newest 7 by day + newest per ISO week for the
  last 4 weeks; only files matching `app-\d{4}-\d{2}-\d{2}-\d{4}\.db`).
- `backups.Scheduler(db_path, folder_fn, feed, clock=datetime.now, sleep=time.sleep)` with `due(now, newest) ->
  bool` (newest None or older than 24 h, or now ≥ today 03:00 and newest < today 03:00), `run_once()`, `start()`.
- `GET /api/backups` → `{folder, newest: {at, size} | null, kept: n}`; `POST /api/backups` → runs one now.
  Setting `backup_dir` (default `<dir of app.db>/backups`) saved through `/api/settings`.

- [ ] **Step 1: Failing tests**: backup of a temp db with rows has the rows; integrity failure (monkeypatched
  check) deletes the copy and raises; prune with 20 fixture names over 6 weeks keeps exactly the expected set;
  `due` truth table (no backup; 23 h old before 03:00; 23 h old after 03:00 with newest from yesterday 05:00;
  newest today 03:30).
- [ ] **Step 2: Run** `tests.test_backups` → FAIL.
- [ ] **Step 3: Implement**; the scheduler thread checks `due` every 10 minutes; each result goes to the
  activity pane (`backup`, info/error).
- [ ] **Step 4: Run** `tests.test_backups tests.test_server` → PASS.
- [ ] **Step 5: Commit** `feat: daily app database backups`.

### Task 4: Sniffing and CBR→CBZ (spec 2a step 1, 2b `to_cbz`)

**Files:** Create `convert.py`. Test `tests/test_convert.py`.

**Interfaces — Produces:**
- `convert.sniff(path) -> "zip" | "rar" | None` from the first bytes (`PK\x03\x04`, `Rar!\x1a\x07`).
- `convert.fix_extension(path) -> str` renames `.cbz`↔`.cbr` to match the sniff (no clash: if the target name
  exists, keep the name and return it unchanged); returns the current path.
- `convert.to_cbz(path, workdir, unrar=library.UNRAR, run=subprocess.run) -> str` (new path beside the source,
  source untouched) or raises `ConvertError(reason)`. A zip-named `.cbr` is just renamed by `fix_extension`
  before this is called. Extract with `[unrar, "x", "-p-", "-inul", "-y", path, tmp + os.sep]` into
  `tempfile.mkdtemp(dir=workdir)`; collect files in unrar's listing order (`library` listing helper
  `filing._listing`), skip folders; zero pages → ConvertError("holds no pages"); write `<stem>.cbz.partial`
  with `ZIP_STORED`, arcnames relative and `/`-separated; verify `testzip() is None` and page count equal;
  `os.replace` to `<stem>.cbz`; always remove temp dir and partial on failure. A `.cbz` already at the
  target → ConvertError("<name>.cbz already exists").

- [ ] **Step 1: Failing tests** (stub `run` that writes fixture pages into the dest dir and returns rc 0, and a
  listing stub): `test_sniff` (zip bytes, rar bytes, junk), `test_fix_extension_both_ways`,
  `test_converts_pages_in_order` (3 pages + ComicInfo.xml → zip names in that order, ZIP_STORED),
  `test_bad_rar_leaves_original` (run rc 3 → ConvertError, source unchanged, no .cbz, no partial, temp dir gone),
  `test_no_pages`, `test_write_failure_cleans_up` (patch `zipfile.ZipFile.write` to raise OSError(28) on 2nd
  page → ConvertError, no partial), `test_existing_cbz_refused`.
- [ ] **Step 2: Run** `tests.test_convert` → FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** `feat: CBR to CBZ conversion with verification`.

### Task 5: ComicInfo.xml and ComicVine issue details (spec 2c)

**Files:** Create `comicinfo.py`; modify `comicvine.py` (`issue`), `store.py` (migration 9),
`catalogue.py` (cache + tag_later accessors). Test `tests/test_comicinfo.py`, `tests/test_comicvine.py`.

**Interfaces — Produces:**
- Migration 9 (also holds Task 2's `journal_blobs`; Task 2 creates the migration, Task 5 appends to it before
  either ships): `create table cv_issue_details (issue_id text primary key, json text not null, fetched_at real
  not null); create table tag_later (comic_id text, issue_id text, annual integer, path text, at real,
  primary key (comic_id, issue_id, annual));`
- `ComicVine.ISSUE_FIELDS = "id,name,issue_number,description,cover_date,store_date,person_credits,
  character_credits,team_credits,location_credits,story_arc_credits,site_detail_url,volume"`;
  `ComicVine.issue(issue_id, priority="filing") -> dict` (the raw `results` dict).
- `Catalogue.cv_issue_cached(issue_id) -> dict|None`, `Catalogue.cache_cv_issue(issue_id, d)`,
  `Catalogue.tag_later_add(comic_id, issue_id, annual, path)`, `tag_later_take(limit) -> list[dict]`,
  `tag_later_done(comic_id, issue_id, annual)`; `Catalogue.series_count(comic_id) -> int` (issues, non-annual).
- `comicinfo.build(info: dict, cv: dict|None, count: int|None, page_count: int, fmt: str, today: date,
  issue_id: str) -> bytes` — `info` is `Catalogue.filing_info`; with `cv` None only the basics (Series, Number,
  Count, Volume, Year/Month/Day, Publisher, PageCount, LanguageISO, Format, Notes). Role mapping: writer→Writer,
  penciler/penciller/artist→Penciller, inker→Inker, colorist→Colorist, letterer→Letterer, cover→CoverArtist,
  editor→Editor (comma-joined, de-duplicated, ComicVine order). Format: trade→"TPB", hc→"Hardcover",
  gn→"Graphic Novel", oneshot→"One-Shot", issues→omitted. Summary: description with tags stripped,
  `html.unescape`d, whitespace collapsed.
- `comicinfo.read(zip_path) -> bytes|None`, `comicinfo.write(zip_path, xml: bytes) -> None` (rewrite via
  `<path>.partial`, verify, `os.replace`), `comicinfo.restore(zip_path, previous: bytes|None)` (write or remove).
- `comicinfo.ours(xml: bytes) -> bool` — Notes contains `[CVDB`.

- [ ] **Step 1: Failing tests**: `test_full_fields` (fixture CV dict → exact element texts incl. Notes
  `Tagged by Bag & Board on 2026-12-24 [CVDB702390]`), `test_basics_without_cv`, `test_trade_format`,
  `test_non_ascii_and_markup` (name "Élan & <Co>", Japanese summary → parses, and `filing._info` reads Series),
  `test_write_replaces_existing_and_keeps_pages`, `test_restore_none_removes`, `test_issue_fields_requested`
  (fake fetch sees ISSUE_FIELDS), migration 9 tables exist.
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `tests.test_comicinfo tests.test_comicvine tests.test_store` → PASS.
- [ ] **Step 5: Commit** `feat: full ComicInfo.xml from ComicVine`.

### Task 6: Filing order — sniff, check, convert, tag, place (spec 2a, 2c at filing)

**Files:** Modify `filing.py` (`Filer.__init__`, `file`, `_one`), `downloads.py` (prefetch hook on queue),
`server.py` (wiring, settings `convert_cbr`, `write_comicinfo`). Test `tests/test_filing.py`,
`tests/test_downloads.py`.

**Interfaces — Consumes:** Task 4 `sniff/fix_extension/to_cbz`, Task 5 `build/write/read`, Task 1 priorities.
**Produces:**
- `comicinfo.Tagger(cat, cv, clock)` with `prefetch(issue_id)` (background single worker thread; fetch at
  `priority="filing"` unless cached; failures logged quietly) and `xml(info, comic_id, issue_id, annual,
  page_count, fmt) -> (bytes, full: bool)` using only the cache.
- `Filer(..., convert=lambda: True, tag=lambda: True, tagger=None)`. Conversion and tagging happen only when
  `position() >= 3` [P6]. In `file()`, after `unpack`, each comic path goes through `fix_extension` first.
- New order in `_one` [P1][P2]: check → confirm → `decide()` (unchanged: "not better" bins the download without
  converting) → the existing-target `filecmp` test against the **as-downloaded** file (identical → binned, as
  today) → convert (if `.cbr`, `convert()` and position 3): `to_cbz` in staging; ConvertError → say "kept as CBR:
  <why>" and go on with the CBR; success → the CBR is deleted from staging (it never reached the library) → tag
  (if `.cbz`, `tag()`, tagger, position 3): `write` the xml → **recompute** `name`, extension, `size` and
  `library_index.describe()` from the converted/tagged file → render the target name and place as today; after
  placing, if the tag wasn't `full` or the write failed, `cat.tag_later_add(..., path=target)`.
- Files found in staging after a restart (`_orphans`) were never prefetched: they get basic tags and a
  `tag_later` entry; that is expected [S4].
- `DownloadManager(..., on_queued=None)`: called with `(issue_id)` after a successful `queue`.

- [ ] **Step 1: Failing tests** (FilerCase with a fake tagger and stub converter injected via module attrs):
  `test_cbr_is_filed_as_cbz_and_tagged` (library gets `.cbz` with our ComicInfo, staging empty),
  `test_conversion_failure_files_cbr` (outcome filed, message contains "kept as CBR"),
  `test_misnamed_rar_is_converted` (`x.cbz` with RAR magic → converted, not held),
  `test_basics_tag_goes_to_tag_later`, `test_filed_name_and_size_are_the_cbz` (library file ends `.cbz`;
  `lib.note` got the CBZ's size) [P1], `test_redownload_of_filed_issue_is_binned` (same CBR filed twice → second
  binned, not held) [P2], `test_position_2_files_untouched` (no conversion, no tag) [P6],
  `test_orphan_gets_basics_and_tag_later` [S4], `test_switches_off` (convert/tag False → CBR filed untouched, no
  ComicInfo written), downloads: `on_queued` called with the issue id once.
- [ ] **Step 2: Run** `tests.test_filing tests.test_downloads` → FAIL.
- [ ] **Step 3: Implement**; server wires `Tagger(cat, cv)`, `on_queued=tagger.prefetch`, the two settings
  (defaults True) in `/api/settings` GET/POST and Settings → Naming section as two checkboxes
  "Convert CBR to CBZ when filing", "Write ComicInfo.xml when filing".
- [ ] **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** `feat: filing converts to CBZ and writes ComicInfo.xml`.

### Task 7: Library tools — convert, tag, tag_later, originals tidy (spec 2b library tool, 2c)

**Files:** Create `tools.py`; modify `catalogue.py` (CatalogueRefresh runs the tag_later pass), `server.py`
(routes, thread). Test `tests/test_tools.py`.

**Interfaces — Consumes:** Tasks 2, 4, 5, 6. **Produces:**
- `tools.ORIGINALS = ".bagboard-originals"`.
- `tools.LibraryTools(cat, lib, journal, tagger, cv, roots, feed, recycle, free_bytes=shutil.disk_usage,
  clock=time.time, settings=cat.settings_get)` with:
  - `summary() -> {"convert": [{comic_id, series, count}], "tag": [{comic_id, series, count}], "estimate_hours":
    float, "running": {kind, done, total} | null}` — from the library index's file rows (`.cbr` files; `.cbz`
    without our tag, checked lazily by `comicinfo.ours` only for the listed series, cached per file key+mtime);
    estimate = untagged files / max(1, per_hour - FLOORS["bulk"]).
  - `start(kind: "convert"|"tag", comic_id: str|None, limit: int=50) -> bool` (False if one is running);
    runs in a thread, one file at a time.
  - Every per-file step runs holding `filer.lock` (passed in as `lock`), released between files [P4]; the tools
    act only at position 3, and `tag_later_pass`/`tidy_originals` are no-ops below it [P6].
  - convert run: batch `convert` titled "Converted <n> files in <series>" (or "in <k> series"); per file: free
    space on that drive < `min_free_gb` → stop, say "stopped: less than N GB free on Q:"; `.cbz` of the same
    stem exists → skip. Order [P5]: `to_cbz` writes **beside the source** (its documented interface; the
    `.partial` name until verified) → `os.replace` into place → `journal.created(new_cbz, park)` at once →
    `journal.move(original → <root>\.bagboard-originals\<batch>\<relative path>)`; if that path would reach
    `filing.MAX_PATH`, use `<batch>\<n>-<basename>` (the journal records the real original path) [S1]. If moving
    the original fails (locked by a reader), the new CBZ is moved to the park folder (journalled) and the file is
    listed as skipped [S3]. On start the tool deletes leftover `*.cbz.partial` files it finds in the series it
    works on. Tell the index after each file and after an undo (`lib.note` with new size/mtime; `lib.wake()`)
    [S2]. Errors per file are listed and the batch continues.
  - tag run: batch `tag`; per file: previous = `comicinfo.read`; CV details at `priority="bulk"` (cache first);
    `ComicVineBusy` → stop quietly, say "paused: ComicVine budget"; `write`; `journal.retag(batch, path,
    previous)`; `lib.note` with the new size/mtime [S2].
  - `tag_later_pass(limit=20)` — same as tag for `tag_later` rows, called by CatalogueRefresh after its passes.
  - `tidy_originals(now)` — folders under each root's `.bagboard-originals` older than `originals_keep_days` go
    to the Recycle Bin; daily, from the same thread as backups' scheduler tick.
- Routes: `GET /api/tools` → summary; `POST /api/tools/convert {comic_id|null, limit}`, `POST /api/tools/tag
  {…}` → `{started: bool}`; position < 3 → 409 "Needs switchover position 3".

- [ ] **Step 1: Failing tests**: `test_convert_batch_and_undo` (2 CBRs → 2 CBZs, originals in
  `.bagboard-originals/<batch>/…`, undo restores CBRs and parks CBZs), `test_existing_cbz_skipped`,
  `test_low_space_stops` (free_bytes stub below floor → nothing converted, message), `test_locked_file_skipped`
  (the move of one original raises PermissionError after its CBZ was made → that CBZ parked, the CBR untouched,
  the other file converted) [S3],
  `test_tag_batch_and_undo` (previous ComicInfo restored), `test_tag_stops_on_budget`, `test_tag_later_pass`,
  `test_tidy_originals_age`, `test_summary_estimate`, `test_waits_for_filer_lock` (lock held by the test → no
  file changes until released) [P4], `test_crash_after_cbz_before_move_undoes_cleanly` (move of original raises
  after the CBZ is in place → undo leaves only the CBR) [P5], `test_long_original_path_flattened` [S1],
  `test_position_2_noop` [P6], `test_index_skips_originals` (a file under
  `.bagboard-originals` never appears in index rows — the existing dot-folder rule; pin it).
- [ ] **Step 2: Run** `tests.test_tools` → FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `tests.test_tools tests.test_catalogue tests.test_server` → PASS.
- [ ] **Step 5: Commit** `feat: Convert & tag library tools with originals folder`.

### Task 8: Pages — Convert & tag, backups, settings

**Files:** Modify `static/js/route.js` (VIEWS + "convert"), `static/js/main.js` (NAV `["convert", "Convert & tag"]`
after Rename files), `static/js/views/work.js` (convert view), `static/js/views/settings.js` (Backups block,
`originals_keep_days`, `min_free_gb`, the two filing switches), new pure helper in `static/js/filing.js`:
`estimateText(hours) -> string` ("about 40 min", "about 6 h", "about 3 days"). Test `tests/js/filing.test.mjs`,
`tests/js/route.test.mjs`.

- [ ] **Step 1: Failing node tests**: `estimateText(0.6) === "about 40 min"`, `(6.2) === "about 6 h"`,
  `(70) === "about 3 days"`; `parse("#/convert").view === "convert"`.
- [ ] **Step 2: Run** node tests → FAIL.
- [ ] **Step 3: Implement**: the convert view lists both tables (series, count, Convert / Tag buttons, "next 50"
  buttons), the estimate, the running job's progress (poll `/api/tools` every 3 s while running), and a note
  that originals are kept N days in `.bagboard-originals`. Settings shows Backups (folder input, newest backup,
  kept count, Back up now) and the new numbers with the existing save pattern.
- [ ] **Step 4: Run** node tests → PASS; `grep -rc innerHTML static/js` sums to 0.
- [ ] **Step 5: Commit** `feat: Convert & tag page; backup and filing settings`.

### Task 9: Full suite and dev-server check

- [ ] **Step 1:** Full Python suite (background) and node tests → all pass.
- [ ] **Step 2:** Dev server (launcher `T:\AI\tmp\claude\s\001094334209\scratchpad\launch\dev_trades.py` pointed
  at the main checkout, scratch staging/library/bin, logins stripped): Back up now creates a file in the scratch
  backup folder; a scratch CBR in staging files as CBZ with ComicInfo (basics, no CV key in dev); Convert & tag
  converts a scratch-library CBR and Filing history undo restores it; a misnamed-RAR `.cbz` files as a CBZ; a tag
  batch on scratch files is undone and the old ComicInfo.xml comes back [S5].
- [ ] **Step 3:** Ledger the results; commit any fixes RED→GREEN.
