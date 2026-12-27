# Franchises, step 1 (Library and series page) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or
> superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Every series is sorted into franchises (Star Trek, Star Wars) and hero families (Batman, X-Men) by itself;
the Library filters by them, and the series page shows them and lets Frank correct them, with undo.

**Architecture:** A new `franchises.py` holds the title matcher and all the franchise SQL (functions that take an open
connection, as `credits.py` does for its rows). `Catalogue` calls it inside its own transactions whenever a series is
added, imported or edited. The starter list is a JSON file shipped in the repo root; the app re-sorts on every start
and writes only differences. Hand corrections are separate rows that automatic sorting never touches.

**Tech Stack:** Python 3.10 standard library, SQLite (`store.MIGRATIONS`), plain ES modules for pages.

**Spec:** `docs/specs/2026-12-27-franchises-design.md`, sections 4 and 5, the "Step 1" rows of "Where it shows".

## Global Constraints

- Standard library only. Pages build DOM with `el()`; `grep -rc innerHTML static/js` totals 0.
- Migrations are append-only. The new one is `MIGRATIONS[23]` (user_version 23 → 24). If master has gained one by then,
  rebase and take the next number.
- No internet and no ComicVine request anywhere in this feature.
- **Frank's `added` and `removed` always win.** Automatic sorting writes and deletes only `auto` rows.
- A series can be in several franchises and is counted once in the Library's totals.
- Kinds in the database and API are `franchise` and `hero`; on the page **Franchises** and **Hero families**.
- A missing or damaged starter list never stops the app: it keeps the last result and says so in Settings.
- Never open the live `data/app.db` with app code, or copy it: it holds logins. Checks use a new database filled with
  only series names, publishers and years, read with `file:...?mode=ro`.
