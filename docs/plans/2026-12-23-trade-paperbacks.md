# Trade paperbacks Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Trade paperbacks and other collected editions are first-class: a format per series, trade-aware search,
matching, filing and naming, and a Trades strip on each series page.

**Architecture:** A `format` on each series (store migration 7) drives everything. The matcher gains one entry
point, `matcher.judge(name, issue, sources, free_slots)`, that reads a file name the way the issue's format needs
and is used by search, filing and the library index. A new `trades.py` holds the pure trade logic (format guess,
parent names, ComicVine lookup filter, trade file names) plus the shared "add a series from ComicVine" step.

**Tech Stack:** Python 3.10 standard library, SQLite, plain ES modules; `unittest`; `node --test`.

**Spec:** `docs/specs/2026-12-23-trade-paperbacks-design.md` (commit a04d6ed).

## Global Constraints

- `mylar.db` is read-only (opened `mode=ro`); only `data/app.db` is written.
- Single-issue series (`format = 'issues'`) keep today's matching exactly, except uninversion.
- Formats: `issues` (default), `trade`, `oneshot`, `gn`, `hc`. Collected = `trade`, `gn`, `hc`.
- Mylar `Type` map: `TPB`→trade, `GN`→gn, `HC`→hc, `One-Shot`→oneshot, anything else→issues; source `mylar`.
- `format_source` `you` is never overwritten by an import or a ComicVine refresh.
- `TRADE_MARKER_BONUS = 15`; `TRADE_BARE_YEAR_TOLERANCE = 1`; `YEAR_TOLERANCE` stays 2.
- Trades setting values `off`, `show` (default), `collect`; format and trades edits are journalled series edits,
  position 3 only.
- Trade file names: `<series> Vol. <nn>` (numbered run); `<parent> - <subtitle>` or `<parent> Vol. <nn> -
  <subtitle>` (one-book). A colon becomes " - ". Volume numbers two digits.
- ComicVine trade lookups ride `CatalogueRefresh`, never a page view.
- The ComicVine format guess runs when a series is added (Add series, or Collect adding a trade). It doesn't run on
  the routine refresh: that pass fetches issues only, and every existing series already has a format from Mylar
  (spec section 1 narrowed; agreed at plan review).
