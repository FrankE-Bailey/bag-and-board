# Unmatched files: folder matching — design

> **Hard rule (applies to every part of this design): never alter a downloaded archive.** Matching is metadata in
> `app.db` only: a series' folder, hand matches (`assignments`) and index rows. No file is opened for writing,
> moved or renamed by anything here.

## What Frank asked for

- "Make this work better and more intuitively, take the grunt work out." His screenshot: Providence V2015, 12
  files, each with its own "Match to…" button, so the same series is picked 12 times.
- One action per folder; suggestions so the common case is *confirm*, not *search*; "folder isn't a series"
  offers the fix; keyboard-friendly with a progress count; resolved folders drop off; biggest / surest first;
  single-file matching kept for oddballs.
- Decisions taken with Frank (2026-12-24):
  - ComicVine is **looked up as you go**: when a folder card comes up (top of the queue or opened), not in a sweep
    and not only on a click.
  - A folder holding a series the catalogue files elsewhere: **point the series at this folder**. (Refined below:
    the old folder's matched files are pinned first so they don't become unmatched.)

## Where things stand (2026-12-24, master c103732)

- `GET /api/library/unmatched` lists `{path, reason, size}`; `views/work.js unmatched()` groups by folder
  (`work.js groupByFolder`, A to Z) and offers per-file "Match to…" (series datalist from `/api/shelf`, issue
  select from `/api/series/<id>/gallery`, `POST /api/library/assign`). "Folder isn't a series" folders get an
  "Add series" button that opens the ComicVine dialog prefilled with the folder's series name.
- A folder belongs to a series only through `series.location` (`SeriesIndex.by_folder`). Every index pass
  re-matches every file (`match_file`), but passes run every 6 hours or on `wake()`.
- **Bug behind the screenshot:** `POST /api/series/add` never wakes the index. Providence (2015) · 64988 already
  has `Avatar Press\Providence\V2015` as its folder; its files keep saying "folder isn't a series" until the next
  pass. Same for Heavy Metal Magazine V1977 (30 files).
- `trades.add_from_cv` makes the new series' folder from the naming rules, not from the folder the files are in.
- The series editor (`editing.Editor.set_series`, `{location}`) checks the folder is inside a library folder and
  not used by another series, journals the change (undo in Filing history) and wakes the index. No file moves.

The 108 folders / 1,720 files on 2026-12-24 (scratch copy of `app.db`):

| Kind | Folders | Example |
|---|---|---|
| series already points here, rows stale | ~5 | Providence V2015 (12), Heavy Metal Magazine V1977 (30) |
| no catalogue series | 90 | Dark Horse Presents V1986 (157), Groo the Wanderer V1985 (120) |
| series exists, folder elsewhere | 6 | Invincible V2003: files in `Skybound\…` (145), catalogue `Image\…` (25 matched there) |
| same name, other year | 5 | Judge Dredd The Megazine V1990 vs catalogue 1992 |
| linked, odd files | 3 | Zot V1984 #0.5, Doom Patrol V1964 #48 |

## Design

### 1. Bug fix: adding a series wakes the index

`POST /api/series/add` calls `library.wake()` after a successful add (when the index is running).

### 2. `folder_plan` — pure, in a new module `unmatched.py`

`folder_plan(folder, files, idx, series_rows, roots) -> dict` builds one folder's plan from the same
`SeriesIndex` the index uses. No I/O; testable with plain tuples.

- **Name and year from the path.** `…\<Series>\V<yyyy>` → (Series, yyyy); `…\<Series> (<yyyy>)` → (Series,
  yyyy); otherwise the folder name and no year. A trailing non-series subfolder (`new`, `Trade Paperbacks`) is
  not special-cased: such folders get a weak or no suggestion. The publisher is the folder above the series.
- **Suggestion from the catalogue.** Candidates are series whose `matcher.normalise_series` name equals the
  folder's. Ranked: series whose folder *is* this folder; then same year; then same publisher; then nearest year.
  Also the file names' own series (parsed by `matcher.parse_filename`, majority vote) when the folder name gives
  nothing.
- **Action**, one of:
  - `rematch`: the suggested series' folder already is this folder (stale rows).
  - `link`: a catalogue series is suggested and its folder is empty or elsewhere.
  - `add`: no catalogue series; ComicVine is needed (section 4).
  - `files`: the folder is linked and only some files fail (Zot #0.5): no folder action, per-file only.
- **Pairs.** For `rematch` / `link`, each file gets `match_in_series(name, cid, idx)`: `{path, size, issue_id,
  annual, label ("#3 (2015)"), status}` or `{path, size, reason}`. Two files pairing to one issue are both flagged
  `conflict` (they still apply: the Duplicates page settles them). For `add`, each file carries its parsed number
  only.
- **Confidence**: `high` when the action is `rematch`, or the name and year match and at least 80% of files pair;
  `medium` when a suggestion exists; `low` with no suggestion.
- **Leaving behind** (link only): how many files are matched under the series' current folder (`moving_from`,
  `pinned` count) so the card can say "Invincible's 25 files in Image\… stay matched".

### 3. Endpoints (in `server.py`, next to `/api/library/*`)