- Never stop or restart the live app. No push without Frank asking.
- Tests: targeted modules only (Frank's standing preference); `test_server` runs in the background.
- Commits end with `Co-Authored-By: Claude Code <noreply@anthropic.com>`.

**Not in this step:** Explore pages, grouping, OPDS, reading lists, and renaming, switching off or giving title words to
a franchise (all step 2 or 3).

## Review Focus

1. Frank removes a series and adds it again: his corrections come back. (Task 3)
2. He undoes a correction after changing the same label again: the later choice stays, and he's told. (Task 3)
3. The starter list is damaged when series are added, then fixed: the next good start sorts them. (Task 2)
4. The Library remembers a franchise that no longer has any series: it falls back to all, not an empty page. (Task 5)
5. He types a "new" franchise that exists under another spelling ("star trek"): the existing one is used. (Task 3)

## Files

| File | Responsibility |
|---|---|
| `franchises.json` (new) | The starter list, with ids and on/off |
| `franchises.py` (new) | Loading the list, matching a title, all franchise SQL |
| `store.py` | The two tables |
| `catalogue.py` | Calls into `franchises.py` within its transactions; franchise fields on shelf rows |
| `editing.py`, `server.py` | The edit, its checks and routes; start-up sorting |
| `static/js/franchises.js` (new) | Pure: menu groups, search in the picker |
| `static/js/franchise-edit.js` (new) | The edit dialog |
| `static/js/shelf.js`, `editing.js`, `views/library.js`, `views/series.js`, `views/settings-groups.js` | Showing it |

---

### Task 1: The starter list and the matcher

**Files:**
- Create: `franchises.json`, `franchises.py`, `tests/test_franchises.py`

**Interfaces:**
- Produces:
  - `franchises.PATH: str`, the shipped list beside the module
  - `class FranchiseError(Exception)`
  - `norm(s: str) -> str`
  - `load(path: str = PATH) -> Rules`; raises `FranchiseError` if the file is missing or not a valid list
  - `class Rules`: `.entries: list[dict]` (`id, name, kind, on, words, starts, exact, never, from_year`) and
    `.match(title, publisher, year) -> list[str]`, ids in list order, only from entries with `on` true

- [ ] **Step 1: Make `franchises.json`** from `docs/specs/2026-12-27-franchises-starter.json` with a one-off script (not
  committed). Per entry: add `id` = `norm(name)` with spaces as hyphens (checked: 231 unique, none is `none`); `kind`
  `hero` stays `hero`, and `brand`, `own` and `classic` become `franchise`; the six classics get `"on": false`. Keep
  one entry per line. Add a top-level `"about"`: `"Researched with the Grand Comics Database (comics.org), CC BY-SA 4.0. An id never changes, even if the name does."`
  Then `git rm` the draft and point the design's mention of it at `franchises.json`.

- [ ] **Step 2: Write the failing tests**

```python
CASES = [  # title, publisher, year, ids expected in any order
    ("Star Trek/Green Lantern", "IDW Publishing", "2015", {"star-trek", "green-lantern"}),
    ("Darth Vader", "Marvel", "2015", {"star-wars"}),
    ("Avengers Vs. X-Men", "Marvel", "2012", {"avengers", "x-men"}),
    ("Detective Comics", "DC Comics", "1937", {"batman"}),
    ("Justice League", "DC Comics", "2011", {"justice-league"}),
    ("Flashpoint", "DC Comics", "2011", {"the-flash"}),
    ("Flashpoint: Batman Knight of Vengeance", "DC Comics", "2011", {"batman"}),
    ("Deathstroke the Terminator", "DC Comics", "1991", {"teen-titans"}),
    ("Captain Marvel", "Marvel", "2012", {"captain-marvel-ms-marvel"}),
    ("Captain Marvel Adventures", "Fawcett", "1941", {"shazam"}),
    ("The Sandman", "DC Comics", "1974", set()),
    ("The Sandman", "DC Comics", "1989", {"the-sandman-universe"}),
    ("G.I. Joe", "Ziff-Davis", "1950", set()),
    ("G.I. Joe: A Real American Hero", "Marvel", "1982", {"gi-joe"}),
    ("Transformers", "IDW Publishing", "2023", {"transformers"}),
    ("Alien Worlds", "Pacific", "1982", set()),
    ("Gunslinger Girl", "ADV Manga", "2003", set()),
    ("Angel Catbird", "Dark Horse Comics", "2016", set()),
    ("Penguin Dreams and Stranger Things", "Little, Brown", "1985", set()),
    ("Dracula", "Dell", "1962", set()),               # a classic: ships switched off
    ("Star Trek/Green Lantern", None, None, {"star-trek", "green-lantern"}),  # nothing known but the title
    ("Captain Marvel", None, None, set()),            # needs its publisher to tell the two apart
]
# test_cases: subTest each: set(load().match(t, p, y)) == want
# test_list_is_sound: 231 entries; ids unique, match r"[a-z0-9]+(-[a-z0-9]+)*", none is "none"; kinds only franchise/hero;
#   44 hero; exactly 6 with on false; every entry has at least one of words, starts, exact
# test_norm: norm("Élektra & the X-Men's") == "elektra and the x mens"
# test_odd_input: match("", None, None), match(None, None, "abcd") and match("★", "", 0) all == []
# test_bad_files: load() of a missing file, "{", "[]", {"franchises": [{"name": "x"}]} and a list with a repeated id
#   each raise FranchiseError
```

- [ ] **Step 3: Run** `python -m unittest tests.test_franchises`. Expected: `ModuleNotFoundError: franchises`.

- [ ] **Step 4: Implement `franchises.py`.** The matcher is the one the design's figures were measured with, so keep its
  behaviour exactly:

```python
def norm(s):
    s = unicodedata.normalize("NFKD", (s or "").replace("Æ", "Ae").replace("³", " 3"))
    s = "".join(ch for ch in s if not unicodedata.combining(ch)).lower().replace("&", " and ")
    return re.sub(r"[^a-z0-9]+", " ", re.sub(r"['’`´.]", "", s)).strip()

def _the(s):
    return re.sub(r"^the ", "", s)

