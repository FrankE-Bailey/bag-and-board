# Phase 5: Filing and Switchover Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The app files finished downloads itself: it unpacks and checks each one, confirms the issue, decides new / upgrade / not better, names it with your template and puts it in the series folder. Every move is journalled and can be undone. One switchover setting moves filing from Mylar (position 1) to the app with Mylar kept in step (2), then to the app alone (3). A rename tool brings old files in line with the template.

**Architecture:**
- **`naming.py`** (pure): the template, Windows-safe names and the `Publisher\Series\V<year>` folder.
- **`journal.py`**: safe moves (never overwrite, never a half file under the real name), Recycle Bin hand-offs, and undo. Rows live in `app.db`.
- **`filing.py`**: the pipeline: `unpack`, `check`, `confirm`, `decide` (pure), and `Filer`, which runs them for one staging folder and also does the rename tool, keeping one duplicate and moving a variant. One lock serialises everything that moves library files.
- **`downloads.py`** reads the switchover position when a download finishes: position 1 hands it to Mylar as today; positions 2 and 3 hand it to `Filer`.
- **The switchover setting** (in `app.db`) also decides who adds series, whether the Mylar sync runs, and whether Mylar is contacted at all.

**Tech Stack:** Python 3.10 standard library (`zipfile`, `xml.etree`, `shutil`, `subprocess` for `unrar`); browser ES modules; Node 25 `node --test`.

**Spec:** `docs/specs/2026-12-22-standalone-app-design.md`: section 4 (Filing and switchover), section 2 (Duplicates, Variants), section 5 (Settings: naming template, switchover; Add series), build order phase 5.

## Global Constraints

