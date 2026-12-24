# Unmatched files: folder matching Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Match a whole unmatched folder to a series in one or two clicks (re-match, link folder, add from ComicVine and link, or match single files), with suggestions, a preview and a keyboard-driven queue.

**Architecture:** A new pure-ish module `unmatched.py` builds one plan per folder from the same `SeriesIndex` the library index uses, and an `UnmatchedFolders` service applies plans through existing pieces (`Editor.set_series`, `trades.add_from_cv`, `LibraryIndex.assign`) plus a new `LibraryIndex.rematch(folder)`. `server.py` routes are thin. The page (`views/work.js unmatched()`) becomes a queue of cards; pure helpers live in `static/js/work.js`.

**Tech Stack:** Python 3.10 standard library, sqlite3; plain ES modules; `unittest` and `node --test`.

**Spec:** `docs/specs/2026-12-24-unmatched-folders-design.md`

## Global Constraints

- Never alter a downloaded archive. Matching is metadata in `app.db` only; nothing here opens a file for writing, moves or renames one.
- Standard library only. No `innerHTML`: build with `el()` and set text with `textContent`.
- Keep existing line endings (check each file with `file <path>` before editing); never rewrite a file whole — edit in place.
- Tests never touch the network: ComicVine is always a stub object with `search_volumes`, `volume`, `volume_issues`.
- Dev checks only on `tools/devserver.py` over a scratch copy; never on 127.0.0.1:8095, the real `data/app.db` or `config.ini`. Never read `config.ini` keys or the `setting:sources` / `setting:comicvine_key` rows.
- Work only in the worktree `D:\Programs\mylar-airdcpp-unmatched` (branch `unmatched`). Commit there; merging to master and restarting the live app are Frank's call.
- Python tests: `PYTHONUTF8=1 D:\Programs\Python310\python.exe -m unittest tests.<module> -v` per module; the full `discover -s tests` run takes ~20 minutes, so run it in the background. JS: `node --test tests/js/*.test.mjs`.
- Ordering of folders: confidence `high`, `medium`, `low`; then file count, most first; then path (case-folded).
- Confidence: `high` = action `rematch`, or name and year match and at least 80% of files pair; `medium` = any other suggestion; `low` = no suggestion.
- Card button words: `rematch` → "Re-match", `link` → "Link folder", `add` → "Add & link", `files` → "Match N files" ("Match 1 file").
- Progress copy: "`R` of `T` folders resolved · `F` files left" (`F` with thousands separators).

## Review Focus

