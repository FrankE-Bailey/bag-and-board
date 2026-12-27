# Franchises, step 2 (pages, grouping, reading apps) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.
> Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Every franchise and hero family gets a page in Explore where Frank can rename it, switch it on or off, add
series and (for ones he made) give it title words; the Library can group by franchise; reading apps get folders.

**Architecture:** What Frank sets on a franchise lives in its own columns, which syncing the shipped list never writes.
`franchises.sort_series` combines the shipped rules with those columns, so on/off and title words take effect through
the same sorting as everything else. Pages filter the shelf rows the Library already loads; there is no per-franchise
endpoint for reading.

**Tech Stack:** Python 3.10 standard library, SQLite (`store.MIGRATIONS`), plain ES modules.

**Spec:** `docs/specs/2026-12-27-franchises-design.md`, section 5, the "Step 2" rows of "Where it shows".

## Global Constraints

All of step 1's (`docs/plans/2026-12-27-franchises-step1.md`), and:

- The migration is `MIGRATIONS[24]` (user_version 24 → 25); if master has gained one, rebase and take the next number.
- What Frank sets by hand always wins over the shipped list: a list update never undoes a rename or a switch.
- Building it does not include putting it in the live app; that waits for Frank.

**Not in this step:** reading lists from a franchise (step 3), title words for shipped franchises, deleting a franchise.

## Decisions

- **Switched off by Frank** (`switched = 0`): hidden from the Library menu, labels, the picker, grouping and reading
  apps; no series join; what he added by hand waits. **Shipped off** (the six classics, `switched` null): nothing joins
  by itself, but one he adds by hand shows, as in step 1.
- Renaming to a name another franchise has is refused. Renaming back to the shipped name clears the rename.
- Series labels open the franchise's page, which links on to the Library.
- Reading apps get two folders, "Franchises" and "Hero families", to keep the two headings apart there too.

## Review Focus

1. He switches one off, on and off again, then undoes the first: the last choice stays, and he's told. (Task 1)
2. He renames Star Trek, then the shipped list changes or drops it: his name stays. (Task 1)
3. A title word with no letters or digits, or a blank one, is refused and never matches every series. (Task 1)
4. He makes a franchise under the shipped name of one he renamed or switched off: no duplicate. (Task 1)
5. A franchise address that no longer exists, or a switched-off one, says so instead of showing an empty page. (Task 3)

---

### Task 1: Franchise settings, sorted and undoable

**Files:** `store.py`, `franchises.py`, `catalogue.py`; tests in `tests/test_franchises.py`, `tests/test_store.py`

**Produces:**
- Migration: `franchises` gains `given_name text`, `switched integer`, `words text not null default '[]'` (JSON list),
  `edits text not null default '{}'` (JSON, field → token of the edit that set it).
- `franchises.listing(c)` rows: `{id, name, kind, count, on, hidden, own, words, shipped_name}`. `name` is
  `given_name` or the shipped one; `on` is `switched`, else `enabled`; `hidden` is `switched = 0`.
- `franchises.by_series(c)` leaves hidden ones out.
- `franchises.change(c, franchise_id, fields) -> list` for fields among `name`, `on`, `words`; changes are
  `{kind: "franchise_edit", franchise_id, name, field, old, new, old_edit, edit}` with `field` the column.
- `Catalogue.change_franchise(franchise_id, fields, journal=None) -> list`, which sorts every series again;
  `_sort_again` does the same after a `franchise_edit` is undone.

- [ ] Write failing tests: rename shows everywhere and survives a sync; a taken name is refused; renaming back clears
  it; switching off hides it and keeps hand-added rows for switching on; switching a classic on sorts its series; title
  words on an own franchise pull in present and later series, and undo lets them go; words on a shipped one are refused;
  a word without letters or digits is refused; undo of an older identical choice is refused; a dropped entry with a
  rename survives; making one with the shipped name of a renamed one finds it; adding to a hidden one is refused;
  undoing the making of a franchise that has since been edited keeps it.
- [ ] Run `python -m unittest tests.test_franchises tests.test_store`; expected: the new tests fail.
- [ ] Implement, run again; expected: OK. Commit.

### Task 2: The edit's checks and route

**Files:** `editing.py`, `server.py`; tests in `tests/test_editing.py`, `tests/test_server.py`

**Produces:** `Editor.edit_franchise(franchise_id, body) -> {changed, batch}`; `POST /api/franchises/<id>` with any of
`{name: str, on: bool, words: [str]}` (name 1–60 characters; at most 20 words of 1–60). 404 for an unknown id, 400
otherwise. Filing history titles: `Renamed Star Trek to Trek`, `Switched off Batman`, `Changed the title words of X`,
joined with `; `. The shelf's `franchises` leaves out hidden ones.

- [ ] Write failing tests for each check, the titles, the route and undo through the journal; run; implement; run; commit.

### Task 3: Explore's list and the franchise page

**Files:** new `static/js/views/franchise-pages.js`, `static/js/series-card.js` (the card moved out of
`views/library.js`); `static/js/franchises.js`, `explore.js`, `views/explore.js`, `views/library.js`,
`views/series.js`, `app.css`; tests in `tests/js/franchises.test.mjs`, `explore.test.mjs`, `route.test.mjs`

**Produces (pure, in `franchises.js`):**
- `explorerGroups(list) -> {groups: [{label, items}], off: [...]}`: not hidden and (has series or his own); `off` is
  every other one that isn't on.
- `franchiseSummary(rows) -> {series, publishers: [[name, n]] most first, have, total, wanted}`
- `byYear(rows)`: earliest first, no year last, then by name.
- `parseWords(text) -> [str]`: one per line or comma, trimmed, no repeats.

Addresses: `#/explore?tab=franchises`, `#/explore?kind=franchise&id=star-trek`. The page has the summary, publishers,
"Show in Library", Edit (name, on/off, title words for his own), "Add a series" (search the shelf, one press adds), and
the cards by year.

- [ ] Write failing tests for the pure functions and routes; run `node --test tests/js/*.mjs`; implement; run; commit.

### Task 4: Group the Library by franchise

**Files:** `static/js/shelf.js`, `views/library.js`, `app.css`; `tests/js/shelf.test.mjs`

**Produces:** `groupByFranchise(rows, only) -> [{id, name, kind, rows}]`: franchises by name, hero families by name,
then `{id: "none", name: "No franchise"}`; row order kept; `only` (the menu's choice) keeps just that group. A series in
several is under each; the total still counts it once. The choice is remembered with the other filters.

- [ ] Failing test, implement, run, commit.

### Task 5: Folders in reading apps

**Files:** `opds.py`, `server.py`, `README.md`; `tests/test_opds.py`, `tests/test_server.py`

**Produces:** root entries `franchises` and `heroes` after `publishers`; `Shelf.franchise_folders(kind)` and
`Shelf.franchise(id)`; `franchises_feed(shelf, kind)`, `franchise_feed(shelf, id)` (None when it has no files → 404);
routes `/opds/franchises`, `/opds/heroes`, `/opds/franchise?id=`. Only series with files count.

- [ ] Failing test, implement, run, commit.

### Task 6: Check it

- [ ] On a database of only series names, publishers and years: every page and edit in the browser, and phone width.
- [ ] Full Python and page tests and `tools/smoke.py`; one fresh reviewer over the branch; fix what matters, test-first.