- Standard-library Python only (spec: "standard-library Python as now"). No npm packages.
- **Never overwrite a file** (spec, Safety). A clash holds the download in staging with the reason.
- **Nothing is deleted outright; replaced files go to the Recycle Bin** (spec, Safety), through `downloads.recycle`.
- **Every move and rename goes into the undo journal and can be reversed from the UI** (spec, Safety).
- `mylar.db` is read-only. At **position 3, Mylar is not contacted**: no Mylar API call and no sync from `mylar.db`. (Reading Mylar's `config.ini` at startup, for the ComicVine key and annuals setting, stays.)
- **Position 1 behaves exactly as today.** Nothing in the library moves at position 1, except through Mylar.
- Page text is set with `textContent` only. No `innerHTML`.
- **Line endings:** these files are CRLF, so edit them byte-safely and keep CRLF: `downloads.py`, `mylar_api.py`, `mylar_db.py`, `airdcpp.py`, `search_job.py`, `tests/fakes.py`, `tests/test_downloads.py`, `tests/test_search_job.py`, `tests/test_matcher.py`, `tests/test_mylar_api.py`, `tests/test_mylar_db.py`. Everything else, and every new file, is LF.
- **Tests:**
  - Python: `PYTHONUTF8=1 D:\Programs\Python310\python.exe -m unittest discover -s tests`
  - Page: `node --test "tests/js/*.test.mjs"`
  - No test touches the real library, staging folder, Mylar or ComicVine. Tests work in temp folders and pass a fake `recycle` that moves files into a temp "bin".

## What the real library showed (2026-12-23)

- **Layout:** `<root>\<Publisher>\<Series>\V<start year>\`, e.g. `DC Comics\Wonder Woman\V2011\`. A few older Mylar folders are `<Series> (<year>)` with no `V` folder.
- **Names (24,623 matched files):** `Series NNN (cover year).cbr`, numbers padded to 3 digits (`2000 AD 2039 (2017)` keeps 4). Only 181 have a `(digital)` tag. A colon in a series name is written ` - ` (`Flashpoint - Wonder Woman and the Furies 001 (2011).cbr`).
- **So the default template `{series} {number} ({year}) {tags}` gives today's names for untagged files.** The rename tool then proposes few changes, and new downloads keep their release tags.
- `unrar` is at `D:\Programs\WinRAR\unrar.exe` (`library.UNRAR` finds it).

## Rulings made while planning

1. **Template syntax.** `{field}` with these fields: `series`, `number`, `year`, `cover_date`, `tags`, `group`, `height`, `source`, `size`. These are the display fields plus `series` (spec: "the naming template uses the same field names").

   | Field | Renders as |
   |---|---|
   | `number` | integer part padded to 3 digits: `1`→`001`, `1.5`→`001.5`, `2039`→`2039`, `AU`→`AU` |
   | `tags` | each release tag in brackets, as released: `(digital) (Empire)`, `(Digital-Empire)` |
   | `height` | `3056px` |
   | `size` | `27.6 MB` (1 MB = 1,048,576 bytes) |
   | `cover_date` | `2011-06` |
   | `source` | `DC`, `Easynews`, `Usenet` (empty for existing files) |

   - An empty field drops with any brackets left empty around it, so `({year})` with no year disappears.
   - **Tags stay exactly as the release has them.** The spec's example shows `(digital) (Empire)`; a release named `(Digital-Empire)` keeps that. *Cost if wrong:* a later "normalise tags" option.
2. **Windows-safe names:** `:` becomes ` - `, `/` and `\` become `-`, `*?"<>|` and control characters are removed, trailing dots and spaces are trimmed, a reserved device name (`CON`, `NUL`, `COM1` …) gets a `_` prefix, and a name component is capped at 150 characters. A full target path of 240 characters or more holds the download with "path too long".
3. **What "better" means** (spec: "Not better than what you have"): only **digital replacing scans** is an upgrade.
   - No copy yet: file it.
   - New one is digital and every copy you have is a scan or unknown: upgrade. The copy replaced is `upgrade_from` when given, otherwise the best scan. Any other scans stay for the Duplicates page.
   - Anything else (you have digital, or the new one isn't digital): not better. The download goes to the Recycle Bin with the reason.
   - A variant (spec's detection rules, `variants.is_variant`) is always filed, into `Variants`.
   - *Cost if wrong:* a taller scan never replaces a worse scan automatically. The Duplicates page still can.
4. **Checking archives:** `.cbz` must open and pass `testzip()` and hold at least one image. `.cbr` must pass `unrar t` and list at least one image. `.cb7` and `.pdf` are only checked for being non-empty, because the standard library can't open them. *Cost if wrong:* a broken `.cb7` gets filed.
5. **Rar sets** in staging (`x.rar`, `x.r00`…, `x.part01.rar`…): the comic files inside are extracted (`unrar e -o- -p- -inul`) and the set's volumes go to the Recycle Bin. A single-volume `.rar` holding only images is a comic: it is renamed `.cbr`. A password or a failed extract holds the download.
6. **ComicInfo.xml** is read when present (cap 1 MB; bad XML is ignored). A `Number` that doesn't match the issue, or a `Series` whose normalised name differs, holds the download with what it says.
7. **A held download** stays in `staging\<IssueID>\` with a `.held` file holding the reason. The watcher never files a held folder by itself; **Retry filing** on the queue row removes the mark.
8. **Moves are safe across drives:** same volume uses `os.rename` (which refuses an existing target on Windows). Otherwise the file is copied to `<target>.partial`, renamed to the target, and only then is the source removed. A failure removes the `.partial` and leaves the source whole.
9. **The journal** holds batches (one per filing, rename run, duplicate kept or variant moved), each a list of `mkdir`, `move` and `recycle` entries.
   - **Undo** reverses them newest first. A move is undone only if its target still exists and its source doesn't; otherwise that entry is reported as "changed since; left as it is".
   - **A recycled file can't be restored by the app.** Undo names it: "Restore `<path>` from the Recycle Bin". *Cost if wrong:* one manual restore per undone upgrade.
   - Undoing a filing puts the file back in `staging\<IssueID>\` with a `.held` mark ("undone"), so it isn't filed again at once.
10. **Adding a series** (spec, Library: "search ComicVine by name and pick the volume"):
    - Positions 1 and 2: through Mylar's `addComic`, as today, so Mylar stays in step.
    - Position 3: the app adds it from ComicVine (`volume` plus `volume_issues`), with `series.source = 'app'` and the folder `<first library root>\<Publisher>\<Series>\V<start year>`. The folder is created at the first filing.
    - The Mylar sync never deletes a series whose `source` is `'app'`, so switching back from 3 to 2 loses nothing. When Mylar later has the same series, Mylar's row wins and `source` is cleared.
11. **The rename tool** renames files within their folder only; folders are never renamed or moved. Variants aren't renamed (their names carry the variant label). Files whose issue the catalogue doesn't know are skipped. *Cost if wrong:* the few `Series (year)` folders stay as they are.
12. **Position 2 keeps Mylar in step:** after each filing, rename run, kept duplicate or moved variant, the app calls `recheck_files(comic_id)` once per series. A failure is said in the activity pane and doesn't undo anything.
13. **The position is read when a download finishes**, not when it was queued. Switching mid-download is safe.
14. **Not in this phase:** editing Skipped/Wanted statuses by hand (at position 3, statuses Mylar set stay as last synced and new ComicVine issues arrive as Wanted), restoring from the Recycle Bin automatically, renaming folders, and the engines (phase 6).

## Review Focus

1. **Series names that Windows can't use** (`Flashpoint: Wonder Woman…`, `What If?`, `AC/DC`, a name ending in `.`, a 200-character name). Expected: a safe name, the same one every time, and "path too long" rather than a crash. Tested in Task 1 (`test_safe_component`, `test_series_folder`) and Task 5 (`test_path_too_long_is_held`).
2. **A staging folder holding more than one comic** (the issue plus a variant cover, or a file that isn't the issue). Expected: each file is decided on its own. One that can't be confirmed is held without blocking the other. Tested in Task 5 (`test_issue_and_variant_in_one_folder`, `test_one_bad_file_holds_without_blocking_the_other`).
3. **Undo after something changed** (the filed file was renamed again, or a new file now sits where the old one was). Expected: that entry is skipped and named; nothing is overwritten. Tested in Task 2 (`test_undo_skips_what_changed`).
4. **A move that fails midway** (staging on another drive, disk full, a locked file). Expected: the source stays whole and no half file exists under the real name. Tested in Task 2 (`test_cross_drive_failure_keeps_source`).
5. **Restart or re-trigger mid-filing** (a held or half-filed folder found again by the orphan scan, two downloads for one issue finishing together, the rename tool running while a download files). Expected: a held folder is never filed by itself, and one lock means no two filings touch the same issue at once. Tested in Task 6 (`test_held_folder_not_refiled`) and Task 5 (`test_filing_and_rename_share_one_lock`).

---

### Task 1: Naming

**Files:**
- Create: `naming.py`
- Test: `tests/test_naming.py`

**Interfaces:**
- Produces:
  - `FIELDS = ("series", "number", "year", "cover_date", "tags", "group", "height", "source", "size")`
  - `DEFAULT_TEMPLATE = "{series} {number} ({year}) {tags}"`
  - `validate(template: str) -> str`: the trimmed template, or `ValueError` naming the problem
  - `render(template: str, values: dict, ext: str) -> str`: a safe file name ending in `ext` lowercased
  - `safe_component(text: str) -> str` (ruling 2)
  - `series_folder(root: str, publisher: str | None, name: str, start_year) -> str`

- [ ] **Step 1: Write the failing tests:**
  - `test_spec_example`: `render(DEFAULT_TEMPLATE, {"series": "Batman", "number": "402", "year": 1986, "tags": ["digital", "Empire"]}, ".CBZ") == "Batman 402 (1986) (digital) (Empire).cbz"`
  - `test_matches_library_names`: `{"series": "Flashpoint: Wonder Woman and the Furies", "number": "1", "year": 2011, "tags": []}` with `.cbr` gives `"Flashpoint - Wonder Woman and the Furies 001 (2011).cbr"`; `2000 AD`, `"2039"`, 2017 gives `"2000 AD 2039 (2017).cbr"`
  - `test_number_padding`: `1`→`001`, `1.5`→`001.5`, `0.5`→`000.5`, `-1`→`-001`, `AU`→`AU`
  - `test_empty_fields_drop_with_their_brackets`: no year gives `"Batman 402.cbz"`; `"{series} {number} [{group}]"` with no group gives `"Batman 402.cbz"`
  - `test_field_formats`: height `3056` gives `3056px`, size `28_940_000` gives `27.6 MB`, cover_date `"2011-06-01"` gives `2011-06`, source `"dc"` gives `DC`
  - `test_safe_component`: `"What If?"`→`"What If"`, `"AC/DC"`→`"AC-DC"`, `"Batman."`→`"Batman"`, `"CON"`→`"_CON"`, a 200-character name → 150 characters with no trailing space
  - `test_series_folder`: `series_folder("Q:\\C", "DC Comics", "Batman: Year One", 1987) == "Q:\\C\\DC Comics\\Batman - Year One\\V1987"`; no publisher gives `Unknown`; no year drops the `V` folder
  - `test_validate`: rejects an unknown field `{title}`, a template without `{series}` or `{number}`, a `\` or `:` outside a field, an empty one, and one over 200 characters
- [ ] **Step 2: Run** `python -m unittest tests.test_naming`. Expected: ImportError.
- [ ] **Step 3: Implement `naming.py`.**
- [ ] **Step 4: Run it.** Expected: OK.
- [ ] **Step 5: Commit** `feat: naming template and Windows-safe names`

### Task 2: The journal and safe moves

**Files:**
- Create: `journal.py`
- Modify: `store.py` (append migration 5)
- Test: `tests/test_journal.py`, `tests/test_store.py`

**Interfaces:**
- Produces:
  - Migration 5:
    ```sql
    alter table series add column source text;  -- 'app': added by the app at position 3; the Mylar sync never deletes it
    create table journal_batches (id text primary key, kind text not null, title text not null,
                                  at real not null, undone_at real);
    create table journal (id integer primary key, batch text not null references journal_batches(id),
                          op text not null, src text, dst text);
    create index journal_by_batch on journal(batch);
    ```
  - `class Journal`: `__init__(self, db_path: str, recycle=None, clock=time.time)`. `recycle` defaults to `downloads.recycle`, imported lazily.
    - `batch(kind: str, title: str) -> str`: a new batch id. `kind` is one of `file`, `rename`, `duplicate`, `variant`.
    - `move(batch: str, src: str, dst: str) -> None`: ruling 8. Raises `FileExistsError` if `dst` exists. Creates missing parent folders and journals each as `mkdir`.
    - `recycle(batch: str, path: str) -> None`: Recycle Bin, then a `recycle` entry
    - `batches(limit: int = 100) -> list[dict]`: newest first, each `{id, kind, title, at, undone_at, entries: [{op, src, dst}]}`
    - `undo(batch_id: str) -> list[str]`: ruling 9. Returns the problems. Raises `ValueError("already undone")` the second time.

- [ ] **Step 1: Write the failing tests** (temp folders, a fake `recycle` that moves into a temp bin):
  - `test_move_records_and_undo_restores`: a move into a new folder journals `mkdir` and `move`; undo moves it back and removes the empty folder
  - `test_move_never_overwrites`: an existing `dst` raises `FileExistsError`, and both files are unchanged
  - `test_cross_drive_move`: with `os.rename` patched to raise `OSError(errno.EXDEV)`, the file arrives by copy, and no `.partial` is left
  - `test_cross_drive_failure_keeps_source`: copying fails midway (patched `shutil.copyfileobj` raises `OSError` after writing some bytes); the source is unchanged, and neither the target nor the `.partial` exists
  - `test_undo_skips_what_changed`: after a move, the target is renamed by hand; undo returns one problem naming it and touches nothing. And: a new file appears at the old source; undo leaves both
  - `test_recycle_entry_undo_names_the_path`: undo returns `["Restore <path> from the Recycle Bin"]`
  - `test_undo_twice_raises`
  - `test_migration_5` in `tests/test_store.py`: a version-4 database gains `series.source` and both journal tables
- [ ] **Step 2: Run** `python -m unittest tests.test_journal tests.test_store`. Expected: ImportError, and the migration test fails.
- [ ] **Step 3: Implement migration 5 and `journal.py`.**
- [ ] **Step 4: Run them.** Expected: OK.
- [ ] **Step 5: Commit** `feat: undo journal with safe moves`

### Task 3: Unpack and check

**Files:**
- Create: `filing.py` (first part)
- Test: `tests/test_filing.py`; fixtures are built in the tests (`zipfile` writes a `.cbz` with a tiny PNG of a given height)

**Interfaces:**
- Consumes: `library.page_height`, `library.is_scan`, `library.UNRAR`, `library._unrar_whole`, `matcher.is_digital`
- Produces, in `filing.py`:
  - `HOLD_MARK = ".held"`
  - `class FilingError(Exception)`: its message is the reason shown to Frank
  - `staged(folder: str) -> list[str]`: names of comic files and rar-set volumes in `folder`
  - `unpack(folder: str, unrar: str | None = library.UNRAR, run=subprocess.run, recycle=None) -> list[str]`: ruling 5. Returns the comic file paths now in the folder; raises `FilingError`
  - `@dataclass Checked`: `height: int | None`, `kind: str` (`digital`, `scan` or `unknown`), `info: dict | None` (ComicInfo `Series`, `Number`, `Volume`, `Year`)
  - `check(path: str, measure=library.page_height, unrar: str | None = library.UNRAR, run=subprocess.run) -> Checked`: rulings 4 and 6; raises `FilingError`

- [ ] **Step 1: Write the failing tests:**
  - `test_cbz_checked`: a `.cbz` of 3 PNG pages 3056 px tall gives `Checked(3056, "digital", None)`; 1450 px gives `"scan"`; `"(digital)"` in the name with unmeasurable pages gives `"digital"`
  - `test_broken_cbz_raises`: a truncated zip, and a zip with no images, each raise `FilingError`
  - `test_comicinfo_read`: a `ComicInfo.xml` with `<Series>Batman</Series><Number>402</Number>` comes back in `info`; malformed XML gives `info=None`; a 2 MB one is ignored
  - `test_cbr_uses_unrar_test` (fake `run`): exit code 0 with images listed passes; non-zero raises
  - `test_cb7_and_pdf_only_need_bytes`: an empty `.pdf` raises; a non-empty one gives `kind="unknown"`
  - `test_rar_set_extracted_and_recycled` (fake `run` writes `X 001.cbz` into the folder when called with `e`): `x.part1.rar` and `x.part2.rar` holding `X 001.cbz` leave only `X 001.cbz`; both volumes are recycled
  - `test_image_only_rar_becomes_cbr`
  - `test_unrar_missing_raises` (`unrar=None` with a `.rar` present)
- [ ] **Step 2: Run** `python -m unittest tests.test_filing`. Expected: ImportError.
- [ ] **Step 3: Implement** `staged`, `unpack`, `check`.
- [ ] **Step 4: Run it.** Expected: OK.
- [ ] **Step 5: Commit** `feat: unpack and check finished downloads`

### Task 4: Confirm and decide

**Files:**
- Modify: `filing.py`
- Test: `tests/test_filing.py`

**Interfaces:**
- Produces:
  - `confirm(name: str, info: dict | None, issue: dict) -> str | None`: `None` when the file is the issue, else the reason. `issue` is `{series, number, year, volume}`. It uses `matcher.score(parse, series, number, year, 0, 0, volume)` as the hard rules (ruling 6 for `info`).
  - `decide(new: Checked, variant: bool, have: list[dict], upgrade_from: str | None = None) -> tuple[str, str | None, str]`: `(action, old_path, reason)`. `action` is `file`, `upgrade`, `variant` or `not better` (ruling 3). `have` holds `{path, kind, height}` for the issue's non-variant files.

- [ ] **Step 1: Write the failing tests:**
  - `test_confirm`: `"Batman 402 (1986) (digital).cbz"` against `{Batman, 402, 1986, None}` gives `None`; `#403`, `(2016)` and `"Superman 402"` each give a reason that names the issue
  - `test_confirm_comicinfo_disagrees`: `info={"Number": "403"}` gives `"ComicInfo.xml says #403"`; `info={"Series": "Detective Comics"}` gives a reason naming it; `info={"Number": "402.0"}` passes
  - `test_decide`: one case per row of ruling 3, including `upgrade_from` choosing which scan, and the best scan by height when it isn't given
- [ ] **Step 2: Run them.** Expected: AttributeError.
- [ ] **Step 3: Implement** `confirm`, `decide`.
- [ ] **Step 4: Run them.** Expected: OK.
- [ ] **Step 5: Commit** `feat: confirm the issue and decide new, upgrade or not better`

### Task 5: The filer

**Files:**
- Modify: `filing.py`, `catalogue.py`, `library_index.py`
- Test: `tests/test_filing.py`, `tests/test_catalogue.py`, `tests/test_library_index.py`

**Interfaces:**
- Consumes: Tasks 1–4; `LibraryIndex.note`
- Produces:
  - `Catalogue.filing_info(comic_id: str, issue_id: str, annual: int) -> dict | None`: `{series, number, year, cover_date, volume, publisher, series_name, start_year, location}`. `series` is the issue's own `series_name` (an annual's is `"Batman Annual"`); `year` and `cover_date` come from the effective date.
  - `LibraryIndex.files_for(comic_id: str, issue_id: str, annual: int) -> list[dict]`: that issue's non-variant rows `{path, kind, height}`
  - `LibraryIndex.roots_now()` already exists; the first root is where new series folders go.
  - `@dataclass Outcome`: `state: str` (`filed`, `held` or `binned`), `message: str`, `paths: list[str]`
  - `class Filer`: `__init__(self, cat, lib, journal, template, position, mylar=None, feed=None, recycle=None, measure=library.page_height)`. `template` and `position` are callables that return the current values.
    - `lock: threading.Lock`: held for every method that moves files
    - `file(issue_id: str, comic_id: str, annual: bool, upgrade_from: str | None = None, source: str = "") -> Outcome`: for `staging\<issue_id>`, runs `unpack`, then for each comic `check`, `confirm`, `decide`, `naming.render` and the move, as one journal batch per issue
      - Values: `tags` and `group` from the file name (`library_index.describe`), `height` and `kind` from `check`, `size` from the file, `source` as given.
      - Folder: `filing_info.location`, or `naming.series_folder(...)` under the first root when the series has none. `Variants\` under it for a variant.
      - A held file writes `HOLD_MARK` with its reason. A byte-identical file already at the target is recycled as `binned` ("already filed").
      - Each filed file is passed to `lib.note`. At position 2, `mylar.recheck_files(comic_id)` runs once (ruling 12).
      - The staging folder is removed when empty. Leftover non-comic files (`.nfo`, `.sfv`, `.upgrade`) are recycled first.
      - The activity lines: `filed as <name> in <folder relative to its root>`, `upgraded: replaced <old> (scan, 1450 px) with <new>`, `not better than what you have (<reason>); the download is in the Recycle Bin`, `held in staging: <reason>`.

- [ ] **Step 1: Write the failing tests** (temp library root and staging, a fake catalogue and index or the real ones over a temp `app.db`, fake recycle, fake Mylar):
  - `test_new_issue_filed`: `X 001 (2011) (digital).cbz` for issue `i1` of `X` (`V2011`, location empty, publisher `Image`) lands in `<root>\Image\X\V2011\X 001 (2011) (digital).cbz`. The staging folder is gone, `lib.note` was called, and the journal has one `file` batch with `mkdir` entries and a `move`.
  - `test_upgrade_replaces_scan`: with a 1450 px scan on record, a 3056 px download recycles the scan and files the new one; the activity line names both
  - `test_not_better_is_binned`: with a digital copy on record, a scan download is recycled, and the outcome is `binned` with the reason
  - `test_wrong_issue_is_held`: a `#403` file for issue `#402` stays in staging with `.held` holding the reason
  - `test_issue_and_variant_in_one_folder`: the issue goes to `V2011\` and `X 001 (2011) (Variant Cover).cbz` to `V2011\Variants\`
  - `test_one_bad_file_holds_without_blocking_the_other`
  - `test_target_exists_is_held` (different bytes) and `test_identical_target_is_binned`
  - `test_path_too_long_is_held`
  - `test_position_2_rechecks_mylar_once` and `test_position_3_never_calls_mylar`
  - `test_filing_and_rename_share_one_lock`: `file()` blocks while another thread holds `filer.lock`
  - `test_filing_info` in `test_catalogue.py` and `test_files_for` in `test_library_index.py`
- [ ] **Step 2: Run them.** Expected: failures and AttributeErrors.
- [ ] **Step 3: Implement** `Catalogue.filing_info`, `LibraryIndex.files_for`, `Outcome`, `Filer.file`.
- [ ] **Step 4: Run** `tests.test_filing tests.test_catalogue tests.test_library_index`. Expected: OK.
- [ ] **Step 5: Commit** `feat: the filing pipeline`

### Task 6: Downloads hand finished files to the filer

**Files:**
- Modify: `downloads.py` (CRLF)
- Test: `tests/test_downloads.py` (CRLF)

**Interfaces:**
- Consumes: `Filer.file`, `filing.HOLD_MARK`, `filing.staged`
- Produces:
  - `DownloadManager.__init__(..., filer=None, position=lambda: 1)`
  - `DownloadManager.retry(issue_id: str) -> bool`: removes the `.held` mark and sets the row back to `finished`, unfiled, so the next pass files it; `False` when there's no such row or folder
  - Row fields stay as the page knows them. A filing outcome sets `mylar_msg` to its message (`filed`, `binned`), or `state="failed"` with `error` as the reason (`held`).

- [ ] **Step 1: Write the failing tests:**
  - `test_position_1_unchanged`: the existing hand-off tests pass with no `filer`, and with a filer at position 1 the filer is never called
  - `test_position_2_files_through_filer`: a finished DC download calls `filer.file("i2", cid, False, None, "dc")` (the source's name; `naming` turns it into `DC`), and the row shows the outcome's message
  - `test_held_outcome_fails_the_row`: the error is the reason, and the row isn't retried by the next tick
  - `test_rar_only_folder_counts_as_finished_at_position_2`
  - `test_held_folder_not_refiled`: the orphan scan skips a folder with `.held` at every position
  - `test_orphan_at_position_2_goes_through_filer`
  - `test_position_read_when_filing`: queued at position 1, switched to 2 before it finishes, filed by the filer
  - `test_retry_clears_hold`
  - `test_rescan_stuck_only_at_position_1`
- [ ] **Step 2: Run** `tests.test_downloads`. Expected: the new tests fail.
- [ ] **Step 3: Implement** the position switch in `tick` and `_orphans`, `retry`, and the hold skip.
- [ ] **Step 4: Run it.** Expected: OK.
- [ ] **Step 5: Commit** `feat: positions 2 and 3 file through the app`

### Task 7: The switchover setting, the Mylar sync and adding series

**Files:**
- Modify: `catalogue.py`, `comicvine.py`, `server.py`
- Test: `tests/test_catalogue.py`, `tests/test_comicvine.py`, `tests/test_server.py`

**Interfaces:**
- Produces:
  - `SWITCHOVER = (1, 2, 3)`; setting key `switchover`, default `1`; setting key `naming`, default `naming.DEFAULT_TEMPLATE`
  - `GET /api/settings` gains `switchover`, `naming` and `naming_default`. `POST /api/settings` accepts `{"switchover": 1|2|3}` and `{"naming": "<template>"}` (400 with `naming.validate`'s message).
  - `POST /api/naming/preview {template}` returns `{old, new}` for a real matched, non-variant file (one with tags when there is one). It is 400 on an invalid template and `{old: null, new: null}` when the library is empty.
  - `CatalogueRefresh.__init__(..., position=lambda: 1)`: at position 3 the sync is skipped and `status()["sync_error"]` is `"off (switchover position 3)"`
  - Health: `mylar_api` is `"off"` at position 3, with no ping sent
  - `ComicVine.volume(volume_id: str) -> dict`: the same keys as a `search_volumes` item, from `volume/4050-<id>`
  - `Catalogue.add_series(comic_id, name, year, publisher, location, cover_url) -> None`: `source = 'app'`, `status = 'Active'`; raises `CatalogueError` if it's already there
  - `POST /api/series/add`: at positions 1–2 through Mylar as today; at 3 `cv.volume`, `cat.add_series`, `cv.volume_issues` and `cat.add_cv_issues` (ruling 10). It is 409 "already in the catalogue" and 503 without a ComicVine key.
  - `sync_from_mylar` keeps `source = 'app'` series and clears `source` when Mylar has the series

- [ ] **Step 1: Write the failing tests:**
  - `test_sync_keeps_app_series` and `test_sync_takes_over_app_series_mylar_has`
  - `test_add_series` (`source`, location, then `add_cv_issues` puts issues under it)
  - `test_volume` (fake fetch; URL path `volume/4050-796`; the key never in errors)
  - `test_refresh_skips_sync_at_position_3`
  - server: `test_switchover_setting` (default 1; 0, 4 and `"2"` are 400), `test_naming_setting_validated`, `test_naming_preview`, `test_health_mylar_off_at_position_3` (fake Mylar `ping` is never called), `test_add_series_at_position_3_uses_comicvine` (fake `cv`, and fake Mylar `add_comic` is never called), `test_add_series_at_position_2_uses_mylar`
- [ ] **Step 2: Run them.** Expected: failures.
- [ ] **Step 3: Implement.** In `main()`, build `Journal(cfg.app_db)` and `Filer`, and pass `position` (read from `cat.settings_get("switchover", 1)`) to `DownloadManager`, `CatalogueRefresh` and `make_server`.
- [ ] **Step 4: Run** `tests.test_catalogue tests.test_comicvine tests.test_server`. Expected: OK.
- [ ] **Step 5: Commit** `feat: switchover setting, Mylar off at position 3, adding series without Mylar`

### Task 8: The rename tool, kept duplicates and moved variants

**Files:**
- Modify: `filing.py`, `server.py`
- Test: `tests/test_filing.py`, `tests/test_server.py`

**Interfaces:**
- Produces:
  - `Filer.rename_preview(comic_id: str | None = None) -> list[dict]`: `{key, path, new_name}` for matched, non-variant files whose template name differs (ruling 11), using the file row's stored `tags`, `grp` and `height`
  - `Filer.rename_apply(keys: list[str]) -> dict`: `{renamed: int, problems: [str], batch: str | None}`. One `rename` batch; each target name is recomputed, and an existing target is a problem, never an overwrite. It calls `lib.note` for each file, and at position 2 rechecks Mylar once per series.
  - `Filer.keep_duplicate(key: str) -> dict`: recycles the issue's other non-variant copies in one `duplicate` batch
  - `Filer.move_variant(key: str) -> dict`: moves a variant into its folder's `Variants\`, as one `variant` batch
  - Routes, each 409 "Needs switchover position 2 or 3" at position 1:
    - `GET /api/rename?comic_id=` returns `{items}`
    - `POST /api/rename {keys}`
    - `POST /api/duplicates/keep {key}`
    - `POST /api/variants/move {key}`
  - Routes at every position:
    - `GET /api/journal` returns `{batches}`
    - `POST /api/journal/<id>/undo` returns `{problems}`. Undoing a `file` batch also writes `.held` ("undone") in the staging folder the file returns to.
    - `POST /api/filing/retry {issue_id}` calls `DownloadManager.retry` (404 when it returns `False`)

- [ ] **Step 1: Write the failing tests:**
  - `test_rename_preview_only_lists_changes`: a Mylar-named file with no tags isn't listed; `X 1.cbr` is listed as `X 001 (2011).cbr`; a variant isn't listed
  - `test_rename_apply_journals_and_undoes`
  - `test_rename_never_overwrites`
  - `test_keep_duplicate_recycles_the_others`
  - `test_move_variant`
  - server: `test_filing_routes_need_position_2`, `test_journal_and_undo_routes`, `test_retry_route`
- [ ] **Step 2: Run them.** Expected: failures.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `tests.test_filing tests.test_server`. Expected: OK.
- [ ] **Step 5: Commit** `feat: rename tool, duplicates and variants handled by the app, undo routes`

### Task 9: Pages

**Files:**
- Create: `static/js/filing.js` (pure helpers)
- Modify: `static/js/views/settings.js`, `static/js/views/work.js`, `static/js/finder.js`, `static/js/main.js`, `static/app.css`
- Test: `tests/js/filing.test.mjs`

**Interfaces:**
- Consumes: Task 7 and 8 routes
- Produces:
  - `filing.js`: `POSITIONS` (the spec's three rows as `{n, title, who, mylar}`), `describeBatch(b) -> string` (e.g. `"Filed Batman #402 · 3 changes"`, with `" · undone"` when undone), `undoLines(problems) -> string[]`
  - **Settings:**
    - **Switchover:** three radio options worded from the spec's table, and Save. Moving to 3 asks for confirmation: "Mylar won't be contacted, and new series are added from ComicVine".
    - **Naming:** the template input, a live preview (`/api/naming/preview` 400 ms after typing stops; shows `old → new` or the validation message), Reset to default and Save.
  - **Work pages** gain `rename` ("Rename files": the whole library or `?comic_id=`, ticked rows `old → new`, Apply ticked) and `history` ("Filing history": batches newest first, entries, Undo, problems shown). Duplicates gains **Keep this**, and Variants **Move to Variants**, both shown at position 2 or 3.
  - **Queue rows:** a held row shows its reason and **Retry filing**.
  - **Nav:** links to Rename files and Filing history. The Mylar pill hides when health says `off`.

- [ ] **Step 1: Write the failing tests** in `tests/js/filing.test.mjs`: `describeBatch` for each kind, undone or not; `undoLines` for none and for two problems; `POSITIONS` has 3 entries with the spec's wording.
- [ ] **Step 2: Run** `node --test "tests/js/*.test.mjs"`. Expected: the new file fails to import.
- [ ] **Step 3: Implement the helpers and pages.** Check them in the dev server (`tools/devserver.py`, over a copy of `app.db`; its staging and library roots must point into the scratch folder, never the real ones) by filing a fake download, renaming, undoing, keeping a duplicate and moving a variant.
- [ ] **Step 4: Run** both suites. Expected: OK; `grep -c innerHTML static/js -r` is 0.
- [ ] **Step 5: Commit** `feat: switchover, naming, rename and history pages`

### Task 10: Live check (asks Frank first)

- [ ] **Step 1:** Ask before restarting the live finder (check that `/api/queue` is empty first). Restart on the branch. Position stays at **1**.
- [ ] **Step 2:** Settings: the naming preview against a real issue shows today's names unchanged for untagged files. **Rename files** for one series shows what it would change. Apply nothing.
- [ ] **Step 3:** Ask Frank whether to try position 2 on one download he picks. If yes: set 2, download it, and confirm that it's filed under the template name in the right folder, that Mylar's recheck marks it Downloaded, that Filing history lists it, and that Undo puts it back in staging held. Then Retry filing files it again.
- [ ] **Step 4:** Set the position back to wherever Frank wants it. Position 3 is his call alone, and is not part of this check.

---

## Self-review notes

- **Spec coverage:**

  | Spec item | Task |
  |---|---|
  | Pipeline steps 1–5 | 3–5 |
  | Safety | 2, 5 |
  | Switchover positions 2 and 3 | 6, 7 |
  | Rename tool from position 2 | 8 |
  | Naming template with a live preview | 1, 7, 9 |
  | Duplicates kept by the app once it files | 8, 9 |
  | Variants moved once it files | 8, 9 |
  | Add series without Mylar | 7 |
  | ComicInfo tagging | left out, as the spec says |
- **Types:** `Filer.file(issue_id, comic_id, annual, upgrade_from, source)` matches Task 6's call. `Checked` and `Outcome` are defined once. `HOLD_MARK` lives in `filing.py` and is imported by `downloads.py`.