# in match(): t = " " + norm(title) + " ", b = _the(norm(title)), p = publisher lower-cased with " / " as "/"
# publisher fits: the rule names none, or p starts with or contains one of them
# skip an entry when " never " is in t for any never phrase, or a known year is before from_year
# it matches when any: " word " in t; (b + " ").startswith(_the(start) + " ") and publisher fits;
#   b == _the(exact) and publisher fits
```

  Normalise the list's phrases once, in `load`. An empty title matches nothing.

- [ ] **Step 5: Run** the same command. Expected: `OK`.
- [ ] **Step 6: Commit** `Franchises: the starter list and the title matcher`

### Task 2: Storage and automatic sorting

**Files:**
- Modify: `store.py` (append a migration), `franchises.py`, `catalogue.py` (`Catalogue.__init__`, `add_series`,
  `import_series`, `set_series_fields`, `revert_edits`, `remove_series`, `remove_series_many`, `shelf`)
- Test: `tests/test_franchises.py`, `tests/test_store.py`

**Interfaces:**
- Consumes: `load`, `Rules` from Task 1
- Produces, in `franchises.py` (`c` is an open connection inside the caller's transaction):
  - `sync(c, rules) -> None`: brings the `franchises` table in line with the list, then sorts every series
  - `sort_series(c, rules, comic_ids) -> None`: rewrites those series' `auto` rows; does nothing when `rules` is None
  - `by_series(c) -> dict[str, list[dict]]`: comic_id → `[{id, name, kind}]` in effect, sorted by name
- Produces, on `Catalogue`:
  - `franchise_rules = None` attribute
  - `sync_franchises(rules) -> None`: runs `sync` in one `_write`, then keeps `rules`
  - each `shelf()` row gains `franchises: [{id, name, kind}]`

- [ ] **Step 1: Add the migration**

```sql
-- 24: franchises (Star Trek) and hero families (Batman), and which series are in each. how: auto (the title rules),
-- added or removed (by hand: these always win). No foreign key to series: hand rows wait for a removed series to return.
create table franchises (id text primary key, name text not null, kind text not null, source text not null,
                         enabled integer not null default 1);
create table franchise_series (franchise_id text not null references franchises(id) on delete cascade,
                               comic_id text not null, how text not null, primary key (franchise_id, comic_id));
create index franchise_series_by_series on franchise_series(comic_id);
```

  `source` is `starter` or `own`. Add `test_migration_24` to `tests/test_store.py` in the style of `test_migration_11`:
  build a version 23 database holding one series, open it, and assert both tables exist and the series is still there.

- [ ] **Step 2: Write the failing tests** in a `CatalogueCase` with a temporary `Catalogue` and `sync_franchises(load())`
  in `setUp`; `names(cid)` returns the set of ids on that series' shelf row, and `hand(cid, fid, how)` writes a row by SQL.

```python
# test_added_series_is_sorted: add_series("1", "Star Trek", "1967", "Gold Key", ...) -> names == {"star-trek"}
# test_imported_series_are_sorted: import_series with Batman (DC Comics) and Saga (Image) -> {"batman"}, set()
# test_name_publisher_and_year_edits_resort: set_series_fields renames "Star Trek" to "Saga" -> set(); revert_edits of
#   those changes -> {"star-trek"}; The Sandman 1989 edited to 1974 -> set()
# test_hand_rows_win: hand("1", "star-trek", "removed") and hand("1", "batman", "added"); after a rename to
#   "Star Trek: Year Five" and another sync_franchises -> {"batman"}
# test_sync_applies_a_new_list: a Rules without star-trek -> the auto row and the franchise go; with a hand "added" row
#   on another series, the franchise and that row stay; with a new name for the same id, the hand row stays and the
#   name changes
# test_sync_keeps_own: a franchise with source "own" and its rows survive sync
# test_switched_off_is_not_sorted_but_can_be_added: Dracula (Dell, 1962) -> set(); hand "added" dracula -> {"dracula"}
# test_no_rules_then_rules: a Catalogue never synced: add_series works, names == set(); then sync_franchises -> sorted
# test_second_sync_writes_nothing: total_changes on the connection is unchanged by a second sync(c, rules)
# test_remove_and_return: hand "removed" star-trek on "1"; remove_series("1"); no auto rows left for "1"; add it again
#   -> set(). The same through remove_series_many
```

- [ ] **Step 3: Run** `python -m unittest tests.test_franchises tests.test_store`. Expected: the new tests FAIL.

- [ ] **Step 4: Implement.** Decisions the tests leave open:
  - `sync` upserts id, name, kind and enabled for `source = 'starter'` rows. A starter franchise no longer listed loses
    its `auto` and `removed` rows, and goes itself unless it has an `added` row.
  - `sort_series` reads the current rows, works out the wanted ones in memory, and writes only the differences. A series
    with any hand row for a franchise never gets an `auto` row for it.
  - `add_series` moves from `_read` to `_write`, so the series and its sorting land together.
  - `set_series_fields` and `revert_edits` sort again only when a `name`, `year` or `publisher` changed.
  - Both remove methods delete only `how = 'auto'` rows.
  - `shelf()` calls `by_series` once for the whole page, not per series.

- [ ] **Step 5: Run** the same command plus `tests.test_catalogue tests.test_editing tests.test_mylar_import`. Expected: `OK`.
- [ ] **Step 6: Commit** `Franchises: series sort themselves as they're added, imported and edited`

