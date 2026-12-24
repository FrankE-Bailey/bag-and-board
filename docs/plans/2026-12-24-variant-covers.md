# Variant Covers Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Tie every variant cover file to its issue (fixing variant-folder matching and collecting strays into their series), and show an issue's variants on a variant view page reached from its badge.

**Architecture:** `variants.VARIANT_FOLDERS` widens what counts as a variant subfolder; `library_index.match_in_series` becomes the one number/year matcher, used by `match_file` and by a new `variant_collect.py` (walk → match → preview → journalled moves through the Filer). Server gains collect routes and a file-cover route; the page gains a `variants` sub-route of a series.

**Tech Stack:** Python 3.10 stdlib, sqlite3, plain ES modules (no innerHTML), unittest, node --test.

**Spec:** `docs/specs/2026-12-24-variant-covers-design.md`

## Global Constraints

- Never alter a downloaded archive: variant files are moved and read (cover), never written.
- Moves go through `Filer.lock` and `journal.move` / `journal.recycle` so Filing history can undo them; Recycle Bin, never permanent deletes.
- `VARIANT_FOLDERS = ("variants", "variant covers", "variant")`, case-insensitive. New variants are moved into `filing.VARIANTS` (`"Variants"`).
- Default collect folders: library roots + `Q:\Media\mylar_complete` + `Q:\Comics`; setting key `variant_sources`.
- Journal batch kind `"variant"`, title `"Collected N variant covers"` (`"Collected 1 variant cover"` for one).
- File covers cache under `data/covers/file-key/`; route `GET /api/covers/file?key=&size=small|large`.
- Page route `#/series/<comic_id>/variants?issue=<issue_id>&annual=0|1`.
- No `innerHTML`; JSON-only, local-only POSTs (as every route).
- Python files that are CRLF stay CRLF (check `git diff --stat`: no whole-file rewrites).

## Review Focus

1. A stray file whose series name matches two catalogue series of different start years (e.g. Batman 1940 vs 2016) — must pick the latest start year not after the file's year, or stay unmatched on a tie; never guess. → Task 2 `test_series_by_latest_start_year` / `test_tie_unmatched`.
2. Apply after the file moved or vanished since the preview — skipped with "no longer there", others proceed. → Task 2 `test_apply_skips_vanished`.
3. Target clash with a different file of the same name — skipped and reported, nothing overwritten. → Task 2 `test_clash_different_skipped`.
4. Variant files already inside the library and tied (in a `Variants` folder) must not be offered again. → Task 2 `test_tied_not_offered`.
5. A collect folder that's missing — reported, walk continues. → Task 2 `test_missing_folder_reported`.

---

### Task 1: Variant folders count as their series

**Files:**
- Modify: `variants.py` (add `VARIANT_FOLDERS`, keep `VARIANT_FOLDER` as an alias of `"variants"` only if still referenced), `library_index.py` (`_in_variants_folder`, split `match_file`)
- Modify: `static/js/work.js` (`inVariants` uses the same three names; export `isVariantFolder(name)`)
- Test: `tests/test_variants.py`, `tests/test_library_index.py`, `tests/js/work.test.mjs`

**Interfaces:**
- Produces: `variants.VARIANT_FOLDERS: tuple[str, ...]`; `variants.is_variant_folder(name: str) -> bool`;
  `library_index.match_in_series(name: str, cid: str, idx: SeriesIndex) -> (comic_id, issue_id, annual, how, reason)` — everything `match_file` does after it has the series id (recorded name, trades, suffixes, number/year); `match_file` calls it.
- JS: `export function isVariantFolder(name)` in `static/js/work.js`.

- [ ] **Step 1: Failing tests**

