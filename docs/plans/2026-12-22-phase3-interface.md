# Phase 3: Interface Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The app gets its own collection interface:
- a library home of series cards
- a cover gallery per series
- the work pages: Wanted, Upgrade, Dead ends, Unmatched, Duplicates, Variants
- Add series
- display fields you choose

The current finder becomes the Wanted and Upgrade pages, and works as it does now.

**Architecture:**
- **Server:**
  - **`covers.py`:** fetches each cover once into `data/covers/`. Sources, in order: the ComicVine URL, Mylar's series cover cache, and, as a last resort, the first page of your own file.
  - **`Catalogue`:** gains three read models: `shelf()` (one row per series with counts), `gallery()` (every issue of a series, with its status and best file) and `dead_ends()`.
  - **`server.py`:** serves these as JSON, plus covers, file download and open, ComicVine search, and Add series (through Mylar while the two run side by side).
- **Page:** plain ES modules under `static/js/`, routed by URL hash.
  - Pure logic (formatting, filters, fields, routes) lives in modules with no DOM, tested by `node --test`.
  - The existing finder JavaScript moves into `static/js/finder.js` unchanged in behaviour.

**Tech Stack:** Python 3.10 standard library; browser ES modules, no framework or build; Node 25 (`node --test`) for the pure page modules, no npm packages.

**Spec:** `docs/specs/2026-12-22-standalone-app-design.md`, section 5 (Interface), "Features carried over" (Bookshelf), build order phase 3.

## What the real data showed (2026-12-22)

- **Covers:**
  - All 29,445 Mylar issues have `ImageURL` (ComicVine, `scale_small`). Annuals have none.
  - All 1,324 series have `ComicImageURL`.
  - Mylar keeps 2,494 series covers in `Q:\Mylar3\cache\<ComicID>.jpg`.
  - The catalogue already has 15,322 `cover_url`s from the ComicVine top-up.
- **Mylar's cover host is dead:** `comicvine1.cbsistatic.com` fails its TLS check. The same path works under `https://comicvine.gamespot.com/a/uploads/`.
- **ComicVine sizes:**

  | Size | Pixels | Typical file |
  |---|---|---|
  | `scale_small` | 416×640 | 75 KB |
  | `scale_medium` | 624×960 | 147 KB |
  | `scale_large` | 832×1280 | 224 KB |
  | `original` | | 2.8 MB |

- **Scale:** the largest series has about 900 issues, and the library home has 1,324 cards.

## Global Constraints

- Standard library only in Python. Page: plain HTML, CSS and ES modules, no framework, no build step, no npm packages.
- Tests:
  - Python: `D:\Programs\Python310\python.exe -m unittest discover -s tests`
  - Page modules: `node --test tests/js/`
- Line endings:
  - **CRLF:** `mylar_api.py`, `tests/test_mylar_api.py`, `downloads.py`, `tests/fakes.py`.
  - **LF:** everything else, and all new files.