### Task 3: Correcting by hand, with undo

**Files:**
- Modify: `franchises.py`, `catalogue.py` (`revert_edits`, new methods), `editing.py`, `static/js/editing.js`
- Test: `tests/test_editing.py`, `tests/js/editing.test.mjs`

**Interfaces:**
- Consumes: the tables, `by_series`, `franchise_rules` from Task 2
- Produces:
  - `Catalogue.franchise_list() -> list[dict]`: every franchise `{id, name, kind, count}`, `count` being Frank's series
    in it, sorted by name
  - `Catalogue.set_franchises(comic_id, add: list, remove: list, create: dict | None, journal=None) -> list` of changes
  - `Editor.set_franchises(comic_id, body) -> {"changed": int, "batch": str | None}`, with body
    `{add: [id], remove: [id], create: {name, kind}}`, each optional
  - change dicts: `{kind: "franchise", comic_id, franchise_id, name, label, old, new}` with `old`/`new` one of
    `None, "auto", "added", "removed"`; and `{kind: "franchise_new", franchise_id, name, label}`

- [ ] **Step 1: Write the failing Python tests** in `tests/test_editing.py` (`EditorCase`; call `sync_franchises(load())`
  and rename series A to `Star Trek`, publisher `IDW Publishing`, first)

```python
# test_franchise_add_remove_undo: remove star-trek, add batman -> effective {"batman"}, changed == 2, one batch titled
#   "Edited franchises of Star Trek (YEAR): added Batman, removed Star Trek"; journal.undo(batch) == [] ->
#   {"star-trek"}, and star-trek's how is "auto" again
# test_nothing_to_change: adding star-trek, already there -> {"changed": 0, "batch": None}, how still "auto"
# test_readding_a_removed_one: remove then add star-trek -> how "added"
# test_new_franchise: create {"name": "  Moomin ", "kind": "franchise"} -> on the series as "Moomin", id starts "own-",
#   source "own"; undo removes both the label and the franchise
# test_new_name_that_exists: create {"name": "star trek", ...} on series B -> uses star-trek, no new franchise; and
#   "Dracula" uses the switched-off dracula
# test_undo_new_still_used: create Moomin on A, add it to B, undo A's batch -> A loses it, B keeps it, and the result is
#   ["Moomin is used by another series now; kept"]
# test_undo_after_a_later_change: remove star-trek (batch 1), add it back (batch 2), undo batch 1 -> one problem,
#   "Star Trek on Star Trek (YEAR) has changed since; left as it is", and it is still there
# test_refusals: EditError 400 for {}, a non-dict, an unknown key, an unknown id, a non-list, one id in both add and
#   remove, a blank name, a 61-character name, a kind that isn't franchise or hero; 404 for an unknown series
```

  And in `tests/js/editing.test.mjs`:

```js
assert.equal(describeEdit({kind: "franchise", name: "Batman", old: null, new: "added"}), "added to Batman");
assert.equal(describeEdit({kind: "franchise", name: "Star Trek", old: "auto", new: "removed"}), "taken out of Star Trek");
assert.equal(describeEdit({kind: "franchise_new", name: "Moomin"}), "new franchise: Moomin");
```

- [ ] **Step 2: Run** `python -m unittest tests.test_editing` and `node --test tests/js/editing.test.mjs`. Expected: the
  new tests FAIL, the old ones pass.