- No `innerHTML` in `static/js` (the count stays 0). Files keep their line endings (CRLF list in the ledger).
- The working tree holds uncommitted rename/logo/queue changes (README.md, server.py, static/app.css,
  static/index.html, static/js/main.js, static/*.png, static/favicon.ico). Work in a worktree cut from master so
  they're neither depended on nor committed.

## Review Focus

1. A Mylar `Type` that's wrong (The New Mutants (1983) as TPB, 107 single issues): its single-issue files
   (`The New Mutants 005 (1983).cbr`) still match, by the bare-number rule within one year. Test in Task 2.
2. A one-book trade whose subtitle is a common phrase ("The Expanse: Origins"): `Origins (2018)` matches only with
   the year; `Origins 001 (2011)` doesn't. Test in Task 2.
3. Two candidate parents across eras (Batman (1940) and Batman (2016)) for "Batman: Rebirth Deluxe Edition" (2017):
   the 2016 run wins. Test in Task 6.
4. A numbered trade run and the single run of the same name (The Walking Dead (2003) issues vs (2004) trades):
   `The Walking Dead 005 (2004)` doesn't match trade #5 dated 2006. Test in Task 2.
5. ComicVine rate limit: the trades lookup takes at most `TRADES_PER_PASS` (5) series per refresh pass and stops
   on `ComicVineBusy` without marking anything checked. Test in Task 6.

---

### Task 1: Format storage and the Mylar import

**Files:**
- Modify: `store.py` (migration 7), `catalogue.py`, `server.py` (startup), `mylar_db.py` if a read helper fits there
- Test: `tests/test_catalogue.py`, `tests/test_store.py` (or wherever migrations are tested)

**Interfaces:**
- Produces: columns `series.format text not null default 'issues'`, `series.format_source text`,
  `series.trades text not null default 'show'`, `series.trades_checked_at real`, `issues.trade_volume integer`;
  tables `series_trades(comic_id, volume_id, name, start_year, issues, cover_url, primary key(comic_id, volume_id))`
  and `hidden_trades(comic_id, volume_id, primary key(comic_id, volume_id))`.
- Produces: `Catalogue.import_formats(mylar_path: str) -> int` (series updated; raises `CatalogueError` if mylar.db
  can't be read); meta key `formats_imported`.
- Produces: `series_detail()` and `shelf()` rows gain `format` and `trades`; `COLLECTED = ("trade", "gn", "hc")`
  in `catalogue.py`.

- [ ] **Step 1: Write failing tests** — `TestFormats`:
  - `test_import_maps_mylar_types`: fake mylar.db with types TPB, GN, HC, One-Shot, Print, Digital, NULL → trade,
    gn, hc, oneshot, issues, issues, issues; `format_source == "mylar"`; returns 7.
  - `test_import_skips_series_you_set`: a row with `format_source = 'you'` keeps its format.
  - `test_import_runs_on_an_edited_catalogue`: with meta `setting:catalogue_edited` set, import still writes formats
    and nothing else changes (compare a name and a status before and after).
  - `test_missing_mylar_db_raises`: `CatalogueError`.
  - `test_detail_and_shelf_carry_format_and_trades`: defaults `issues`, `show`.
- [ ] **Step 2: Run** `PYTHONUTF8=1 python -m unittest tests.test_catalogue.TestFormats` — Expected: FAIL
  (no column format / no method).
- [ ] **Step 3: Implement** migration 7 and `import_formats` (read `ComicID, Type` with `mode=ro`, one `_write`
  updating rows whose `format_source` is null or `mylar`). In `server.main`, after the catalogue is built: if meta
  `formats_imported` is unset, call it; on success set the meta and add a catalogue feed line "Formats read from
  Mylar for N series"; on `CatalogueError` add one feed line "Couldn't read formats from Mylar: …" and leave the
  meta unset.
- [ ] **Step 4: Run** the module, then `tests.test_catalogue tests.test_server` — Expected: PASS.
- [ ] **Step 5: Commit** `feat: a format per series, read once from Mylar`.

### Task 2: The matcher reads trades

**Files:**
- Modify: `matcher.py`
- Test: `tests/test_matcher.py` (CRLF)

**Interfaces:**
- Produces: `uninvert(name: str) -> str` ("Gwenpool, The Unbelievable" → "The Unbelievable Gwenpool"; also ", A"
  and ", An"; applied to the part before the first ":" or " - "); `normalise_series` calls it first.
- Produces: `parse_trade(filename: str) -> TradeParsed | None`, dataclass `TradeParsed(head: str, tail: str,
  number: str | None, marked: bool, year: int | None, tags: list, raw: str)`. Marker regex (case-insensitive):
  `\b(?:vol(?:ume)?\.?|v|tpb|book)\s*(\d{1,3})\b`. `head` is the text before the marker (or before a trailing
  plain number when unmarked), `tail` the text after the marker and a following " - "; both drop the words TPB, HC,
  GN, OGN, Omnibus, Deluxe Edition, Collection. `number` is the marker's (or trailing plain) number normalised.
- Produces: `judge(name: str, issue: dict, sources: int, free_slots: int) -> tuple[int | None, int | None]`:
  `(score or None, trade volume or None)`. `issue` keys used: `series`, `number`, `year`, `volume`, `format`
  (default `issues`), `count` (issues in the series, default many). `issues` format → today's `score(...)`.
- Produces: `TRADE_MARKER_BONUS = 15`, `TRADE_BARE_YEAR_TOLERANCE = 1`; `score`'s point rules move to
  `_points(tags, year_off, sources, free_slots)` so `judge` reuses them; `TRADE_PENALTY` applies only to `issues`.

Rules for `judge` (spec section 2):
- oneshot: `normalise(head + tail) == normalise(series)` and number is None or "1".
- collected, `count > 1`: `normalise(head) == normalise(series)` and number equal; marked → within
  `YEAR_TOLERANCE`, +`TRADE_MARKER_BONUS`; unmarked → file year known and within `TRADE_BARE_YEAR_TOLERANCE`.
- collected, `count == 1`, series "Parent: Subtitle": match when `normalise(head + " " + tail) ==
  normalise(series)`; or, with no parent text, `normalise(head) == normalise(subtitle)` and year within
  `YEAR_TOLERANCE`. Returns the marker number as the trade volume.

- [ ] **Step 1: Write failing tests** — `TestTrades`, with `LOST = dict(series="The Unbelievable Gwenpool: Lost In
  The Plot", number="1", year=2018, format="trade", count=1)` and `TWD5 = dict(series="The Walking Dead",
  number="5", year=2006, format="trade", count=32)`:
  - the three Gwenpool names from the issue (`Gwenpool, The Unbelievable Vol. 05 - Lost In The Plot (2018)
    (digital) (Minutemen-Thoth).cbz`, `Gwenpool, The Unbelievable v05 - … (Kileko-Empire).cbr`, `The Unbelievable
    Gwenpool Vol. 05 - … (Minutemen-Thoth).cbz`) each give a score and volume 5; the Kileko-Empire one scores
    highest;
  - `001 The Unbelievable Gwenpool 024.cbr` → `(None, None)` against LOST;
  - `The Walking Dead Vol. 05 (2006).cbz` and `The Walking Dead 005 (2006).cbr` match TWD5, the first scoring
    `TRADE_MARKER_BONUS` more; `The Walking Dead Vol. 05 - The Best Defense (2006).cbz` matches;
    `The Walking Dead 005 (2004).cbr` doesn't (Review Focus 4);
  - `The New Mutants 005 (1983).cbr` matches `dict(series="The New Mutants", number="5", year=1983, format="trade",
    count=107)` (Review Focus 1);
  - `Origins (2018).cbz` matches `dict(series="The Expanse: Origins", number="1", year=2018, format="trade",
    count=1)`; `Origins 001 (2011).cbz` doesn't (Review Focus 2);
  - `Dark Nights - The Batman Who Laughs (2019) (digital).cbz` matches a oneshot `Dark Nights: The Batman Who
    Laughs`, year 2019;
  - uninversion: `Gwenpool, The Unbelievable 024 (2017).cbr` matches the issues series `The Unbelievable Gwenpool`
    #24; an issues series still ranks a `TPB` file 150 below a single.
- [ ] **Step 2: Run** `tests.test_matcher.TestTrades` — Expected: FAIL (no `judge`).
- [ ] **Step 3: Implement** in `matcher.py`.
- [ ] **Step 4: Run** `tests.test_matcher` whole — Expected: PASS, old tests unchanged.
- [ ] **Step 5: Commit** `feat: the matcher reads trades, one-shots and inverted names`.

### Task 3: Search and filing use the trade reading

**Files:**
- Modify: `catalogue.py` (`missing_issues`, `filing_info`), `search_job.py`, `filing.py` (`confirm`), `server.py`
  (`upgrade_issues`)
- Test: `tests/test_search_job.py` (CRLF), `tests/test_filing.py`, `tests/test_catalogue.py`

**Interfaces:**
- Consumes: `matcher.judge`, `catalogue.COLLECTED`.
- Produces: issue dicts from `missing_issues`, `filing_info` and `upgrade_issues` carry `format`, `count`
  (non-annual issues in the series) and, for one-book trades, `series` = the series name.
- Produces: `search_job.patterns(issue: dict) -> list` (was `(series, number)`; update callers) and
  `search_job.trade_seed(issue: dict) -> str | None`; result rows gain `trade_volume` and `how` ("matched as
  Vol. 5", "matched by subtitle", or "").
- Produces: `filing.confirm(name, info, issue)` judges with `matcher.judge`; ComicInfo checks still apply to issues
  and oneshots, and to collected series only for the series name.

Queries (spec section 2): numbered run `<q> Vol <nn>`, `<q> v<nn>`, `<q> TPB <nn>`, `<q> <nnn>`; one-book
`<parent> <subtitle>`, `<parent> Vol <subtitle>`, `<subtitle> <year>`; oneshot `<q>`, `<q> 001`. Smart Search on a
numbered run seeds once with `<q> TPB` instead of the per-year seeds.

- [ ] **Step 1: Write failing tests**:
  - `test_patterns_per_format`: the four shapes above for TWD5, LOST, a oneshot, and unchanged for an issues series.
  - `test_smart_trade_run_seeds_with_tpb`: a numbered-run job with three issues searches `Walking Dead TPB` first and
    fills from it.
  - `test_trade_can_be_the_pick_for_a_trade_series`: `_mark_pick` picks a `TPB`-named result when the issue's format
    is trade, and still never for an issues series.
  - `test_result_rows_say_how`: a LOST match row has `trade_volume == 5`, `how == "matched as Vol. 5"`.
  - `test_confirm_accepts_trade_names`: `filing.confirm` passes the Kileko name for LOST and refuses the 024 single.
  - `test_missing_issues_carry_format_and_count`.
- [ ] **Step 2: Run** those — Expected: FAIL.
- [ ] **Step 3: Implement**: `_match` calls `judge`; `_mark_pick` excludes trade-named files only when the issue's
  format is `issues`; `_seed` uses `trade_seed` when it returns a query.
- [ ] **Step 4: Run** `tests.test_search_job tests.test_filing tests.test_catalogue tests.test_server` — PASS.
- [ ] **Step 5: Commit** `feat: trade-aware searches, picks and filing checks`.

### Task 4: Sibling trades in one search

**Files:**
- Create: `trades.py` (parent part)
- Modify: `catalogue.py`, `server.py` (search route), `search_job.py`
- Test: `tests/test_trades.py` (new), `tests/test_catalogue.py`, `tests/test_search_job.py`, `tests/test_server.py`

**Interfaces:**
- Produces (pure, in `trades.py`): `parent_key(name: str) -> str | None` (normalised, uninverted text before the
  first ":" or " - "; None when there is none); `pick_parent(trade: dict, candidates: list) -> str | None` (same
  publisher, start year ≤ trade's, latest wins). Each dict has `comic_id`, `name`, `year`, `publisher`.
- Produces: `Catalogue.sibling_trades(comic_id: str, today: str) -> list` — Wanted issue dicts (same shape as
  `missing_issues`, with `comic_id` of their own series) of the other one-book trades sharing this one's parent.
- Produces: job slots may carry `sibling: True`: never searched on their own, filled only from this job's results;
  `_report` calls `on_searched` once per comic id.

- [ ] **Step 1: Write failing tests**: `parent_key("Gwenpool, The Unbelievable: Head of M.O.D.O.K.") ==
  parent_key("The Unbelievable Gwenpool: Lost In The Plot")`; `pick_parent` chooses Batman (2016) over (1940) for a
  2017 trade (Review Focus 3); `test_sibling_trades` (three Gwenpool one-book trades, one Have → two
  returned for the third); `test_sibling_slots_fill_but_never_search` (pooled results fill a sibling; no query
  issued for it); `test_search_route_adds_siblings_for_a_one_book_trade`; `test_report_per_comic`.
- [ ] **Step 2: Run** — FAIL.
- [ ] **Step 3: Implement.** The job title and progress count the asked-for issues only.
- [ ] **Step 4: Run** the three modules — PASS.
- [ ] **Step 5: Commit** `feat: searching one trade fills its wanted sibling trades`.

### Task 5: Trade names when filing and renaming; the library index

**Files:**
- Modify: `trades.py` (naming part), `filing.py`, `catalogue.py`, `library_index.py`
- Test: `tests/test_trades.py`, `tests/test_filing.py`, `tests/test_library_index.py`

**Interfaces:**
- Produces: `trades.file_series(info: dict, trade_volume: int | None) -> tuple[str, str]` — the `(series, number)`
  values for the naming template: `("The Walking Dead Vol. 05", "")`, `("The Unbelievable Gwenpool Vol. 05 - Lost
  In The Plot", "")`, `("The Unbelievable Gwenpool - Lost In The Plot", "")`; unchanged for issues and oneshots.
- Produces: `Catalogue.set_trade_volume(comic_id, issue_id, volume: int)`; `filing_info` adds `format`, `count`,
  `trade_volume`.
- Produces: the library index matches files in a collected series' folder with `matcher.parse_trade` (number from
  the marker; a one-book trade takes any comic file without another series' name) and sets a null `trade_volume`.

- [ ] **Step 1: Write failing tests**: `file_series` for the three shapes and a colon; filing a Kileko-named LOST
  download lands as `The Unbelievable Gwenpool Vol. 05 - Lost In The Plot (2018) (Digital) (Kileko-Empire).cbr`
  under the default template and stores `trade_volume` 5; `rename_preview` offers `The Walking Dead Vol. 05
  (2006).cbr` for `The Walking Dead 005 (2006).cbr`; the index counts `The Walking Dead Vol. 05 (2006).cbz` as #5
  and a one-book trade's only file as its issue.
- [ ] **Step 2: Run** — FAIL.
- [ ] **Step 3: Implement** — `_one` and `_rename_target` take `series`/`number` from `file_series`.
- [ ] **Step 4: Run** `tests.test_trades tests.test_filing tests.test_library_index` — PASS.
- [ ] **Step 5: Commit** `feat: trade-style file names and trades in the library index`.

### Task 6: ComicVine format guess, parents, and the trades lookup

**Files:**
- Modify: `trades.py`, `comicvine.py` (`VOLUME_FIELDS` + `deck`), `catalogue.py` (`CatalogueRefresh`, queries),
  `server.py` (add-series route, trades routes)
- Test: `tests/test_trades.py`, `tests/test_comicvine.py`, `tests/test_catalogue.py`, `tests/test_server.py`

**Interfaces:**
- Consumes: `trades.parent_key`, `trades.pick_parent` (Task 4).
- Produces (pure, in `trades.py`): `guess_format(name, deck, count) -> str` (spec section 1 words);
  `lookup_filter(parent: dict, volumes: list) -> list` (name starts with the parent's name either order, then
  ":" or " - "; same publisher; start year from the parent's to its last issue year + 2).
- Produces: `trades.add_from_cv(cv, cat, roots, volume_id, fmt=None) -> str` — the add-series body moved out of
  `server.py` (folder, add, issues, guessed or given format with source `cv` or `you`); returns the message.
- Produces: `Catalogue.trades_of(comic_id) -> dict` `{setting, in_catalogue: [...], on_comicvine: [...],
  hidden: n}`; `Catalogue.hide_trade(comic_id, volume_id, hidden: bool)`; `Catalogue.save_trade_lookup(comic_id,
  volumes, now)`; `CatalogueRefresh` looks up `TRADES_PER_PASS = 5` series per pass whose `trades != 'off'` and
  `trades_checked_at` is older than `TRADES_EVERY = 30` days, and for `collect` adds each new, unhidden one with
  `add_from_cv(..., fmt="trade")`.
- Produces routes: `GET /api/series/<id>/trades`; `POST /api/series/<id>/trades/hide {volume_id, hidden}`;
  `POST /api/series/add` accepts optional `format`.

- [ ] **Step 1: Write failing tests**: guess cases (a "Collects…" deck → trade; "Hardcover" → hc; one issue, no
  words → oneshot; many → issues); `lookup_filter` drops another publisher and a too-late year; refresh pass looks up at
  most 5 and stops on `ComicVineBusy` leaving `trades_checked_at` unset (Review Focus 5); a `collect` series adds a
  found trade as Wanted with format trade; hidden trades aren't added or listed; the routes.
- [ ] **Step 2: Run** — FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `tests.test_trades tests.test_comicvine tests.test_catalogue tests.test_server` — PASS.
- [ ] **Step 5: Commit** `feat: format guess from ComicVine, parent series, and the trades lookup`.

### Task 7: Format and Trades as journalled edits

**Files:**
- Modify: `catalogue.py` (`SERIES_FIELDS`, `FIELD_NAMES`, `set_series_fields`), `editing.py`
- Test: `tests/test_editing.py`, `tests/test_catalogue.py`

**Interfaces:**
- Produces: `SERIES_FIELDS` gains `format`, `format_source`, `trades`; `FIELD_NAMES` gains "format", "format
  source", "trades setting". Setting `format` also writes `format_source = 'you'` as its own change in the same
  batch, so undo restores both.
- Produces: `editing.DETAILS` gains `format` (one of the five values, else 400 "Format must be one of …");
  `editing.FLAGS` gains `trades` (`off`/`show`/`collect`, else 400). Titles: "Edited <label>: format", "Trades
  shown/collected/off for <label>".

- [ ] **Step 1: Write failing tests**: format edit sets both fields and undo restores `trade`/`mylar`; a refresh
  guess doesn't overwrite `you`; bad values 400; trades edit and undo; below position 3 → 409.
- [ ] **Step 2: Run** — FAIL. **Step 3: Implement.** **Step 4: Run** `tests.test_editing tests.test_catalogue
  tests.test_server` — PASS.
- [ ] **Step 5: Commit** `feat: format and trades setting are undoable series edits`.

### Task 8: Pages

**Files:**
- Modify: `static/js/shelf.js`, `static/js/views/home.js`, `static/js/views/series.js`, `static/js/addseries.js`,
  `static/js/finder.js`, `static/app.css`, `server.py` (gallery rows carry `trade_volume`)
- Create: `static/js/trades.js` (pure helpers)
- Test: `tests/js/trades.test.mjs`, `tests/js/shelf.test.mjs` (filter)

**Interfaces:**
- Produces: `trades.js` exports `FORMATS` (value → label: Issues, Trade, One-shot, Graphic novel, Hardcover),
  `collected(fmt)`, `badge(fmt)` ("TPB", "GN", "HC", "One-shot", or ""), `issueLabel(fmt, count, number,
  tradeVolume)` ("Vol. 5" for a numbered run; "Vol. 5" or "The book" for a one-book trade; "#5" otherwise).
- Library: a Format filter (All, Issues, Collected, One-shot) in `filterSeries`; card badge.
- Series page: format in the header; issue labels via `issueLabel`; a Trades select (Off/Show/Collect) beside Skip
  annuals; a Trades strip from `/api/series/<id>/trades` (catalogue trades link to their series; ComicVine ones
  have Add and Hide; "n hidden · show" reveals them with Unhide); Edit details gains a Format select.
- Add series: a Format select preset from the volume's guess.
- Wanted page and job results: the badge beside trades; a result's `how` in its row.

- [ ] **Step 1: Write failing tests** for `trades.js` and the shelf filter.
- [ ] **Step 2: Run** `node --test tests/js/*.test.mjs` — FAIL.
- [ ] **Step 3: Implement**; `grep -rc innerHTML static/js` sums to 0.
- [ ] **Step 4: Run** node tests — PASS. Check on the dev server (scratch copy, position 3): The Walking Dead
  shows Vol. labels; The Unbelievable Gwenpool shows its trades strip; a format edit and its undo from Filing
  history; the Library filter shows the 77 collected series.
- [ ] **Step 5: Commit** `feat: formats and trades on the pages`.

### Task 9: Live check (Frank's go-ahead for each step)

- [ ] Full suite and node tests on the merged code; restart the live finder after checking the queue.
- [ ] Search The Unbelievable Gwenpool: Lost In The Plot; the Kileko-Empire release is the pick. Download only if
  Frank says so.
- [ ] Frank corrects The New Mutants (1983) to Issues and undoes it from Filing history.
