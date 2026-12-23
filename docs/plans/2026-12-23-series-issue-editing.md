# Series and Issue Editing Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** At switchover position 3 Frank can mark issues Wanted or Skipped (one at a time or in bulk), pause a series, skip a series' annuals and correct its name, start year, publisher and folder, with every edit undoable; and Wanted means the same thing at every position.

**Architecture:**
- **`catalogue.py`** owns the meaning of Wanted (one mapping from Mylar's statuses, plus pause and skip annuals) and the row-level edits, each of which returns the old values so they can be journalled and reverted.
- **`journal.py`** gains an `edit` batch kind whose entries hold JSON (what changed, old value, new value); undo hands them to a revert callback, the catalogue's.
- **`editing.py`** (new) is the one place edits happen: it checks the position, validates, writes through the catalogue, journals one batch per action, sets the "catalogue edited" mark and wakes the library index after a folder change.
- **`server.py`** adds two edit routes, the switchover lock and the series details the pages need; **`static/js`** adds the controls.

**Tech Stack:** Python 3.10 standard library; browser ES modules; Node `node --test`.

**Spec:** `docs/specs/2026-12-23-series-issue-editing-design.md` (all sections), building on `docs/specs/2026-12-22-standalone-app-design.md` section 2.

## Global Constraints

- Standard-library Python only. No npm packages.
- `mylar.db` is never written. Edits change `data/app.db` only.
- Editing works **at switchover position 3 only**. At positions 1 and 2 every edit route answers 409 "Editing opens at position 3", and the pages show the controls greyed out with that text.
- After the first edit, positions 1 and 2 are closed: `POST /api/settings {"switchover": 1|2}` answers 409 "Your edits would be overwritten by Mylar's".
- Two issue states: Wanted and Skipped. Mylar's **Wanted** and **Snatched** read as Wanted; **Skipped**, **Ignored** and **Archived** read as Skipped. Downloaded with no file stays "Missing file", which is wanted, as now.
- Every edit route sits behind the existing local-only, JSON-only guard (`_foreign`); add nothing that bypasses it.
- Page text is set with `textContent` only. `grep -rc innerHTML static/js` stays 0.
- **Line endings:** these files are CRLF and must stay CRLF (edit byte-safely): `downloads.py`, `mylar_api.py`, `mylar_db.py`, `airdcpp.py`, `search_job.py`, `tests/fakes.py`, `tests/test_downloads.py`, `tests/test_search_job.py`, `tests/test_matcher.py`, `tests/test_mylar_api.py`, `tests/test_mylar_db.py`. Everything else, and every new file, is LF.
- Commit messages end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- **Tests:**
  - Python, whole suite: `PYTHONUTF8=1 /d/Programs/Python310/python.exe -m unittest discover -s tests`. It takes 7 to 14 minutes; "ValueError: bad JSON" noise is expected.
  - Page: `node --test "tests/js/*.test.mjs"`

## Rulings made while planning (spec details settled against the code)

1. **Pause uses the existing `series.status = 'Paused'`**, Mylar's own value, rather than a new `paused` column. `due_for_refresh` already skips Paused series, so ComicVine isn't asked about them. `add_cv_issues` still inserts new issues of a Paused series as Skipped, for a refresh that races a pause. Cost if wrong: one column swap.
2. **No `edited` column.** Nothing rewrites a series' name, year, publisher or folder at position 3: the Mylar sync is off and locked out, and the ComicVine refresh only touches issues and refresh times. Task 1 pins that with a test. Cost if wrong: a later feature that refreshes series details from ComicVine must add the column.
3. **Renaming a series also renames `issues.series_name` for its main-run issues** (annual = 0), because filing names files from that column. Annuals keep their own names ("Batman Annual"). Cost if wrong: annual names stay stale until edited by hand.
4. **The Wanted page's "all" mode is unchanged.** It still lists every issue with no file, Skipped included, as Frank's explicit "show everything missing". Wanted mode, and everything automatic, follows the new meaning. Cost if wrong: one filter.
5. **A folder already used by another series is refused** (409 naming that series), so the library index never has two series claiming one folder. Cost if wrong: Frank can't deliberately share a folder.
6. **Skip on the Wanted page goes on each issue row of the open series** (the rows a search lists), not on series rows. Cost if wrong: a button moves.

## Review Focus

1. A ComicVine refresh adding issues to a series while it's being paused: the new issues arrive Skipped. Pinned in Task 1 (`test_new_issues_of_a_paused_series_arrive_skipped`).
2. Undoing a bulk skip after ComicVine has added new issues to that series: only the journalled rows go back; the new ones are untouched. Pinned in Task 2 (`test_revert_touches_only_journalled_rows`).
3. A folder edit to a folder another series already uses: refused, nothing changes. Pinned in Task 3 (`test_folder_used_by_another_series_refused`).
4. Pausing a series with a download in the queue: the download still files, because filing never asks whether an issue is wanted. Pinned in Task 1 (`test_filing_info_ignores_pause_and_skip`).
5. A series whose only missing issues are annuals, with Skip annuals on: it leaves the Wanted list. Pinned in Task 1 (`test_skip_annuals_only_series_leaves_wanted`).

---

### Task 1: What Wanted means

**Files:**
- Modify: `store.py` (append migration 6), `catalogue.py`
- Test: `tests/test_catalogue.py`

**Interfaces:**
- Produces:
  - migration 6: `alter table series add column skip_annuals integer not null default 0`
  - `catalogue.WANTED = ("Wanted", "Snatched", MISSING_FILE)`, `catalogue.PAUSED = "Paused"`
  - `catalogue.wanted_state(status: str | None) -> str`: `"Wanted"` for Wanted, Snatched or Missing file, else `"Skipped"`
  - `Catalogue.series_detail(comic_id: str) -> dict | None`: `{comic_id, name, year, publisher, location, paused: bool, skip_annuals: bool}`
  - `_missing(..., mode="wanted")` leaves out every issue of a Paused series and the annuals of a `skip_annuals` series
  - `gallery()` issue `status` for an issue with no file and out already: `"Wanted"`, `"Missing file"`, `"Dead end"` or `"Skipped"` (annuals of a `skip_annuals` series are `"Skipped"`)
  - `shelf()` rows gain `paused: bool` and `skip_annuals: bool`

- [ ] **Step 1: Write the failing tests** in a new `class TestWantedMeaning(CatalogueCase)`. Use `self.cat._read(lambda c: c.execute(...))` to set statuses directly.

```python
def test_mylar_statuses_map_to_two_states(self):
    self.assertEqual([catalogue.wanted_state(s) for s in ("Wanted", "Snatched", "Missing file", "Skipped", "Ignored",
                      "Archived", None)], ["Wanted", "Wanted", "Wanted", "Skipped", "Skipped", "Skipped", "Skipped"])

def test_snatched_with_no_file_is_wanted(self):
    # set one missing issue of series A to Snatched: it appears in missing_issues("A", "wanted", ...)
    # and list_series("wanted", ...) counts it; gallery shows it as "Wanted"

def test_skipped_ignored_archived_leave_wanted(self):
    # an issue set to each of Skipped / Ignored / Archived with no file: absent from mode "wanted",
    # present in mode "all", gallery status "Skipped"

def test_paused_series_leaves_wanted(self):
    # series A status 'Paused': missing_issues("A", "wanted") == [], list_series("wanted") has no A,
    # mode "all" still lists A's missing issues; shelf row for A has paused True and wanted 0

def test_skip_annuals_only_series_leaves_wanted(self):
    # a series whose only wanted issues are annuals, skip_annuals = 1, annuals_on True:
    # not in list_series("wanted", True, TODAY); its annuals show "Skipped" in gallery; main-run issues unaffected

def test_new_issues_of_a_paused_series_arrive_skipped(self):
    # add_cv_issues on a Paused series inserts with status 'Skipped'; on an Active one, 'Wanted'

def test_cv_refresh_never_changes_series_details(self):
    # name/year/publisher/location identical before and after add_cv_issues and cv_failed

def test_filing_info_ignores_pause_and_skip(self):
    # filing_info for a Skipped issue of a Paused series returns the same dict as before pausing

def test_series_detail(self):
    self.assertEqual(set(self.cat.series_detail("A")),
                     {"comic_id", "name", "year", "publisher", "location", "paused", "skip_annuals"})
    self.assertIsNone(self.cat.series_detail("nope"))
```

- [ ] **Step 2: Run them to verify they fail**

Run: `PYTHONUTF8=1 /d/Programs/Python310/python.exe -m unittest tests.test_catalogue.TestWantedMeaning`
Expected: errors on `wanted_state`, `series_detail`, `skip_annuals`; failures on the Snatched and paused cases.

- [ ] **Step 3: Implement.** Append migration 6 to `store.MIGRATIONS`. In `catalogue.py`:
  - add Snatched to `WANTED`
  - add `wanted_state` and `series_detail`
  - make `_missing` skip Paused series and skip-annuals annuals in wanted mode, using one `select comic_id, status, skip_annuals from series` per call
  - map `_issue_status`'s final `return status` through `wanted_state`, keeping `MISSING_FILE` and `NOT_OUT` as they are
  - make `add_cv_issues` insert `'Skipped'` when the series is Paused
  - add `paused` and `skip_annuals` to `shelf()` rows

  Where `TestCatalogueParity` now differs from `mylar_db` only because of Snatched or Paused, change that test to compare after leaving those rows out, and say so in a one-line comment. `mylar_db.py` is not changed.

- [ ] **Step 4: Run the catalogue, server and library tests**

Run: `PYTHONUTF8=1 /d/Programs/Python310/python.exe -m unittest tests.test_catalogue tests.test_server tests.test_library_index`
Expected: OK.

- [ ] **Step 5: Commit:** `feat: one meaning of Wanted — Snatched wanted, Skipped/Ignored/Archived skipped, pause and skip annuals`

### Task 2: Edits in the catalogue and in the journal

**Files:**
- Modify: `catalogue.py`, `journal.py`
- Test: `tests/test_catalogue.py`, `tests/test_journal.py`

**Interfaces:**
- Consumes: Task 1's `PAUSED` and `skip_annuals` column.
- Produces:
  - `Catalogue.set_issue_status(comic_id: str, keys: list[tuple[str, int]], status: str) -> list[dict]`: `status` is `"Wanted"` or `"Skipped"`; `keys` are `(issue_id, annual)`. Returns one change per row whose status actually changed: `{"kind": "issue", "comic_id", "issue_id", "annual", "field": "status", "old", "new"}`. Unknown keys raise `CatalogueError`, and nothing changes. One transaction.
  - `Catalogue.set_series_fields(comic_id: str, fields: dict) -> list[dict]`: `fields` keys are among `name, year, publisher, location, status, skip_annuals`. Returns `{"kind": "series", "comic_id", "field", "old", "new"}` per field that changed. A `name` change also sets `issues.series_name` for `annual = 0` rows whose `series_name` equals the old name. One transaction. An unknown series raises `CatalogueError`.
  - `Catalogue.revert_edit(change: dict) -> str | None`: puts `old` back only if the current value still equals `new` (for a name, it reverts `issues.series_name` the same way). Otherwise it changes nothing and returns `"<what> has changed since; left as it is"`. Returns None on success.
  - `journal.KINDS` gains `"edit"`. `Journal(db_path, recycle=None, clock=time.time, revert=None)`. `Journal.edit(batch: str, change: dict) -> None` stores op `"edit"`, `src = json.dumps(change)`, `dst = ""`. In `Journal.undo`, op `"edit"` calls `revert(json.loads(src))` and appends any message it returns to the problems; with no `revert`, it appends "Can't undo catalogue edits here".

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_catalogue.py, class TestEdits(CatalogueCase)
def test_set_issue_status_returns_only_real_changes(self): ...
def test_set_issue_status_unknown_key_changes_nothing(self): ...
def test_rename_series_renames_main_run_issue_names_not_annuals(self): ...
def test_revert_restores_old_values(self): ...
def test_revert_skips_a_value_changed_since(self):
    # skip issue a1, then set it Wanted by hand, then revert the skip change: returns a message naming it, status stays Wanted
def test_revert_touches_only_journalled_rows(self):
    # bulk-skip A's missing issues, add_cv_issues adds a new one (Wanted), revert every change: the new issue is still Wanted

# tests/test_journal.py
def test_edit_entries_undo_through_revert(self):
    calls = []
    j = journal.Journal(self.db, revert=lambda ch: calls.append(ch) or ("x changed" if ch["new"] == "B" else None))
    b = j.batch("edit", "Skipped 2 issues of X")
    j.edit(b, {"kind": "issue", "new": "A", "old": "Wanted"})
    j.edit(b, {"kind": "issue", "new": "B", "old": "Wanted"})
    self.assertEqual(j.undo(b), ["x changed"])
    self.assertEqual([c["new"] for c in calls], ["B", "A"])  # newest first
```

- [ ] **Step 2: Run them to verify they fail**

Run: `PYTHONUTF8=1 /d/Programs/Python310/python.exe -m unittest tests.test_catalogue.TestEdits tests.test_journal`
Expected: AttributeError on `set_issue_status`, `Journal.edit`, and the `revert` keyword.

- [ ] **Step 3: Implement** the interfaces above. `batches()` already returns entries; make sure an `edit` entry's `src` comes back as the parsed change dict under `"change"`, so the history page can show it.
- [ ] **Step 4: Run them to verify they pass** (same command; expected OK). Then run `tests.test_filing tests.test_server`, which use `Journal`; expected OK.
- [ ] **Step 5: Commit:** `feat: catalogue edits that report and revert their old values, journalled as edit batches`

### Task 3: The editor

**Files:**
- Create: `editing.py`
- Modify: `library_index.py` (add `wake()`)
- Test: `tests/test_editing.py`, `tests/test_library_index.py`

**Interfaces:**
- Consumes: Task 2's catalogue methods and `Journal.edit`.
- Produces:
  - `editing.EditError(Exception)` with `.status` (409 or 400) and a message for Frank
  - `editing.Editor(cat, journal, position: Callable[[], int], roots: Callable[[], tuple], wake: Callable[[], None] = lambda: None)`
  - `Editor.set_issues(comic_id: str, keys: list[tuple[str, int]], status: str) -> dict` returning `{"changed": int, "batch": str | None}`. The batch title is like `"Skipped 12 issues of Batman (1940)"` or `"Wanted 1 issue of Batman (1940)"`, using `cat.series_label`. No change means no batch.
  - `Editor.set_series(comic_id: str, body: dict) -> dict` returning `{"series": cat.series_detail(...), "batch": str | None}`. `body` keys: `paused: bool`, `skip_annuals: bool`, `name: str`, `year: str | int`, `publisher: str`, `location: str`. Unknown keys mean 400.
  - Validation, with 400 unless noted:
    - `status` must be "Wanted" or "Skipped"
    - name: 1–200 characters after stripping
    - year: 4 digits, 1900–2100, or "" for none
    - publisher: 0–100 characters
    - location: an existing directory under one of `roots()`, compared case-insensitively on normalised paths. A folder another series already has as its location is a 409 naming that series.
  - At `position() < 3`, every method raises `EditError(409, "Editing opens at position 3")` before touching anything.
  - The first change sets `cat.settings_set("catalogue_edited", True)`.
  - A location change calls `wake()`.
  - Batch titles for series actions:
    - "Paused <label>" / "Resumed <label>"
    - "Skipping annuals of <label>" / "Wanting annuals of <label>"
    - "Edited <label>: name, year" (the changed fields, in body order)
  - `LibraryIndex.wake()` makes the sleeping loop start its next pass at once: a `threading.Event` the loop waits on instead of `time.sleep(self.every)`.

- [ ] **Step 1: Write the failing tests** in `tests/test_editing.py`, with a real `Catalogue` on `make_fixture_db`, a real `Journal(revert=cat.revert_edit)`, and `roots` as a temp folder holding `Pub\A` and `Pub\B`.

```python
def test_closed_below_position_3(self): ...       # 409, nothing changed, catalogue_edited unset
def test_bulk_skip_is_one_batch(self): ...        # changed == n, one "edit" batch titled "Skipped n issues of ..."
def test_no_change_no_batch(self): ...
def test_first_edit_sets_the_mark(self): ...
def test_pause_and_resume(self): ...              # series_detail paused flips; titles "Paused ..." / "Resumed ..."
def test_rename_and_undo(self): ...               # journal.undo(batch) == [] and the old name is back
def test_folder_must_exist_under_a_root(self): ...
def test_folder_used_by_another_series_refused(self): ...  # 409 naming the other series; nothing changed
def test_folder_change_wakes_the_index(self): ...
def test_bad_values_refused(self): ...            # status "Ignored", year "19", name "", unknown key
```

and in `tests/test_library_index.py`, `test_wake_starts_a_pass_at_once` (with `every=3600`, `start()`, `wake()`, a pass finishes within 5 seconds).

- [ ] **Step 2: Run them to verify they fail**

Run: `PYTHONUTF8=1 /d/Programs/Python310/python.exe -m unittest tests.test_editing tests.test_library_index`
Expected: ImportError on `editing`; AttributeError on `wake`.

- [ ] **Step 3: Implement** `editing.py` and `LibraryIndex.wake` as specified.
- [ ] **Step 4: Run them to verify they pass** (same command; expected OK).
- [ ] **Step 5: Commit:** `feat: the editor — position 3 only, validated, one journalled batch per action`

### Task 4: Routes and the switchover lock

**Files:**
- Modify: `server.py`
- Test: `tests/test_server.py`

**Interfaces:**
- Consumes: `editing.Editor` and `EditError`, `Catalogue.series_detail`.
- Produces:
  - `make_server(..., editor=None)`
  - `POST /api/series/<comic_id>/issues/status` with body `{"issues": [{"issue_id": str, "annual": bool}], "status": "Wanted"|"Skipped"}` returns `{"changed", "batch"}`. An empty or malformed `issues` is 400.
  - `POST /api/series/<comic_id>/edit` with body as `Editor.set_series` returns `{"series", "batch"}`.
  - `EditError` maps to its status; `CatalogueError` for an unknown series is 404. With no editor, 503.
  - `GET /api/series/<id>/gallery` gains `"detail": cat.series_detail(id)`.
  - `GET /api/settings` gains `"catalogue_edited": bool`.
  - `POST /api/settings {"switchover": 1|2}` is 409 "Your edits would be overwritten by Mylar's" when `catalogue_edited` is set. 3 is always allowed.
  - Undo of an `edit` batch works through the existing `POST /api/journal/<id>/undo`. `main()` builds `Journal(cfg.app_db, revert=cat.revert_edit)` and `Editor(cat, journal, position, lib.roots_now, lib.wake)`.

- [ ] **Step 1: Write the failing tests** in `class TestEditRoutes` (reuse `TestServer.start` the way `TestFilingRoutes` does):
  - `test_edit_routes_closed_below_3` (409 text)
  - `test_skip_and_undo_through_history`: skip at 3, the gallery shows "Skipped", undo through `/api/journal/<id>/undo`, the gallery shows "Wanted"
  - `test_series_edit_and_detail_in_gallery`
  - `test_switch_back_blocked_after_an_edit`
  - `test_switch_back_allowed_before_any_edit`
  - `test_edit_routes_need_json_and_local` (wrong Content-Type is refused, as the other POSTs)
  - `test_bad_bodies_400`
- [ ] **Step 2: Run to verify they fail**

Run: `PYTHONUTF8=1 /d/Programs/Python310/python.exe -m unittest tests.test_server.TestEditRoutes`
Expected: 404s on the new routes, and no `catalogue_edited` key.

- [ ] **Step 3: Implement** as specified.
- [ ] **Step 4: Run to verify they pass**, then all of `tests.test_server` (expected OK).
- [ ] **Step 5: Commit:** `feat: edit routes, series details in the gallery, switchover locked after edits`

### Task 5: Pages

**Files:**
- Create: `static/js/editing.js`, `tests/js/editing.test.mjs`
- Modify: `static/js/views/series.js`, `static/js/finder.js`, `static/js/views/settings.js`, `static/js/views/work.js` (history entry text for edits), `static/app.css`

**Interfaces:**
- Consumes: Task 4's routes, `detail`, `catalogue_edited`, `switchover`.
- Produces (pure, in `static/js/editing.js`):
  - `issueKey(i) -> string`: `issue_id + "|" + (i.annual ? 1 : 0)`
  - `pickRange(order: string[], picked: Set<string>, last: string|null, key: string, shift: boolean) -> Set<string>`: a click toggles one key; a shift-click selects from `last` to `key` inclusive
  - `editable(position: number) -> boolean`
  - `CLOSED = "Editing opens at position 3"`
  - `describeEdit(change) -> string`, e.g. "Batman #12: Skipped → Wanted" or "name: Batman → Batman (1940)", for history entries

- [ ] **Step 1: Write the failing tests** in `tests/js/editing.test.mjs`:
  - `issueKey` for an issue and an annual
  - `pickRange`: a click, a second click un-picks, a shift-range forwards and backwards
  - `editable(2)` is false and `editable(3)` is true
  - `describeEdit` for an issue change and a series change
- [ ] **Step 2: Run:** `node --test "tests/js/*.test.mjs"`. Expected: editing tests fail on the import.
- [ ] **Step 3: Implement `editing.js`, then the controls.** Every control is disabled with `title = CLOSED` when the position isn't 3.
  - **series.js header:**
    - Pause/Resume button
    - Skip annuals checkbox
    - "Edit details" button opening a `<dialog>` with name, year, publisher and folder inputs and Save
    - "Skip all missing" and "Want all missing"
    - "Paused" shown next to the name when paused
  - **series.js cards and rows:** issues that aren't Have get a Want/Skip toggle; click and shift-click select (`pickRange`); a bar appears with "Skip n" and "Want n" while any are picked.
  - **finder.js:** each issue row of the open series gets "Skip"; a skipped row leaves the list.
  - **settings.js:** when `catalogue_edited` is set, positions 1 and 2 are disabled with "Your edits would be overwritten by Mylar's".
  - **work.js history:** `edit` entries use `describeEdit`.
  - Every action reloads what it changed and says the result in the page's message line.
- [ ] **Step 4: Run** both suites: node pass, Python OK. Then run `grep -rc innerHTML static/js | awk -F: '{s+=$2} END {print s}'`; expected 0.
- [ ] **Step 5: Check in the browser** against `tools/devserver.py --filing` (scratch copy, position set to 3 there):
  - skip and want an issue
  - bulk-skip a shift-range
  - pause and resume
  - edit the name and undo it from Filing history
  - Settings shows positions 1 and 2 closed

  Nothing touches the live app.
- [ ] **Step 6: Commit:** `feat: edit controls on the series page, Wanted list and Settings`

### Task 6: Live check (asks Frank first)

- [ ] Ask Frank before each of these: turning off Mylar's automatic searches (he does it in Mylar), restarting the live finder on the merged code (after checking `/api/queue` is empty), and switching to position 3.
- [ ] With his yes: skip one issue he names, check Wanted no longer lists it, want it again, then undo both from Filing history. Report what each step showed.