```python
# tests/test_variants.py
def test_variant_folder_names(self):
    for n in ("Variants", "variant covers", "VARIANT", "Variant Covers"):
        self.assertTrue(variants.is_variant_folder(n), n)
    for n in ("V2024", "Covers", "variantsx"):
        self.assertFalse(variants.is_variant_folder(n), n)

# tests/test_library_index.py, TestMatchFile
def test_variant_covers_folder_matches_its_series(self):
    self.assertEqual(li.match_file(r"q:\L\A\Variant Covers\Series A 002 (2020) (Rod Reis Variant).cbz", index()),
                     ("A", "a2", 0, "number", None))
    self.assertEqual(li.match_file(r"q:\L\A\variant\Series A 002 (2020) (X Variant).cbz", index()),
                     ("A", "a2", 0, "number", None))

def test_match_in_series(self):
    self.assertEqual(li.match_in_series("Series A 002 (2020).cbz", "A", index()), ("A", "a2", 0, "number", None))
    self.assertEqual(li.match_in_series("Series A 009 (2020).cbz", "A", index())[4], "no #9 in this series")
```

In `TestDescribe` (or wherever `_describe` is tested): a 30 MB file in `Variant Covers\` is a variant.

```js
// tests/js/work.test.mjs
test("variant folders", () => {
  for (const n of ["Variants", "Variant Covers", "variant"]) assert.equal(isVariantFolder(n), true);
  assert.equal(isVariantFolder("V2024"), false);
});
```

- [ ] **Step 2: Run, expect FAIL** — `PYTHONUTF8=1 /d/Programs/Python310/python.exe -m unittest tests.test_variants tests.test_library_index` (AttributeError `is_variant_folder` / `match_in_series`; the Variant Covers case returns "folder isn't a series"); `node --test tests/js/work.test.mjs` (import error).

- [ ] **Step 3: Implement** the interfaces above; `_in_variants_folder(path)` = `variants.is_variant_folder(basename(dirname(path)))`.

- [ ] **Step 4: Run, expect PASS**, plus `node --test tests/js/*.test.mjs`.

- [ ] **Step 5: Commit** `feat: Variant Covers and Variant folders count as their series`

---

### Task 2: Collect stray variants (`variant_collect.py`)

**Files:**
- Create: `variant_collect.py`, `tests/test_variant_collect.py`
- Modify: `filing.py` (Filer method), `catalogue.py` only if a reader is missing (use `index_inputs()` and `comics_info()`)

**Interfaces:**
- Consumes: Task 1 `match_in_series`, `is_variant_folder`; `variants.is_variant(name, size)`, `variants.label(name)`; `matcher.parse_filename`, `matcher.normalise_series`; `cat.index_inputs()`, `cat.comics_info()`; `lib.row(key)`/`lib.rows` to know what's tied; `library_index._key`.
- Produces:
  - `variant_collect.find(folders, cat, lib) -> dict` → `{"matched": [{key, path, size, comic_id, issue_id, annual, series, number, label, target}], "unmatched": [{path, reason}]}`. `key` = `library_index._key(path)`. Read-only.
  - `variant_collect.pick_series(name: str, year: int|None, series: list[dict]) -> (comic_id|None, reason|None)` where each dict has `comic_id, name, year, location`.
  - `Filer.collect_variants(items: list[dict]) -> dict` → `{"moved": n, "recycled": n, "skipped": [{path, reason}], "batch": id|None}`; takes `items` from `find`'s matched list (server re-runs `find` and filters by ticked keys).

- [ ] **Step 1: Failing tests** (scratch temp dirs; fixture catalogue via `tests.fixture_catalogue.seed` plus direct inserts for a second same-named series)

```python
def test_series_by_latest_start_year(self):
    s = [dict(comic_id="b40", name="Batman", year=1940, location="x"), dict(comic_id="b16", name="Batman", year=2016, location="y")]
    self.assertEqual(variant_collect.pick_series("Batman", 2018, s), ("b16", None))
    self.assertEqual(variant_collect.pick_series("Batman", 1990, s), ("b40", None))
def test_tie_unmatched(self):  # same name and start year, or no year with two candidates
    ...assertEqual(pick_series("Batman", None, s)[0], None); reason == "2 series called Batman"
def test_punctuation_normalised(self):  # "Supergirl - Woman of Tomorrow" file vs "Supergirl: Woman of Tomorrow" series
def test_parent_folder_fallback(self):  # name lacks the series; "Supergirl Woman of Tomorrow (2021)\Variants\001 (Gary Frank Variant).cbz" matches
def test_find_matches_and_targets(self):  # target == <series location>\Variants\<same name>; label "Gary Frank Variant"
def test_preview_touches_nothing(self):  # bytes and mtime of every file unchanged after find()
def test_tied_not_offered(self):  # a variant already in lib.rows with an issue_id is absent from matched and unmatched
def test_full_issues_ignored(self):  # a 30 MB non-variant file outside a variant folder is not listed
def test_no_folder_unmatched(self):  # series location "" -> reason "series has no folder yet"
def test_missing_folder_reported(self):  # unmatched has {path: folder, reason: "folder not found"}; others still found
def test_apply_moves_one_batch_and_undo_restores(self):
    out = filer.collect_variants(items)
    # moved == len(items); one journal batch, kind "variant", title "Collected 2 variant covers"
    # each target exists byte-identical; filer.undo(out["batch"]) puts every file back byte-identical
def test_identical_clash_recycles_source(self): ...recycled == 1, target untouched
def test_clash_different_skipped(self): ...skipped[0]["reason"] == "a different file is already there"
def test_apply_skips_vanished(self): ...skipped[0]["reason"] == "no longer there"; the rest moved
```

- [ ] **Step 2: Run, expect FAIL** (`ModuleNotFoundError: variant_collect`).

- [ ] **Step 3: Implement.** `find` walks each folder with `os.walk`, considers `.cbz .cbr .cb7 .zip .rar`, keeps files where `is_variant(name, size)` or the parent is a variant folder, drops those whose `_key` is a tied row in `lib`. Series name: `matcher.parse_filename(name).series` if it parses, else the variant folder's parent folder name with a trailing `(YYYY)` stripped; compare `normalise_series` of both sides. Year: parsed year, else the folder's `(YYYY)`. Issue: build one `SeriesIndex` from `cat.index_inputs()` and call `match_in_series(name, cid, idx)`. `collect_variants` holds `self.lock`, opens the batch only when there is something to move, and per item: missing source → skipped; target exists → `filecmp.cmp(shallow=False)` equal → `journal.recycle`, else skipped; otherwise `journal.move`, then `lib.note(issue_id, target, None, comic_id, annual)`. A batch with nothing in it is not created; title uses the moved+recycled count.

- [ ] **Step 4: Run, expect PASS** — `-m unittest tests.test_variant_collect tests.test_filing`.

- [ ] **Step 5: Commit** `feat: collect stray variant covers into their series (preview, then journalled moves)`

---

### Task 3: Server routes and the collect folders setting

**Files:**
- Modify: `server.py` (routes, settings, main wiring), `covers.py` (`Covers.file(key, path, size)`)
- Test: `tests/test_server.py`, `tests/test_covers.py`

**Interfaces:**
- Consumes: Task 2 `find`, `Filer.collect_variants`; `library.cover_image(path)`; `lib.row(key)`.
- Produces:
  - `GET /api/variants/collect` → `find(...)` result (503 without library/filer).
  - `POST /api/variants/collect {"keys": [str]}` → `Filer.collect_variants` result; 400 unless `keys` is a list of strings; then `lib.wake()`.
  - `GET /api/covers/file?key=<key>&size=small|large` → image bytes; 404 when `lib.row(key)` is None or the cover can't be read; 400 on a bad size.
  - Settings GET adds `variant_sources: [str]` (stored list, or the default); POST accepts `variant_sources` (list of non-empty strings, ≤ 20) else 400.
  - `Covers.file(key: str, path: str, size: str) -> str|None` caching under `<cache>/file-key/<safe key>-<size>.<ext>` (small = scaled the same way issue file covers are today, or the raw first page if there is no scaler — match what `_issue` does for local files).

- [ ] **Step 1: Failing tests** — `test_variant_collect_routes` (preview JSON shape with a FakeLibrary/FakeFiler pair; apply passes the ticked keys through; `{"keys": "k"}` → 400; non-JSON → refused), `test_file_cover_route` (known key → 200 image; unknown → 404; `size=huge` → 400), `test_variant_sources_setting` (default contains `Q:\Media\mylar_complete`; round trip; `[""]` → 400), `test_file_cover_cached` in test_covers (second call reads no archive).

- [ ] **Step 2: Run, expect FAIL.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run, expect PASS** — `-m unittest tests.test_server tests.test_covers` (background; ~6 min).
- [ ] **Step 5: Commit** `feat: variant collect and file cover routes, collect folders setting`

---

### Task 4: Pages — variant view page, badge link, collect panel

**Files:**
- Modify: `static/js/route.js` (parse/href for `#/series/<id>/variants`), `static/js/main.js` (view loader), `static/js/views/series.js` (badge → link; remove `showVariants` popover), `static/js/views/work.js` (Collect panel on the Variants page), `static/js/views/settings.js` (collect folders list in Library), `static/app.css` (variant grid)
- Create: `static/js/views/variants.js`
- Test: `tests/js/route.test.mjs`, `tests/js/work.test.mjs`

**Interfaces:**
- Consumes: Task 3 routes; `GET /api/library/variants?comic_id=` (existing: `{files: [{key, path, issue_id, annual, number, label, size}]}`); `GET /api/series/<id>/gallery`; existing issue cover URL helper `coverUrl(i, size)`.
- Produces: `parse("#/series/A/variants?issue=a2&annual=0")` → `{view: "variants-of", params: {id: "A", issue: "a2", annual: "0"}}`; `href("variants-of", {id, issue, annual})` → that hash. `export function collectSummary(r)` in work.js → `"9 to collect · 3 left where they are"`.

- [ ] **Step 1: Failing tests**

```js
test("variant view route", () => {
  assert.deepEqual(parse("#/series/A/variants?issue=a2&annual=0"), {view: "variants-of", params: {id: "A", issue: "a2", annual: "0"}});
  assert.equal(href("variants-of", {id: "A", issue: "a2", annual: "0"}), "#/series/A/variants?issue=a2&annual=0");
});
test("collect summary", () => {
  assert.equal(collectSummary({matched: [1, 2], unmatched: [1]}), "2 to collect · 1 left where it is");
  assert.equal(collectSummary({matched: [], unmatched: []}), "Nothing to collect");
});
```

- [ ] **Step 2: Run, expect FAIL** — `node --test tests/js/*.test.mjs`.
- [ ] **Step 3: Implement.**
  - Variant view: back link to the series; header "<series> #<number> — N variant covers"; the main cover card first, then one card per variant (cover via `/api/covers/file?key=…&size=small`, label or "Variant", file name, size, Open, Show in folder); clicking a cover opens a lightbox (large size) with ←/→ through main + variants.
  - Badge: `series.js badgeRow` draws the `variants: true` badge (from `fields.js badges`) as an `<a href>` to the variant view.
  - Variants page: a "Collect variants" panel above the list — Preview button → table of matched (tick box, file, → series #number, target folder) and unmatched (file, reason); "Move ticked" posts the keys, then shows the result and a link to Filing history.
  - Settings → Library: "Collect variants from" list (add/remove rows), saved through `variant_sources`.
- [ ] **Step 4: Run, expect PASS**, and `grep -rc innerHTML static/js` sums to 0.
- [ ] **Step 5: Commit** `feat: variant view page from the badge; collect panel; collect folders setting`

---

### Task 5: Whole check and live preview

- [ ] Full suite in the background: `PYTHONUTF8=1 /d/Programs/Python310/python.exe -m unittest discover -s tests` → OK; `node --test tests/js/*.test.mjs` → 0 fail.
- [ ] Dev server (`--filing`, scratch library) with Supergirl-style names seeded in a scratch `mylar_complete`: preview lists them against the scratch series; Move ticked; files land in `<series>\Variants\` byte-identical; badge shows on the issue; variant view shows the covers; Undo in Filing history puts them back.
- [ ] Final review (most capable model) on the branch; one fix pass.
- [ ] Ask Frank before merging and restarting; after restart, run the **preview only** on the live app and show him the list before the real move.