- **Side by side, read-only:** nothing renames, moves or deletes a library file, and `mylar.db` stays read-only. Add series goes through Mylar's API (`addComic`), and the catalogue picks the series up on its next sync.
- **Every value from the data is set with `textContent`** or an attribute, never `innerHTML`. This covers series names, file names, tags and anything else from the catalogue, the disk or ComicVine.
- Secrets (the ComicVine key, Mylar's key, passwords) never appear in a response, a log line or an error.
- `/api/file` and `/api/open` only accept paths that are rows of the library index.
- Cover cache: `data/covers/` (git-ignored). Files are written to a temp name and then `os.replace`d.

## Rulings made while planning

1. **Add series while side by side** calls Mylar's `addComic` with the ComicVine volume ID. The app's catalogue deletes series Mylar doesn't have, so adding only to our catalogue would vanish at the next sync. *Cost if wrong:* none until the switchover, when this switches to our own catalogue.
2. **Settings in this phase are display fields only**, plus a read-only view of the library roots and whether a ComicVine key is set. Sources, scoring, naming and switchover settings come with phases 4 and 5. *Cost if wrong:* those are still edited in `config.ini` until then.
3. **Covers for grid and cards** are `scale_small` (416×640, sharp up to about 208 px wide on a 2× screen). The **lightbox** uses `scale_large`. Any ComicVine URL is rewritten to the size wanted, and the dead host is rewritten to `comicvine.gamespot.com/a/uploads/`. *Cost if wrong:* soft covers at the largest slider setting.
4. **A cover from your own file** is the fallback, used only when the catalogue has no URL (mostly annuals). It's the first image in the archive, served as it is (no resizing in the standard library), and cached under the `file` size.
5. **Series covers:**
   1. Mylar's cache file `Q:\Mylar3\cache\<ComicID>.jpg`, found next to `mylar.db`
   2. then `series.cover_url` (Mylar's `ComicImageURL`)
   3. then the cover of the series' first issue
6. **Library home counts:**
   - **total:** the series' released issues. Not-yet-out ones are excluded, deleted annuals are excluded, and annuals count only when annuals are on.
   - **have:** issues with a matched file that isn't a variant.
   - **digital %:** had issues with at least one digital copy, as a share of have.
   - **Before the first index pass**, have comes from Mylar's record, as it does in phase 2.
7. **Issue statuses in the gallery:**

   | Status | When |
   |---|---|
   | `Have digital` | has a matched digital copy |
   | `Have scan` | only scan copies |
   | `Have` | copies, all of unknown kind |
   | `Not out yet` | release date after today |
   | `Dead end` | as in phase 2 |
   | `Missing file` | as in phase 2 |
   | `Wanted` | |
   | `Skipped` | |
   | `Archived` | |
   | `Ignored` | |

   An issue's **best file** is a digital one, then the tallest, then the largest.
8. **"Source"** as a display field shows the catalogue's source (`mylar` or `comicvine`) until phase 4 records where each download came from.
9. **The queue panel** shows on every page, on the right. The activity pane stays at the bottom.
10. **Open** starts the file in its default program on this machine (`os.startfile`). That's safe only because the server binds `127.0.0.1`. **Download** streams the file. Both refuse any path that isn't in the index.
11. **The server sets content types itself** for `.html`, `.js`, `.css`, `.svg`, `.json`, `.jpg` and `.png`. Python's `mimetypes` on Windows reads the registry, which can map `.js` to `text/plain`, and browsers then refuse to run the module.

## Review Focus

1. **ComicVine or its CDN down, slow or returning HTML instead of an image.** Expected: the cover request returns 404 within 15 s, the page shows the numbered placeholder, the failure is remembered for 10 minutes so the same cover isn't refetched on every scroll, and no worker thread hangs. Tested in Task 2 (`test_fetch_failure_is_remembered`, `test_not_an_image`).
2. **Many requests for the same cover at once** (a 900-issue gallery scrolled fast, or two tabs). Expected: one fetch per cover, and no half-written file ever served. Tested in Task 2 (`test_concurrent_requests_fetch_once`).
3. **Path abuse:** `/api/file`, `/api/open` and `/api/cover` with `..`, a path outside the index, or an unknown ID. Expected: 404, and the file never read. Tested in Task 4 (`test_file_only_for_indexed_paths`).
4. **Hostile or odd text** in series names, file names and tags (`<img src=x onerror=…>`, quotes, non-ASCII, empty names). Expected: shown as text. Tested in Task 5 (`node: el never parses HTML`) and pinned by the constraint above; reviewers grep for `innerHTML`.
5. **The index not run yet** (straight after a restart, or a failed first pass). Expected: the home page, the gallery and the work pages still load, from Mylar's record where the index has no answer, and show "Library index: first pass running". Tested in Task 1 (`test_shelf_before_index`) and Task 4 (`test_pages_before_index`).

---

### Task 1: Catalogue read models

**Files:**
- Modify: `store.py` (migration v4), `catalogue.py`
- Test: `tests/test_catalogue.py`, `tests/test_store.py`

**Interfaces:**
- Produces:
  - **Migration v4:** `alter table series add column cover_url text;`
  - **`sync_from_mylar`** also copies:
    - Mylar `comics.ComicImageURL` into `series.cover_url`
    - `issues.ImageURL` into `issues.cover_url`

    In both cases only into an empty `cover_url`, as the ComicVine top-up does, so neither overwrites the other. If Mylar's columns are missing (the test fixture), they're skipped.
  - **`Catalogue.shelf(today: str, annuals_on: bool) -> list[dict]`**, one dict per series:
    `comic_id, name, year, publisher, status, total, have, digital, wanted, scans, ongoing`
    - `have`, `digital` and `total` follow ruling 6.
    - `wanted` counts statuses `Wanted` and `Missing file`, as `list_series` does.
    - `scans` is the number of had issues whose every copy is a scan.
    - `ongoing` is true when any issue is dated within `ONGOING_WINDOW` days of today.
  - **`Catalogue.gallery(comic_id, today, annuals_on, now=None) -> list[dict]`**, every issue of the series in order (issues, then annuals when on; never deleted annuals):
    `issue_id, comic_id, annual, number, year, cover_date, release_date, status, retry_after, source, files, best, variants`
    - `files` is a list of `dict(path, kind, height, grp, tags, size)`, non-variant files only.
    - `best` is ruling 7's best file, or None.
    - `variants` is a count.
    - `status` follows ruling 7.
  - **`Catalogue.dead_ends(today, annuals_on, now=None) -> list[dict]`:** every dead end in every series, with `comic_id, series, issue_id, annual, number, year, retry_after, searched` (the number of searches).
  - **`Catalogue.issue_cover_url(comic_id, issue_id, annual)`** and **`Catalogue.series_cover_url(comic_id)`:** a stored URL, or None.
  - **`Catalogue.settings_get(key, default)`** and **`settings_set(key, value)`:** JSON values in `meta` under `setting:<key>`.

- [ ] **Step 1: Write the failing tests.** Extend `make_fixture_db`'s Mylar tables locally in the test with `ImageURL` and `ComicImageURL` (an `alter table` in the test, so other fixtures stay as they are).
  - `TestShelf`:
    - `test_shelf_counts`: with an index holding a1 (digital) and b1 (scan), check A's and B's `total, have, digital, wanted, scans`. Work the expected numbers out from the fixture and write them into the test. a4 isn't counted because it isn't out; aa2 isn't counted because it's deleted; an issue with no date counts as out.
    - `test_shelf_before_index`: have comes from Mylar.
    - `test_ongoing`
  - `TestGallery`:
    - `test_statuses`: every status in ruling 7 appears for a fixture row built to produce it.
    - `test_best_file`: digital beats a taller scan; among scans the tallest wins.
    - `test_variants_counted_not_listed`
    - `test_deleted_annual_never_listed`
  - `TestDeadEndsList`: `test_lists_across_series`.
  - `TestCovers`:
    - `test_sync_copies_cover_urls_into_empty_only`
    - `test_series_cover_url`
  - `TestSettings`: `test_round_trip_and_default`.
  - `test_store`: `test_v4_series_cover_url`.
- [ ] **Step 2: Run them and see them fail.**
- [ ] **Step 3: Implement.** Status and best-file logic go in a pure helper `_issue_view(row, files, dead, today)` so `gallery` and `shelf` share it.
- [ ] **Step 4: Run them and see them pass, then run the full suite.**
- [ ] **Step 5: Commit** with the message `feat: catalogue read models for the library home, gallery and dead ends`.

---

### Task 2: Covers

**Files:**
- Create: `covers.py`, `tests/test_covers.py`
- Modify: `library.py` (`cover_image`), `.gitignore` (`data/covers/`)
- Test: `tests/test_library.py`

**Interfaces:**
- Consumes: `Catalogue.issue_cover_url`, `series_cover_url`, `gallery` (for a series' first issue, and for the file fallback), and the library index rows (`best["path"]`).
- Produces:
  - **`library.cover_image(path) -> bytes | None`:** the first image of a `.cbz` or `.cbr`, at most 20 MB.
    - The first image is the first name in sorted order that matches `IMAGE`.
    - For `.cbz`, use `zipfile`.
    - For `.cbr`, list names with the existing RAR header reader and fall back to `unrar lb`, then take the whole file from `unrar p`.
    - Returns None on any failure.
  - **`covers.cv_url(url, size) -> str`:** rewrites `/uploads/<any size>/` to `/uploads/<size>/`, and the hosts `comicvine1.cbsistatic.com` and `comicvine.gamespot.com/a` to `https://comicvine.gamespot.com/a/uploads/...`. A URL it doesn't recognise is returned unchanged.
  - **`class Covers(cat, cache_dir, mylar_cache_dir=None, fetch=None, read_file=library.cover_image, clock=time.time)`:**
    - `fetch(url) -> bytes` defaults to `urllib`: 15 s timeout, User-Agent `mylar-airdcpp/1.0`.
    - `issue(comic_id, issue_id, annual, size) -> str | None`: the cached file path. `size` is `"small"` or `"large"`. The order is: the cache, then the catalogue URL (via `cv_url`), then the best file's `cover_image` (cached as `file`).
    - `series(comic_id) -> str | None`: ruling 5.
    - **Bytes count as an image** only if they start with a JPEG, PNG, GIF or WebP signature. Anything else counts as a failure.
    - **Failures** are remembered per key for `RETRY_AFTER = 600` seconds.
    - **One fetch per key at a time:** a per-key lock, and a second caller waits for the first's result.
    - **Cache layout:** `cache_dir/<size>/<comic_id>/<issue_id>-<annual>.<ext>` and `cache_dir/series/<comic_id>.<ext>`, written to a temp name and then replaced.

- [ ] **Step 1: Write the failing tests.**
  - `test_cv_url_rewrites`: the dead host, every size segment, and an unknown URL kept as it is.
  - `test_fetch_once_then_cache`: the second call doesn't fetch.
  - `test_not_an_image`: an HTML reply gives None and isn't cached.
  - `test_fetch_failure_is_remembered`: the clock advances 599 s, then 601 s.
  - `test_concurrent_requests_fetch_once`: 8 threads, and a fetch that waits on a barrier, give exactly 1 fetch and the same path for all 8.
  - `test_file_fallback_when_no_url`
  - `test_series_prefers_mylar_cache`
  - `test_series_falls_back_to_first_issue`
  - `test_library.py`:
    - `test_cover_image_cbz_first_sorted`
    - `test_cover_image_unreadable_is_none`
    - `test_cover_image_cbr` (reuse the RAR4 stored-page fixture builder in that file)
- [ ] **Step 2: Run them and see them fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run them and see them pass.**
- [ ] **Step 5: Commit** with the message `feat: covers fetched once into data/covers, with fallbacks`.

---

### Task 3: ComicVine search and Mylar add

**Files:**
- Modify: `comicvine.py`, `mylar_api.py` (CRLF)
- Test: `tests/test_comicvine.py`, `tests/test_mylar_api.py` (CRLF)

**Interfaces:**
- Produces:
  - **`ComicVine.search_volumes(name, limit=20) -> list[dict(volume_id, name, start_year, publisher, issues, cover_url)]`:**
    - Calls `search` with `resources=volume`, `query=name` and `field_list=id,name,start_year,publisher,count_of_issues,image`.
    - `cover_url` is `image.small_url`.
    - The call goes through `_get`, so it shares the hourly budget and is redacted.
  - **`ComicVine._get` takes a lock**, because the refresh thread and the web threads now share one client.
  - **`MylarApi.add_comic(comic_id) -> str`:** `cmd=addComic&id=<comic_id>`. Raises `MylarApiError` unless the JSON says `success: true`.

- [ ] **Step 1: Write the failing tests.**
  - `test_search_volumes_shape`
  - `test_search_volumes_redacts_key_in_errors`
  - `test_get_is_thread_safe`: 4 threads × 5 calls against a fake fetch, with every gap respected.
  - `test_add_comic_ok_and_refused`
- [ ] **Step 2: Run them and see them fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run them and see them pass.**
- [ ] **Step 5: Commit** with the message `feat: ComicVine volume search and Mylar addComic`.

---

### Task 4: Server endpoints

**Files:**
- Modify: `server.py`, `library_index.py` (duplicate scores only)
- Test: `tests/test_server.py`, `tests/test_library_index.py`

**Interfaces:**
- **`make_server(..., covers=None, cv=None)`.** `main()` builds `Covers(cat, HERE/data/covers, mylar_cache_dir=<folder of cfg.mylar_db>/cache)` and passes the ComicVine client.
- **New routes:**

  | Route | Answer |
  |---|---|
  | `GET /api/shelf` | `{"series": cat.shelf(...), "publishers": [sorted distinct], "index": library.status()["state"] if library else None}` |
  | `GET /api/series/<id>/gallery` | `{"series": <the shelf row>, "issues": cat.gallery(...)}`; 404 for an unknown series |
  | `GET /api/dead-ends` | `{"issues": cat.dead_ends(...)}` |
  | `GET /api/cover/issue/<comic_id>/<issue_id>?annual=0&size=small` | the image bytes with their type, or 404 |
  | `GET /api/cover/series/<comic_id>` | the image bytes with their type, or 404 |
  | `GET /api/file?path=` | 200 with `Content-Disposition: attachment; filename*=UTF-8''<quoted basename>`, streamed in 1 MB chunks |
  | `POST /api/open {path}` | `os.startfile`, injectable as `open_file` for tests → `{"ok": true}` |
  | `GET /api/cv/search?q=` | `{"results": [... with in_catalogue: bool]}`; 503 without a key; 400 for a query under 2 characters |
  | `POST /api/series/add {volume_id}` | `mylar.add_comic` → `{"ok": true, "message": ...}`; 502 with Mylar's refusal |
  | `GET /api/settings` | `{"display": cat.settings_get("display", DISPLAY_DEFAULT), "fields": FIELDS, "library_roots": [...], "comicvine": bool}` |
  | `POST /api/settings {display}` | validates and saves; 400 for an unknown field name |

  - `/api/file` and `/api/open` look the path up in the index rows (`_key` match) and return 404 for any path that isn't there.
  - `FIELDS = ["number", "year", "cover_date", "tags", "group", "height", "source", "size"]`.
  - `DISPLAY_DEFAULT = {"cards": ["number", "year", "group", "height"], "list": ["number", "year", "cover_date", "group", "height", "size", "tags"]}`.
- **`LibraryIndex.duplicates()`** gains a `score` per file (`matcher.pick_points` on its name with `config.SCORING_DEFAULTS`, plus 1 per 100 px of height) and a `best` path. Report only.
- **Static content types:** set explicitly (ruling 11).

- [ ] **Step 1: Write the failing tests** (`test_server.py`, using `FakeCovers` and `FakeCV`):
  - `test_shelf`
  - `test_gallery_and_404`
  - `test_dead_ends_page`
  - `test_cover_served_with_type`
  - `test_cover_404`
  - `test_file_only_for_indexed_paths`: an indexed path gives 200 and its bytes; `..`, an unknown path and an empty path give 404.
  - `test_open_only_for_indexed_paths`
  - `test_cv_search_marks_catalogue_and_needs_key`
  - `test_add_series`
  - `test_settings_round_trip_and_validation`
  - `test_js_served_as_javascript`
  - `test_pages_before_index`: `/api/shelf` and the gallery answer with no library rows.
  - `test_no_secrets_in_new_routes`: extend the existing secret check to every new route's response.
  - `test_library_index.py`: `test_duplicate_scores_prefer_digital`.
- [ ] **Step 2: Run them and see them fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run them and see them pass, then run the full suite.**
- [ ] **Step 5: Commit** with the message `feat: endpoints for the library home, gallery, covers, files, search and settings`.

---

### Task 5: Page shell and modules

**Files:**
- Create:
  - `static/app.css`
  - `static/js/core.js` (DOM helpers: `$`, `el`, `api`, `store`)
  - `static/js/format.js` (pure: `size`, `ago`, `day`)
  - `static/js/route.js` (pure: `parse(hash) -> {view, params}`, `href(view, params)`)
  - `static/js/main.js` (router, nav, health, queue, activity)
  - `static/js/finder.js` (today's series table, search, job view and picks, moved as they are)
  - `tools/devserver.py` (not tested): `make_server` on port 8096 over a copy of `data/app.db` (made with the SQLite backup API into the scratchpad). It uses a fake runner, a fake download manager, `FakeAir` reporting `ok`, a `LibraryIndex` loaded from that copy without starting its thread, and real `Covers` writing to the scratchpad. It never starts the refresh, search or download threads, so it can't touch AirDC++, Mylar or the live database.
  - `tests/js/format.test.mjs`, `tests/js/route.test.mjs`, `tests/js/core.test.mjs`
- Modify: `static/index.html` (it becomes the shell: header with nav, `#view`, queue panel, activity pane, and `<script type="module" src="/static/js/main.js">`)

**Interfaces:**
- **Routes:** `#/` (library home), `#/series/<comic_id>`, `#/wanted`, `#/all`, `#/upgrade`, `#/dead-ends`, `#/unmatched`, `#/duplicates`, `#/variants`, `#/settings`.
  - `#/wanted?series=<id>&issues=<id,id>` opens that series in the finder and starts a search for those issues. The gallery's Search button uses it.
  - An unknown route goes to `#/`.
- **Views** are modules exporting `render(root, params) -> cleanup | undefined`. `main.js` calls the previous view's cleanup before the next one renders.
- **`finder.js`** exports `render(root, {mode, series, issues})`. Everything it does today (modes, Auto-download, Smart Search, the range prompt, job polling, picks, dead-end skipping, the library line) keeps working.

- [ ] **Step 1: Write the failing tests** (node):
  - `format.test.mjs`: `size(0)`, `size(1536)`, `size(5e9)`; `ago` for 2 s, 15 min, yesterday, older; `day(epoch)`.
  - `route.test.mjs`: parse and href round-trip for every route; an unknown route gives `{view: "home"}`; params are decoded.
  - `core.test.mjs`: "el never parses HTML", using a minimal fake `document`: `el("span", {text: "<img src=x>"})` sets `textContent`, and an attribute value is never turned into HTML. Run it with a stub `globalThis.document`.
- [ ] **Step 2: Run them and see them fail.** Run `node --test tests/js/`. Expected: module not found.
- [ ] **Step 3: Implement.** Move the code rather than rewriting it. Check the move afterwards with `grep -c innerHTML static/js/*.js`, which should give 0.
- [ ] **Step 4: Run `node --test tests/js/` and the Python suite.** Then run `tools/devserver.py` in the background and open `http://127.0.0.1:8096/#/wanted` in the built-in browser. Check that a series opens and a search starts against the fake runner, and that the queue and activity panes draw. The browser checks in Tasks 6–9 use this same dev server.
- [ ] **Step 5: Commit** with the message `refactor: page split into modules with routes; finder unchanged`.

---

### Task 6: Library home and Add series

**Files:**
- Create: `static/js/views/home.js`, `static/js/shelf.js` (pure: `filterSeries(rows, f)`, `sortSeries(rows, key, dir)`, `countLine(row) -> "412/850 · 61% digital"`), `tests/js/shelf.test.mjs`
- Modify: `static/app.css`

**Interfaces:**
- **Filters** `f = {q, publisher, run: "any" | "ongoing" | "ended", wanted: bool, scans: bool}`.
  - `q` matches name or publisher, ignoring case and accents (`normalize("NFD")`, stripping marks).
  - The filters are kept in `localStorage`.
- **Card:**
  - the cover `<img loading="lazy" src="/api/cover/series/<id>">`, with a placeholder of initials on error
  - the name and year
  - `countLine`
  - small badges for Wanted and scans
  - Clicking it goes to `#/series/<id>`.
- **Add series:** a button opens a dialog with a name box. It calls `/api/cv/search`, and each result shows its cover, name, year, publisher and issue count. A result shows "In library" when it's already in the catalogue; otherwise it has an "Add" button that calls `/api/series/add` and says "Added to Mylar — it appears here within 2 minutes".
- **`countLine`:**
  - `"412/850 · 61% digital"`
  - `"0/12"` when have is 0
  - `"12/12 · 100% digital"`
  - Percentages are rounded down, so 99.6% shows as 99%, never 100% when one is missing.

- [ ] **Step 1: Write the failing tests:** `shelf.test.mjs` covers each filter alone and combined, accent-insensitive search, every sort key, and the `countLine` cases above.
- [ ] **Step 2: Run them and see them fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run the tests, then check it in the built-in browser against the scratch server:** the cards draw, the filters narrow them, and Add series lists results.
- [ ] **Step 5: Commit** with the message `feat: library home with series cards, filters and Add series`.

---

### Task 7: Series gallery

**Files:**
- Create: `static/js/views/series.js`, `static/js/fields.js` (pure: `FIELDS`, `fieldValue(issue, name)`, `badges(issue)`, `visible(issues, showMissing)`), `tests/js/fields.test.mjs`
- Modify: `static/app.css`

**Interfaces:**
- **Header:** cover, name, year, publisher, `countLine`, a grid/list toggle, a "Show missing" toggle and a size slider (120–320 px, top right). All three are kept in `localStorage`.
- **Grid card:**
  - the cover `/api/cover/issue/...?size=small`, faded (`opacity: .35`) when not had
  - the display fields chosen for cards
  - badges from `badges(issue)`: `digital`, `scan 1450px`, `wanted`, `missing file`, `dead end · 5 Jan`, `not out yet`, and `3 variants`, which opens a popover listing that issue's variants from `/api/library/variants?comic_id=`
- **Buttons on a card:** Open and Download when had; Search when Wanted, Missing file or Dead end, which goes to `#/wanted?series=<id>&issues=<issue_id>`.
- **Lightbox:** click a cover. It shows `size=large`, and ← → move through the visible issues, Esc closes it and Home/End jump. The same fields and buttons appear in it.
- **List view:** a table with the chosen list columns, sortable by clicking a header.
- **`fieldValue`:**
  - `height` gives `"1450 px"`
  - `size` gives the `size()` text
  - `tags` gives `", "`-joined tags
  - `group` gives `best.grp`
  - `source` gives `issue.source`
  - a missing value gives `""`

- [ ] **Step 1: Write the failing tests:** `fields.test.mjs` covers `fieldValue` for every field with and without a best file, `badges` for every status in ruling 7's table, and `visible` with the toggle on and off.
- [ ] **Step 2: Run them and see them fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run the tests, then check in the browser:**
  - a 900-issue series scrolls smoothly
  - lazy covers load as they come into view
  - the keyboard works in the lightbox
  - the Search button lands in the finder with that issue searching
- [ ] **Step 5: Commit** with the message `feat: series cover gallery with lightbox, badges and list view`.

---

### Task 8: Work pages

**Files:**
- Create: `static/js/views/work.js` (Dead ends, Unmatched, Duplicates, Variants), `static/js/work.js` (pure: `groupByFolder(files)`, `groupBySeries(rows)`), `tests/js/work.test.mjs`

**Interfaces:**
- **Dead ends:** a table of series, number, last search count and retry date, with a "Search now" button (finder link) per row and one per series.
- **Unmatched:** grouped by folder, with the reason. Per file there's a "Match to…" form: pick a series (typeahead over `/api/shelf`), then an issue (from its gallery) and the annual tick; it calls `/api/library/assign`. For a folder whose reason is "folder isn't a series" there's an "Add series" button, which opens Task 6's dialog with the folder name filled in.
- **Duplicates:** each issue as side-by-side cards of its files: kind, height, group, size, tags and score, with the `best` one marked "would keep". The text says plainly: "Report only — nothing is deleted while Mylar runs alongside."
- **Variants:** grouped by series and issue, with the label, size and path, and an Open button.

- [ ] **Step 1: Write the failing tests** for `groupByFolder` and `groupBySeries` (ordering, empty input, non-ASCII folder names).
- [ ] **Step 2: Run them and see them fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run the tests, then check each page in the browser against the scratch server.**
- [ ] **Step 5: Commit** with the message `feat: dead ends, unmatched, duplicates and variants pages`.

---

### Task 9: Settings: display fields

**Files:**
- Create: `static/js/views/settings.js`
- Modify: `static/js/views/series.js` (reads the setting)

**Interfaces:**
- **Two ordered pick lists**, "On cover cards" and "List columns", over `FIELDS`. Each has add, remove and up/down buttons (no drag and drop). Saving posts `/api/settings`.
- A read-only block shows the library roots in use and "ComicVine key: set / not set".
- The gallery reads `/api/settings` once per visit.

- [ ] **Step 1:** There's no new pure logic; `fields.js` already covers rendering. Add `test_settings_round_trip_and_validation` coverage for reordering in `test_server.py` if not already there.
- [ ] **Step 2: Implement.**
- [ ] **Step 3: Check in the browser:** a change shows in the gallery cards and list straight away.
- [ ] **Step 4: Commit** with the message `feat: display fields setting`.

---

### Task 10: Live check

**Files:** none committed.

- [ ] **Step 1: Stop the dev server,** then restart the finder after checking `/api/activity` for running searches and downloads, and asking Frank if any are running.
- [ ] **Step 2: In the built-in browser:**
  - **Home:** 1,324 cards, the filters work, and a known series' count line matches the catalogue.
  - **Gallery:** Batman (1940) with about 900 issues loads in under 3 s before covers. Covers fill in from the ComicVine CDN and are fast on a second visit. An annual without a URL shows its file's first page.
  - **Lightbox:** keyboard works.
  - **Search button:** reaches the finder.
  - **Work pages:** each one lists real rows. Captain America (1968)'s files are matched, and Invincible's Skybound files are in Unmatched with "folder isn't a series".
  - **Add series:** a ComicVine search for "Invincible" lists CV 17993 as not in the library. Don't press Add.
- [ ] **Step 3: Report to Frank:**
  - screenshots of the home page, a gallery and the lightbox
  - cover cache size after browsing
  - anything that felt slow