- [ ] **Step 3: Implement.** Decisions the tests leave open:
  - Adding writes `added`; removing one in effect always writes `removed`, so a later list can't bring it back.
  - Names are compared through `norm`. A made-up franchise's id is `own-` plus 12 hex digits of a `uuid4`.
  - Changes are listed with `franchise_new` first: undo runs newest first, so the label goes before its franchise.
  - `_revert_one` hands both new kinds to `franchises.revert(c, change) -> str | None`. It refuses if the row's current
    `how` isn't `new`; otherwise it writes `old` back, deleting the row for `None`.
  - Existing undo treats a change with no `kind` match as a series field, so the new kinds are tested first.

- [ ] **Step 4: Run** both commands plus `tests.test_journal`. Expected: all pass.
- [ ] **Step 5: Commit** `Franchises: corrections by hand, kept in Filing history and undoable`

### Task 4: Routes, start-up and the Settings warning

**Files:**
- Modify: `server.py` (`/api/shelf`, `/api/settings`, the series POST routes, `main`), `catalogue.py`,
  `static/js/views/settings-groups.js` (`library`)
- Test: `tests/test_server.py`

**Interfaces:**
- Consumes: Tasks 2 and 3
- Produces:
  - `GET /api/franchises` → `{franchises: [{id, name, kind, count}]}`, all of them (the picker)
  - `GET /api/shelf` gains `franchises`: the same, only those with `count > 0` (the menu)
  - `POST /api/series/<id>/franchises` → `Editor.set_franchises`'s result, errors mapped as the `edit` route does
  - `Catalogue.start_franchises(path=franchises.PATH) -> None`: loads and syncs; on `FranchiseError` or
    `CatalogueError` logs it, sets `franchise_error: str`, and returns
  - `GET /api/settings` gains `franchises_error: str | null`

- [ ] **Step 1: Write the failing tests** (`self.start(editing=True)`, after `sync_franchises` on `self.cat`)

```python
# test_franchise_routes: rename A to "Star Trek"; /api/shelf franchises == [{"id": "star-trek", "name": "Star Trek",
#   "kind": "franchise", "count": 1}]; /api/franchises has 231; POST {"remove": ["star-trek"]} -> 200, changed 1;
#   /api/series/A/gallery's series.franchises == []; undo through /api/journal/<batch>/undo brings it back
# test_franchise_post_errors: an unknown id -> 400; an unknown series -> 404; without an editor -> 503
# test_damaged_list: cat.start_franchises(<file holding "{">) doesn't raise; labels already there stay; /api/settings
#   franchises_error is a non-empty string; a good start_franchises afterwards -> null
```

- [ ] **Step 2: Run** `python -m unittest tests.test_server -k franchise -k damaged_list`. Expected: FAIL.
- [ ] **Step 3: Implement.** `main` calls `cat.start_franchises()` straight after `Catalogue(cfg.app_db)`, before any
  thread starts. In Settings → Library, only when `franchises_error` is set, show a card "Franchises" with:
  `The franchise list couldn't be read, so new series aren't being sorted. Everything already sorted is kept.` and the
  error under it in small text.
- [ ] **Step 4: Run** the same command (`OK`), then all of `tests.test_server` in the background. Expected: `OK`.
- [ ] **Step 5: Commit** `Franchises: routes, sorting at start-up, and a warning when the list is damaged`

### Task 5: The Library menu and search

**Files:**
- Create: `static/js/franchises.js`, `tests/js/franchises.test.mjs`
- Modify: `static/js/shelf.js`, `static/js/views/library.js`
- Test: `tests/js/shelf.test.mjs`

**Interfaces:**
- Consumes: `/api/shelf` rows' and top-level `franchises` (Tasks 2 and 4)
- Produces, in `franchises.js`: `menuGroups(list) -> [{label, items}]`; `findFranchises(list, q, skip: Set) -> list`,
  best 12; `keepChoice(id, list) -> string`
- Produces: `filterSeries` understands `f.franchise`: `""` all, `"none"` no franchise, else an id.
  `#/library?franchise=<id>` opens the Library on that franchise.

- [ ] **Step 1: Write the failing tests**