- `GET /api/library/folders` → `{folders: [plan…], resolved: n}`: one plan per folder with unmatched files,
  ordered by confidence (high, medium, low), then file count (most first), then path. Built from the index rows
  and `cat.index_inputs()` once per call.
- `GET /api/library/folders/plan?path=<folder>&comic_id=<id>` → one plan for a series picked by hand
  ("Different series…"). 400 for a folder with no unmatched files, 404 for no such series.
- `GET /api/library/folders/cv?path=<folder>` → `{results: [volume…], best: volume_id | null}`: ComicVine
  `search_volumes` on the folder's series name, scored by name key, start year and publisher. Answers are cached in
  memory per folder for the process's life; a busy or keyless ComicVine is a 503 with the existing messages. Only
  the page asks, one card at a time.
- `POST /api/library/folders/apply` `{path, action, comic_id?, volume_id?, format?, issues?}` →
  `{ok, matched, left, batch}`:
  - `add` (`volume_id`): `trades.add_from_cv(…, folder=<this folder>)` (a new optional `folder` argument; the
    naming-rule folder stays the default elsewhere). Then as `rematch`.
  - `link` (`comic_id`): first pin the series' currently matched, not-hand-matched files that are **not** under
    this folder as hand matches (`cat.set_assignment`, as `LibraryIndex.assign` does), so they stay matched under
    the series' new folder. Then `editor.set_series(cid, {location: folder})` (validation, journal, undo). Then as
    `rematch`.
  - `rematch`: `library.rematch(folder)` (new): rebuild a `SeriesIndex` from `cat.index_inputs()` and re-run
    `match_file` on the index rows under this folder only, saving them with `_put`, so the card's result is known
    at once instead of after a full pass.
  - `files` (`issues`: `[{path, comic_id, issue_id, annual}]`): `library.assign` for each, all checked before any
    is written; one bad pair fails the call with its path.
  - Answers how many of the folder's files are now matched and lists the ones left with their reasons.
  - Undo: a `link` is undone from Filing history like any folder edit; pinned hand matches stay (they are
    correct either way). An `add` has no undo: the series stays in the catalogue (pause or edit it from its page).
    Hand matches have no undo today, and none is added.

### 4. ComicVine, looked up as you go

When the current card's action is `add` (or `link` / `medium` / `low`, where a ComicVine answer may beat the
catalogue's), the page asks `/api/library/folders/cv` for that folder once. The best volume is shown ready to
confirm: "Dark Horse Presents (1986) · Dark Horse · 157 issues on ComicVine · your 157 files run #1–#157"; the
other results are a short pick list, plus a search box for another name. Nothing is looked up for cards you
haven't reached.

### 5. The page (`views/work.js unmatched()`, helpers in `work.js`)

- **Header:** "12 of 108 folders resolved · 1,560 files left", updated after each apply (client counts from the
  first load).
- **Queue of cards**, in the server's order. Each card: folder name, path, file count; the suggestion line
  ("Providence (2015) · Avatar Press · 12 of 12 files pair"); the action button, worded by action — **Re-match**,
  **Link folder**, **Add & link**, **Match 9 files**; **Different series…** (the existing datalist over `/api/shelf`,
  which re-asks `/plan`); **Skip**.
- **Preview** under the suggestion: a compact table of file → issue, with unpaired files ("no #0.5 in this
  series") and conflicts marked. Long folders show the first 8 rows and an "all 157" toggle.
- Applying collapses the card to a done line ("Providence V2015 → Providence (2015): 12 matched") that drops off
  on the next load; files left unmatched stay in a smaller card with per-file "Match to…".
- **Single files:** each preview row keeps "Match to…" (today's form) for oddballs.
- **Keyboard:** `j` / `k` next / previous card (it scrolls into view and becomes current); `Enter` applies the
  current card's action; `s` skips (moves it to the end for this visit); `/` focuses its series box. Keys are
  ignored while typing in a field. Buttons stay real buttons, so Tab works too.
- No `innerHTML`: everything through `el()` and `textContent`.

### 6. What doesn't change

Single-file `POST /api/library/assign`, the Duplicates and Variants pages, the index pass, and the naming rules
for series added elsewhere. Nothing is moved or renamed; "Add series" from other pages keeps its naming-rule
folder.

## Testing

- `tests/test_unmatched.py` (new): name/year/publisher from paths (`V2015`, `(1974)`, `v1994` lower case,
  `\new` subfolder); suggestion ranking (Providence linked → `rematch`; Invincible elsewhere → `link` with
  `pinned` 25-shaped count; Megazine 1990 vs 1992 → `medium`; nothing → `add`); pairs with a conflict and an
  unparsed name; confidence; ordering.
- `tests/test_library_index.py`: `rematch(folder)` re-matches only that folder's rows.
- `tests/test_server.py`: `/api/series/add` wakes the index; `/api/library/folders` order; `apply` for each
  action — `link` pins the old folder's matches before moving the folder and journals; `files` writes nothing when
  one pair is bad; `cv` uses a stub ComicVine and caches. No test touches the network.
- `tests/js/work.test.mjs`: progress text, skip-to-end ordering, the preview's conflict marking.
- Dev check on `tools/devserver.py` over a scratch copy: Providence V2015 resolves in one click (Re-match); a
  `link` and an `add` folder (stubbed ComicVine) each in one or two.