1. **The same folder spelled differently** (`/` vs `\`, case, trailing separator — the Tintin series stores `Little Brown & Co./The Adventures of Tintin (1974)`): plan and rematch must compare folders with `library_index._key`, so a linked folder gives `rematch`, not `link`. Test in Task 2.
2. **Applying a folder twice or after it was resolved** (double Enter, a stale page, a pass that just ran): `apply` answers 409 "Nothing left to match in that folder" and writes nothing. Test in Task 4.
3. **A rematch while an index pass is running:** the re-matched rows must survive the pass's end (use `edit_lock` and `_put`, which replays onto the pass). Test in Task 1.
4. **Link refused by the editor** (folder outside the library folders, or another series already uses it): the call is 409 with the editor's message and the series' folder is unchanged. Test in Task 4.
5. **ComicVine with no key, busy, or erroring:** the cv endpoint answers 503/502 with the existing words, the card still offers "Different series…", and the page asks at most once per folder per visit. Tests in Tasks 4 and 6.

---

### Task 1: Adding a series wakes the index; `LibraryIndex.rematch(folder)`

**Files:**
- Modify: `server.py` (the `POST /api/series/add` branch, ~line 238)
- Modify: `library_index.py` (new method after `assign`, ~line 467)
- Test: `tests/test_server.py`, `tests/test_library_index.py`

**Interfaces:**
- Produces: `LibraryIndex.rematch(self, folder: str) -> dict` returning `{"matched": int, "left": [{"path": str, "reason": str}]}` for the index rows directly in `folder` (and its variant-cover subfolder), compared with `_key`.

- [ ] **Step 1: Write the failing tests**

In `tests/test_server.py`, next to the existing `/api/series/add` tests (stub ComicVine as they do):

```python
def test_adding_a_series_wakes_the_library(self):
    lib = FakeLibrary()
    self.start(cv=StubCV(), library=lib)   # use the existing add-series stub
    st, _ = self.call("/api/series/add", {"volume_id": "64988"})
    self.assertEqual(st, 200)
    self.assertEqual(lib.woken, 1)
```

In `tests/test_library_index.py` (an `IndexCase` test using `standard()` / `index()`):

```python
def test_rematch_a_folder_after_its_series_got_it(self):
    self.standard(); ix = self.index(); ix.run_once()
    other = os.path.join(self.lib, "Other")          # holds "x 001.cbz", unmatched
    self.cat.set_series_fields("B", {"location": other})
    r = ix.rematch(other)
    self.assertEqual(r["matched"], 1)
    self.assertEqual(r["left"], [])
    self.assertEqual(ix.status()["unmatched"], 0)

def test_rematch_survives_a_running_pass(self):
    # as test_note_during_a_pass_survives_it: run_once on a thread whose walk blocks on an Event;
    # set B's location to Other, call ix.rematch(other), release the Event, join the thread
    self.assertEqual({r["issue_id"] for r in self.cat.files() if r["path"] == x}, {"b1"})
    self.assertEqual(ix.status()["unmatched"], 0)

def test_rematch_spelling(self):
    # rematch("…/other/") with / separators and other case finds the same rows
    self.assertEqual(ix.rematch(other.upper().replace("\\", "/") + "/")["matched"], 1)
```

- [ ] **Step 2: Run them to verify they fail**

Run: `PYTHONUTF8=1 D:\Programs\Python310\python.exe -m unittest tests.test_library_index tests.test_server -v`
Expected: FAIL — `woken` is 0; `AttributeError: 'LibraryIndex' object has no attribute 'rematch'`.

- [ ] **Step 3: Implement**

- `server.py`: after `trades.add_from_cv(...)` succeeds, `if library is not None: library.wake()`, then return as now.
- `library_index.py` `rematch`: build `SeriesIndex.build(*self.cat.index_inputs())`; under `edit_lock`, for each row whose folder (`os.path.dirname`, stepping up out of a variants folder as `match_file` does) has `_key` equal to `_key(folder)`, recompute `match_file(path, idx)` and `_put(dict(r, comic_id=…, issue_id=…, annual=…, how=…, reason=…))`. Catalogue errors raise `CatalogueError` as elsewhere.

- [ ] **Step 4: Run the tests to verify they pass**

Same command. Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add server.py library_index.py tests/test_server.py tests/test_library_index.py
git commit -m "fix(library): adding a series wakes the index; rematch one folder at once"
```

---

### Task 2: `unmatched.py` — folder identity, suggestion, pairs, confidence

**Files:**
- Create: `unmatched.py`
- Test: `tests/test_unmatched.py`

**Interfaces:**
- Consumes: `library_index.SeriesIndex`, `library_index.match_in_series`, `library_index._key`, `library_index._parse`, `matcher.normalise_series`.
- Produces:
  - `folder_identity(folder: str) -> tuple[str, str | None, str | None]` — `(name, year, publisher)`.
  - `folder_plan(folder: str, files: list[dict], idx: SeriesIndex, series: dict, comic_id: str | None = None) -> dict`. `files` items are `{path, size, reason}` (as `LibraryIndex.unmatched()` gives). `series` is `{comic_id: {"name", "year", "publisher", "location"}}`. `comic_id` forces that series (the "Different series…" case). Returns:
    `{"folder", "name", "year", "publisher", "count", "action": "rematch"|"link"|"add"|"files", "confidence": "high"|"medium"|"low", "suggestion": {"comic_id", "name", "year", "publisher", "location"} | None, "pairs": [...], "paired": int, "pinned_from": str | None}`.
    Pair items: `{"path", "size", "issue_id", "annual", "number", "conflict": bool}` or `{"path", "size", "reason"}`; for `add`, `{"path", "size", "number"}` (parsed number or `None`).
  - `order_plans(plans: list[dict]) -> list[dict]` — the Global Constraints order.

- [ ] **Step 1: Write the failing tests** in `tests/test_unmatched.py`, with an `SeriesIndex.build` fixture shaped like the real data (paths under `q:\L`):

```python
def test_identity(self):
    self.assertEqual(folder_identity(r"q:\L\Avatar Press\Providence\V2015"), ("Providence", "2015", "Avatar Press"))
    self.assertEqual(folder_identity(r"q:\L\Fantagraphics\Omaha the Cat Dancer\v1994"), ("Omaha the Cat Dancer", "1994", "Fantagraphics"))
    self.assertEqual(folder_identity(r"q:\L\Little Brown & Co\The Adventures of Tintin (1974)"), ("The Adventures of Tintin", "1974", "Little Brown & Co"))
    self.assertEqual(folder_identity(r"q:\L\Heavy Metal\Heavy Metal Magazine\V1977\new"), ("new", None, "V1977"))

def test_linked_folder_is_a_rematch(self):           # Providence: the series' location is this folder
    p = folder_plan(PROV, prov_files(12), idx, SERIES)
    self.assertEqual((p["action"], p["confidence"], p["paired"]), ("rematch", "high", 12))

def test_linked_folder_spelled_differently(self):    # Review Focus 1
    # series location "q:/L/Little Brown & Co./…" vs folder with "\" and other case → still rematch

def test_series_elsewhere_is_a_link(self):          # Invincible: location under Image, files under Skybound
    p = folder_plan(SKYBOUND_INV, inv_files(3), idx, SERIES)
    self.assertEqual((p["action"], p["suggestion"]["comic_id"], p["pinned_from"]), ("link", "INV", IMAGE_INV))

def test_other_year_is_medium(self):                # Megazine V1990 vs catalogue 1992
    self.assertEqual(folder_plan(MEGA_1990, files, idx, SERIES)["confidence"], "medium")

def test_no_series_is_add(self):
    p = folder_plan(r"q:\L\Epic\Groo\V1985", files, idx, SERIES)
    self.assertEqual((p["action"], p["suggestion"], p["confidence"]), ("add", None, "low"))
    self.assertEqual([x["number"] for x in p["pairs"]], ["1", "2", None])   # last file has no number

def test_pairs_flag_conflicts_and_reasons(self):
    # "Providence 001.cbz" and "Providence 001 (c2c).cbr" both → #1: both conflict=True
    # "Providence Extra.cbz" → {"reason": "no issue number in the name"}

def test_forced_series(self):
    self.assertEqual(folder_plan(MEGA_1990, files, idx, SERIES, comic_id="MEGA92")["suggestion"]["comic_id"], "MEGA92")

def test_linked_with_odd_files_is_files(self):      # Zot #0.5: folder is the series', reason "no #0.5 in this series"
    self.assertEqual(folder_plan(ZOT, zot_files, idx, SERIES)["action"], "files")

def test_order(self):
    # high before medium before low; then count desc; then path
```

Ranking candidates (series whose `normalise_series(name)` equals the folder's): location `_key` equals the folder's; then same year; then same publisher (case-folded); then nearest year. If the folder name finds none, use the majority series name parsed from the files' names. `rematch` when the chosen series' location is this folder and the files' reasons are all "folder isn't a series"; `files` when its location is this folder and some reason is anything else; `link` otherwise; `add` with no suggestion. A series that already has this folder as its location (`idx.by_folder`) always wins over name candidates, so a folder is never offered as a `link` to one series while another owns it.

- [ ] **Step 2: Run them to verify they fail**

Run: `PYTHONUTF8=1 D:\Programs\Python310\python.exe -m unittest tests.test_unmatched -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'unmatched'`.

- [ ] **Step 3: Implement `folder_identity`, `folder_plan`, `order_plans` in `unmatched.py`** (module docstring in the repo's style; pairs via `match_in_series(os.path.basename(path), cid, idx)`; conflicts by counting `(issue_id, annual)`).

- [ ] **Step 4: Run them to verify they pass.** Same command. Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add unmatched.py tests/test_unmatched.py
git commit -m "feat(unmatched): plan a folder: suggestion, action, file-to-issue pairs, confidence"
```

---

### Task 3: ComicVine pick and add with a given folder

**Files:**
- Modify: `trades.py` (`add_from_cv`, ~line 113)
- Modify: `unmatched.py`
- Test: `tests/test_unmatched.py`, the existing `add_from_cv` tests (find with `grep -rn add_from_cv tests`)

**Interfaces:**
- Produces:
  - `trades.add_from_cv(cv, cat, roots, volume_id, fmt=None, feed=None, priority="user", folder=None) -> str` — `folder` given: the series' location is that folder, unchanged; otherwise the naming-rule folder as now.
  - `unmatched.best_volume(results: list[dict], name: str, year: str | None, publisher: str | None) -> str | None` — `volume_id` of the best ComicVine result, or `None` when no result's `normalise_series(name)` equals the folder's.

- [ ] **Step 1: Write the failing tests**

```python
def test_add_into_a_given_folder(self):
    msg = trades.add_from_cv(StubCV(), cat, (r"q:\L",), "64988", folder=r"q:\L\Avatar Press\Providence\V2015")
    self.assertEqual(cat.series_detail("64988")["location"], r"q:\L\Avatar Press\Providence\V2015")
    self.assertIn(r"Avatar Press\Providence\V2015", msg)

def test_best_volume(self):
    rs = [vol("1", "Groo the Wanderer", 1982, "Pacific"), vol("2", "Sergio Aragones Groo the Wanderer", 1985, "Epic"),
          vol("3", "Sergio Aragones Groo the Wanderer", 1985, "Marvel")]
    self.assertEqual(best_volume(rs, "Sergio Aragones Groo the Wanderer", "1985", "Epic"), "2")
    self.assertIsNone(best_volume(rs, "Cheval Noir", "1989", "Dark Horse Comics"))
    self.assertEqual(best_volume(rs[:1], "Groo the Wanderer", None, None), "1")
```

- [ ] **Step 2: Run to verify they fail.** `…unittest tests.test_unmatched tests.<add_from_cv test module> -v` — Expected: FAIL (`unexpected keyword argument 'folder'`; `best_volume` missing).

- [ ] **Step 3: Implement.** `best_volume` scores name-key match (required), then start year equal, then publisher equal (case-folded, either containing the other), then more issues; ties keep ComicVine's order.

- [ ] **Step 4: Run to verify they pass.** Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add trades.py unmatched.py tests/
git commit -m "feat(unmatched): pick the likely ComicVine volume; add a series into a given folder"
```

---

### Task 4: `UnmatchedFolders` service and the four endpoints

**Files:**
- Modify: `unmatched.py`
- Modify: `server.py` (`make_server` gains nothing new: it already has `library`, `catalogue`, `editor`, `cv`, `feed`; routes go next to `/api/library/*` ~line 626; build the service once in `make_server`)
- Test: `tests/test_unmatched.py` (service over a real `Catalogue` + `LibraryIndex` in a temp folder, as `tests/test_library_index.py IndexCase` does), `tests/test_server.py` (routing with a fake service-level library)

**Interfaces:**
- Consumes: Task 1 `rematch`; Task 2 `folder_plan`, `order_plans`; Task 3 `best_volume`, `add_from_cv(folder=…)`; `Editor.set_series(cid, {"location": folder}) -> {"series", "batch"}` (raises `editing.EditError(status, msg)`); `LibraryIndex.unmatched()`, `.rows_for(cid)`, `.assign(path, cid, iid, annual)`; `Catalogue.comics_info()`, `.index_inputs()`.
- Produces: `class UnmatchedFolders(library, cat, editor, cv, roots_fn, feed=None)` with
  - `folders() -> dict` → `{"folders": [plan…]}` ordered;
  - `plan(folder: str, comic_id: str) -> dict` (raises `ValueError` → 400 when the folder has no unmatched files, `LookupError` → 404 for no such series);
  - `cv(folder: str) -> dict` → `{"results": [...], "best": volume_id | None}`, cached per `_key(folder)`; raises `comicvine.ComicVineBusy` / `ComicVineError` (→ 503 / 502), and a `RuntimeError` with the existing "needs a ComicVine key (Settings → Library)" words when `comicvine.ready(cv)` is false (→ 503);
  - `apply(body: dict) -> dict` → `{"ok": True, "matched": int, "left": [{"path", "reason"}], "batch": dict | None, "message": str}`; raises `ApplyError(status: int, message: str)`.
- Routes: `GET /api/library/folders`, `GET /api/library/folders/plan?path=&comic_id=`, `GET /api/library/folders/cv?path=`, `POST /api/library/folders/apply` with body `{path, action, comic_id?, volume_id?, format?, issues?}`.

`apply` steps by action (all under the folder's `_key`; first: if the folder has no unmatched files, `ApplyError(409, "Nothing left to match in that folder")`):
- `rematch`: `library.rematch(path)`.
- `link`: check the editor exists (`ApplyError(503, "Editing isn't set up")`); for each row of `library.rows_for(comic_id)` with an `issue_id`, `how` not `"assigned"`, and its folder not this one → `library.assign(row["path"], comic_id, row["issue_id"], row["annual"])`; then `editor.set_series(comic_id, {"location": path})` (EditError → `ApplyError(e.status, str(e))`); then `rematch`.
- `add`: `trades.add_from_cv(cv, cat, roots_fn(), volume_id, fmt, feed, folder=path)` (AddError → `ApplyError(e.status, str(e))`); then `rematch`. `message` is add_from_cv's.
- `files`: every `{path, comic_id, issue_id, annual}` is checked first (`library.row(_key(path))` exists and `cat.has_issue`), then all assigned; one bad item → `ApplyError(400, "<path>: <why>")` and nothing written.

- [ ] **Step 1: Write the failing tests**

```python
# service, real Catalogue + LibraryIndex over a temp library
def test_rematch_resolves_a_stale_folder(self):           # Providence-shaped
    r = svc.apply({"path": prov, "action": "rematch"})
    self.assertEqual((r["matched"], r["left"]), (3, []))

def test_link_pins_the_old_folders_matches_first(self):   # Invincible-shaped
    r = svc.apply({"path": sky, "action": "link", "comic_id": "INV"})
    self.assertEqual(cat.series_detail("INV")["location"], sky)
    self.assertEqual({x["how"] for x in ix.rows_for("INV") if x["path"].startswith(image)}, {"assigned"})
    self.assertTrue(r["batch"])                              # journaled: undo in Filing history
    ix.run_once()
    self.assertEqual(ix.status()["unmatched"], 0)             # neither folder's files became unmatched

def test_link_refused_leaves_the_folder(self):            # Review Focus 4
    class Refuses:
        def set_series(self, cid, body): raise EditError(409, "Series X (2001) already uses that folder")
    with self.assertRaises(ApplyError) as e:
        UnmatchedFolders(ix, cat, Refuses(), None, roots).apply({"path": sky, "action": "link", "comic_id": "INV"})
    self.assertEqual((e.exception.status, e.exception.message), (409, "Series X (2001) already uses that folder"))
    self.assertEqual(cat.series_detail("INV")["location"], image)   # pinned hand matches may stay: they are correct

def test_add_links_this_folder(self):                     # StubCV
    r = svc.apply({"path": groo, "action": "add", "volume_id": "2"})
    self.assertEqual(cat.series_detail("2")["location"], groo)
    self.assertEqual(r["matched"], 2)

def test_files_all_or_nothing(self):
    with self.assertRaises(ApplyError):
        svc.apply({"path": zot, "action": "files", "issues": [good, {"path": zot_x, "comic_id": "ZOT", "issue_id": "nope", "annual": 0}]})
    self.assertEqual(ix.status()["unmatched"], before)

def test_twice_is_409(self):                              # Review Focus 2
    svc.apply({"path": prov, "action": "rematch"})
    with self.assertRaises(ApplyError) as e:
        svc.apply({"path": prov, "action": "rematch"})
    self.assertEqual(e.exception.status, 409)

def test_cv_is_cached_and_keyless_is_clear(self):         # Review Focus 5
    svc.cv(groo); svc.cv(groo)
    self.assertEqual(stub.searches, 1)
    with self.assertRaises(RuntimeError):
        UnmatchedFolders(ix, cat, editor, None, roots).cv(groo)

# server routing (tests/test_server.py)
def test_folder_routes(self):  # GET folders 200 list; plan 400/404; cv 503 with no key; apply 409 passes status and message through
```

- [ ] **Step 2: Run to verify they fail.** `…unittest tests.test_unmatched tests.test_server -v` — Expected: FAIL (`UnmatchedFolders` missing; routes 404).

- [ ] **Step 3: Implement `UnmatchedFolders`, `ApplyError` in `unmatched.py`; routes in `server.py`** (a 503 "The library check isn't running" already guards `/api/library*` when `library` is None).

- [ ] **Step 4: Run to verify they pass.** Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add unmatched.py server.py tests/test_unmatched.py tests/test_server.py
git commit -m "feat(unmatched): folder plans and one-call apply: re-match, link (pinning old matches), add & link, files"
```

---

### Task 5: Page helpers in `static/js/work.js`

**Files:**
- Modify: `static/js/work.js`
- Test: `tests/js/work.test.mjs`

**Interfaces:**
- Produces (all pure):
  - `actionLabel(plan) -> string` — the Global Constraints words; `files` counts pairs with an `issue_id`.
  - `progressText(total, resolved, filesLeft) -> string` — "12 of 108 folders resolved · 1,560 files left".
  - `skipToEnd(plans, folder) -> plans` — a new array with that folder's plan moved last.
  - `previewRows(pairs, limit = 8) -> {rows, more}` — the first `limit` pairs (conflicts and unpaired first, then by name) and how many are hidden.
  - `keyAction(e) -> "next"|"prev"|"apply"|"skip"|"search"|null` — `j`, `k`, `Enter`, `s`, `/`; `null` when `e.target` is an `INPUT`, `SELECT` or `TEXTAREA`, or any of `ctrlKey`/`metaKey`/`altKey` is set.

- [ ] **Step 1: Write the failing tests**

```js
test("actionLabel", () => {
  assert.equal(actionLabel({action: "rematch"}), "Re-match");
  assert.equal(actionLabel({action: "link"}), "Link folder");
  assert.equal(actionLabel({action: "add"}), "Add & link");
  assert.equal(actionLabel({action: "files", pairs: [{issue_id: "a"}, {reason: "x"}]}), "Match 1 file");
});
test("progressText", () => assert.equal(progressText(108, 12, 1560), "12 of 108 folders resolved · 1,560 files left"));
test("skipToEnd", () => assert.deepEqual(skipToEnd([{folder: "a"}, {folder: "b"}, {folder: "c"}], "a").map(p => p.folder), ["b", "c", "a"]));
test("previewRows puts problems first and counts the rest", () => {
  const pairs = [...Array(10)].map((_, i) => ({path: "q:\\F\\x " + i + ".cbz", issue_id: "i" + i}));
  pairs[9] = {path: "q:\\F\\x 9.cbz", reason: "no issue number in the name"};
  const {rows, more} = previewRows(pairs);
  assert.equal(rows[0].reason, "no issue number in the name");
  assert.equal(more, 2);
});
test("keyAction ignores typing and modifiers", () => {
  assert.equal(keyAction({key: "j", target: {tagName: "DIV"}}), "next");
  assert.equal(keyAction({key: "j", target: {tagName: "INPUT"}}), null);
  assert.equal(keyAction({key: "Enter", ctrlKey: true, target: {tagName: "DIV"}}), null);
});
```

- [ ] **Step 2: Run to verify they fail.** `node --test tests/js/work.test.mjs` — Expected: FAIL (exports missing).
- [ ] **Step 3: Implement the five helpers in `static/js/work.js`.**
- [ ] **Step 4: Run to verify they pass.** Expected: PASS.
- [ ] **Step 5: Commit**

```bash
git add static/js/work.js tests/js/work.test.mjs
git commit -m "feat(unmatched): page helpers: action words, progress, skip, preview rows, keys"
```

---

### Task 6: The Unmatched page as a queue of folder cards

**Files:**
- Modify: `static/js/views/work.js` (`unmatched()`, ~lines 51–113; keep `matchForm` for single files)
- Modify: the stylesheet the work pages use (find `.frow` / `.match` with `grep -rn "\.frow" static`) for `.card`, `.card.current`, `.pairs`, `.conflict`
- Test: dev check (Task 7); helpers already tested in Task 5

**Interfaces:**
- Consumes: Task 4 routes; Task 5 helpers; existing `el`, `api`, `notice`, `openBtn`, `seriesLink`, `size`, `baseName`, `seriesList()` / `matchForm(f, row)`, `openAddSeries` (no longer needed on this page once `add` cards exist; leave the import only if still used).

Behaviour (copy fixed by the spec):
- Load `GET /api/library/folders`; `total` = folders at load; header note = `progressText(total, resolved, filesLeft)`.
- Each card: folder name (strong), path (muted), "`N` files"; suggestion line — `seriesLink(cid, "Name (Year)")` · publisher · "`paired` of `count` files pair", or for `add` the ComicVine best (see below); the preview table from `previewRows` (file name, `#n` or the reason, conflict marked) with an "all `count`" toggle when `more`; buttons: primary `actionLabel(plan)`, "Different series…", "Skip".
- The first card is `current` (class and `aria-current="true"`). `keydown` on `document` while the view is mounted → `keyAction`: next/prev move current and `scrollIntoView({block: "nearest"})`; apply clicks the primary; skip → `skipToEnd`, re-render order; search focuses the card's series box (opening "Different series…").
- When a card becomes current (or is opened) and its action is `add`, or its confidence is not `high`: `GET /api/library/folders/cv?path=` once per folder per visit (remember failures too). For `add`, the best volume fills the suggestion line ("Dark Horse Presents (1986) · Dark Horse · 157 issues on ComicVine") and a select of the other results; the primary posts `{action: "add", volume_id, format}` (format select as in `addseries.js`, default the result's `format`). For other actions a better ComicVine result is listed under "Different series…" only. A 503/502 shows its message in the card; the card stays usable.
- "Different series…" → the existing datalist input over `/api/shelf`; on change `GET /plan?path=&comic_id=` replaces the card's plan and preview.
- Apply → `POST /api/library/folders/apply`; button disabled while running; on success the card becomes one done line ("Providence V2015 → Providence (2015): 12 matched"), `resolved += 1` when `left` is empty, `filesLeft -= matched`, current moves to the next card; when `left` is non-empty the card stays with only those files, each with today's "Match to…" form. Errors show in the card.
- `files` cards: each unpaired row has "Match to…" (`matchForm`); the primary posts the paired rows as `issues`.
- Everything via `el()` / `textContent`; the cleanup returned by `render` removes the `keydown` listener.

- [ ] **Step 1: Implement the card queue in `unmatched()` as above.**
- [ ] **Step 2: Run `node --test tests/js/*.test.mjs`.** Expected: all PASS (no regressions).
- [ ] **Step 3: Commit**

```bash
git add static/js/views/work.js static/
git commit -m "feat(unmatched): folder cards with suggestion, preview and one-click apply; j/k/Enter/s keys"
```

---

### Task 7: Dev server wiring and the browser check

**Files:**
- Modify: `tools/devserver.py` (non-filing mode: build `Journal` over the copy with a `recycle` that raises `RuntimeError("the dev server never recycles real files")`, and an `Editor(cat, journal, lambda: tuple(cfg.library_roots), lambda: None)` so `link` works; `lib.rematch` needs no walk. ComicVine stays as it is — with no key, `add` cards show the "needs a key" message; check `add` with a stub by running the server test instead.)
- Modify: `docs/plans/2026-12-24-unmatched-folders.md` only to tick boxes.

- [ ] **Step 1: Wire the editor in non-filing mode** (keep `--filing` behaviour unchanged).
- [ ] **Step 2: Start the dev server over a scratch folder** (background): `PYTHONUTF8=1 D:\Programs\Python310\python.exe tools/devserver.py T:\AI\tmp\claude\s\956771503800\scratchpad\dev 8096`
- [ ] **Step 3: In the built-in browser, open `http://127.0.0.1:8096/#unmatched`** and check: cards ordered high first; Providence V2015 shows "Re-match" with 12 of 12 pairing and resolves in one click; progress text updates; `j`/`k`/`s`/`Enter` work and are ignored while typing in the series box; an Invincible-shaped `link` card says what stays matched and applies (then Filing history shows the folder edit with Undo); no console errors (`read_console_messages`).
- [ ] **Step 4: Run the full Python suite in the background** and `node --test tests/js/*.test.mjs`. Expected: all PASS.
- [ ] **Step 5: Commit**

```bash
git add tools/devserver.py docs/plans/2026-12-24-unmatched-folders.md
git commit -m "chore(devserver): folder edits over the scratch copy for the Unmatched page"
```