```js
// menuGroups: labels in order "Franchises", "Hero families"; items by name ignoring case, accents and a leading "The ";
//   an empty group is left out
// findFranchises: "trek" finds Star Trek; names that start with the text come first; ids in skip are left out; "" -> []
// keepChoice: "" and "none" stay; an id in the list stays; an id not in it -> ""
// filterSeries: {franchise: "star-trek"} keeps a crossover row that has star-trek and green-lantern, once;
//   {franchise: "none"} keeps rows with [] and rows with no franchises field; {q: "star trek"} finds a row named
//   "Year Five" in Star Trek; combines with publisher
```

- [ ] **Step 2: Run** `node --test tests/js/franchises.test.mjs tests/js/shelf.test.mjs`. Expected: FAIL.
- [ ] **Step 3: Implement**, then the page:
  - A select labelled "Franchise" right after the publisher one: `All franchises`, `None`, then an `optgroup` per
    `menuGroups` entry with options like `Star Trek (77)`. The choice is saved with the other filters and put through
    `keepChoice` once the shelf has loaded.
  - The search box's hint becomes `Find a series, publisher or franchise`.
  - Opening `#/library?franchise=<id>` clears the other filters (not the sort), sets this one, and replaces the address
    with `#/library`, as `params.add` does.
- [ ] **Step 4: Run** the same command. Expected: all pass.
- [ ] **Step 5: Commit** `Library: filter and search by franchise and hero family`

### Task 6: Labels and editing on the series page, then a check on real titles

**Files:**
- Create: `static/js/franchise-edit.js`
- Modify: `static/js/views/series.js` (`drawHead`), `static/app.css`, `README.md`

**Interfaces:**
- Consumes: `V.series.franchises`, `GET /api/franchises`, `POST /api/series/<id>/franchises`, `findFranchises`
- Produces: `openFranchises({comicId, name, current, onSaved})`

- [ ] **Step 1: Labels.** Under the publisher line: one small link per franchise, styled as `.badge`, to
  `href("library", {franchise: id})`, title `Show everything in <name>`; then an `Edit franchises` button (`Add to a
  franchise` when there are none).
- [ ] **Step 2: The dialog**, built like `editDetails` (`dialog.panel.popover`): current ones each with a remove ×; a
  text box listing `findFranchises` matches as buttons that add; when no name matches exactly, `Make "<text>"` with a
  choice of Franchise or Hero family, one new one per save. **Save** sends a single request with only the differences;
  Cancel sends nothing; an error shows in the dialog and keeps it open. Afterwards the page reloads its data with the
  notice `Saved. Undo it in Filing history.`
- [ ] **Step 3: README.** Under "See your whole collection at a glance": `- **Franchises and hero families.** Star Trek
  from five publishers in one place, and Star Wars apart from the X-Men. Series sort themselves, and you can change any
  of them.` At the end of the file, credit the Grand Comics Database (comics.org, CC BY-SA 4.0) for the research behind
  the franchise list.
- [ ] **Step 4: Check the sorting on Frank's titles.** A scratch script reads `name, publisher, year` from the live
  database with `mode=ro` and `add_series`es them to a new database in the scratch folder. Expected, as measured on
  2026-12-27 with 1,487 series: 853 in anything, 334 in a hero family, 40 in more than one; Star Trek 77, Star Wars 55,
  Batman 45, X-Men 32. If the catalogue has grown, run the check on those same series or account for each difference.
  Also time a second `sync_franchises`: under 2 seconds.
- [ ] **Step 5: Check the pages** with `make_server` on that database, on a spare port, in the browser pane: the menu's two
  headings and counts; Star Trek shows 77; `None`; a label's link; add, remove, make new, then undo in Filing history;
  phone width; no console errors. Take a screenshot of each for Frank. Stop that server afterwards.
- [ ] **Step 6: Run** `python -m unittest tests.test_franchises tests.test_store tests.test_catalogue tests.test_editing
  tests.test_journal tests.test_mylar_import tests.test_importer tests.test_remover`, `node --test tests/js/*.mjs`, and
  `tests.test_server` in the background. Expected: all pass. `grep -rc innerHTML static/js` totals 0.
- [ ] **Step 7: Commit** `Series page: franchise labels, and changing them by hand`

## Going live

Not part of the tasks: merging to master, pushing, and restarting the app are Frank's call. The first start adds the two
tables and sorts everything. Going back to the older version is safe for the data, since it ignores the new tables
(older code checks only that the database isn't behind).
