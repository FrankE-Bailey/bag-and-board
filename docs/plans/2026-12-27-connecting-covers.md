# Connecting covers: build plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or
> superpowers:executing-plans to implement this plan task by task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A page that joins connecting variant covers edge to edge into the whole picture.

**Architecture:** `connecting.py` reads the clues in variant names and groups covers worth comparing. The browser loads
those covers and joins them in pure functions over pixel arrays, so no image library is needed on the server. Only
arrangements saved by hand are stored.

**Tech stack:** Python 3.10 standard library, SQLite, plain JavaScript modules, canvas.

**Spec:** `docs/specs/2026-12-27-connecting-covers-design.md`

## Global constraints

- No new packages. Python 3.10 or newer; Windows, Linux and macOS.
- Never write to, move or repack a comic file.
- Pages are built with `el()`: `grep -rc innerHTML static/js` totals 0.
- Migrations are only ever added at the end of `store.MIGRATIONS`. This one is number 27.
- No comic art, personal paths or keys in the repo. Name fixtures hold names only.
- Join when the average colour difference is **14 or less** and the likeness is **0.8 or more**; trims 0-2 px, slip up to
  4 px, covers sampled 600 px tall.
- Run only the tests named here, not the whole suite. Work in `D:\Programs\mylar-airdcpp-connecting`, branch `connecting`.

## Review focus

1. Two files of the same variant (Novus and Empire releases): one piece, not two fighting for a place.
2. A set where one cover can't be read: the others still join. (Task 4)
3. A saved picture whose cover has since left the library: a gap, not an error. (Task 2)
4. A set of 40 or more covers: the page stays usable while it works. (Task 3)
5. A joined picture too big for a canvas, above all on a phone: scaled down, not blank. (Task 3)

---

### Task 1: Clues and sets

**Files:** create `connecting.py`, `tests/test_connecting.py`, `tests/fixtures/connecting_names.txt` (names from the hub
searches, one a line).

**Produces:**
- `clues(label: str) -> dict | None`: `{"artist": [words, lower case], "style": str, "parts": int | None, "place": str | None, "joined": bool}`.
  `style` is `regular`, or the words of `virgin`, `sketch`, `b&w`, `foil` found, in that order, joined by a space.
  `place` is `a` to `z`, `left`, `middle`, `right` or a part number as text.
- `sets(rows: list) -> list`: rows as `LibraryIndex.variants()` gives them, each with `year` and `series` added. Returns
  `[{"key", "artist", "parts", "covers": [row + {"place", "joined"}]}]`, sorted by artist, then by the first series.

- [ ] **1. Failing tests**

```python
def test_clues(self):
    for label, artist, style, parts, place, joined in [
        ("Fenoglio Connecting Variant", ["fenoglio"], "regular", None, None, False),
        ("Skottie Young 5-Part Connecting Variant", ["skottie", "young"], "regular", 5, None, False),
        ("1-in-100 Alex Ross Sketch Part B Connecting Virgin Variant", ["alex", "ross"], "virgin sketch", None, "b", False),
        ("Nick Dragotta Left Connecting Variant", ["nick", "dragotta"], "regular", None, "left", False),
        ("Mike McKone & Guru-eFX Puzzle Piece variant", ["mike", "mckone", "guru-efx"], "regular", None, None, False),
        ("Esad Ribic Connecting Variant Cover B", ["esad", "ribic"], "regular", None, None, False),  # a cover letter
        ("Connecting Variant Only", [], "regular", None, None, False),
        ("Alexander Lozano Interlocking Variant Covers Joined", ["alexander", "lozano"], "regular", None, None, True),
    ]: ...
def test_not_connecting(self):   # None for "Artgerm Variant", "Greg Capullo Wraparound Variant", "", None
def test_every_hub_name_with_the_words_has_clues(self):  # over the fixture, using variants.label(name)
def test_sets_cross_series_by_surname(self):      # "Mike McKone", "McKone", "Mike McKone & Guru-eFX" in 3 series: one set
def test_sets_split_by_style_and_years(self):     # virgin apart from regular; Campbell 2013 apart from Campbell 2016
def test_unnamed_artist_stays_in_its_series(self)
def test_two_files_of_one_variant_are_one_cover(self):  # same issue and label: the larger file is kept
def test_one_cover_alone_is_no_set(self):         # unless it is an already-joined picture
```

- [ ] **2.** `python -m unittest tests.test_connecting`: fails, no module `connecting`.
- [ ] **3.** Implement. Two covers go together when they share an artist word of four letters or more that isn't a first
  name standing alone: compare the last word of each name around `&` or `and`. Chain them (union-find), then cut a chain
  where covers are more than two years apart. `key` is the first cover's `comic_id:issue_id:annual:label`, lower case.
- [ ] **4.** The tests pass. **5.** Commit.

### Task 2: Saved pictures and routes

**Files:** modify `store.py` (migration 27), `catalogue.py`, `server.py`, `tools/devserver.py`; add to `connecting.py`,
`tests/test_connecting.py`, `tests/test_server.py`, `tests/test_store.py`.

**Produces:**
- Table `connecting_pictures (id integer primary key, pieces text not null, at real not null)`.
- `Catalogue.connecting_list() -> [{"id", "pieces"}]`, `connecting_save(pieces, replaces: list) -> int`, `connecting_forget(id)`.
- `Connecting(cat, lib).page() -> {"sets": [...], "pictures": [...]}`; `.save(pieces, replaces=()) -> dict`; `.forget(id)`.
  A piece is `{comic_id, issue_id, annual, label, col, row}`. In `page()` it also carries `key`, or `null` when the cover
  has left the library.
- `GET /api/connecting`; `POST /api/connecting/save` `{pieces, replaces}`; `POST /api/connecting/forget` `{id}`.

- [ ] **1. Failing tests:** `test_migration_27`; `test_saved_picture_comes_back`; `test_a_renamed_file_is_still_its_piece`;
  `test_a_cover_gone_from_the_library_leaves_a_gap` (`key` is None); `test_saving_replaces_the_old_picture`;
  `test_a_cover_is_in_one_saved_picture_only`; `test_bad_pieces_are_refused` (two in one place, a place that isn't a whole
  number from 0 to 99, a cover not in the library, fewer than 2 pieces: `ValueError`, 400 from the route);
  `test_routes`, `test_unknown_picture_is_404`.
- [ ] **2.** Run `tests.test_connecting tests.test_store` and the new `test_server` class: they fail.
- [ ] **3.** Implement. Routes follow `route_extra`; `make_server` takes `connecting=None` and answers 503 without it.
- [ ] **4.** They pass. **5.** Commit.

### Task 3: Joining

**Files:** create `static/js/connecting.js`, `tests/js/connecting.test.mjs`.

**Produces** (pure, no DOM; an image is `{w, h, data}` as `ImageData` gives it):
- `edges(img) -> {left, right, top, bottom}`: strips 3 deep, 600 samples along the sides and 390 along top and bottom.
- `seam(a, b) -> {diff, like} | null`: the best over trims and slips; `null` when either edge is plain (spread under 6).
- `join(covers) -> {pictures: [[{id, col, row}]], loose: [id]}`; covers are `{id, edges, place}`.
- `layout(picture, sizes, maxPixels) -> {w, h, boxes: [{id, x, y, w, h}]}`: the smallest piece's height a row, each column
  one width, scaled to fit `maxPixels`.

- [ ] **1. Failing tests**, on a drawn picture (seeded noise over shapes) cut into pieces:

```js
test("a shuffled row of four joins in order")
test("a 2 by 3 grid joins, side to side and top to bottom")
test("a slip of 3 px and a trimmed edge still join")
test("plain edges never join", /* black, white border */)
test("two versions of one cover aren't neighbours", /* match both ways round */)
test("an unrelated cover stays loose")
test("two pictures in one set come out as two")
test("part letters place a cover with plain edges, and never overrule a clear seam")
test("no two covers share a place")
test("40 covers join in under 5 seconds")
test("layout: smallest height, no gaps, scaled to fit maxPixels")
```

- [ ] **2.** `node --test tests/js/connecting.test.mjs`: fails. **3.** Implement: skip pairs whose edge colours differ by
  more than 25 on average before trying trims; sort seams by `diff`; join greedily, merging groups by offset.
- [ ] **4.** They pass. **5.** Commit.

### Task 4: The page

**Files:** create `static/js/views/connecting.js`; modify `static/js/route.js`, `static/js/main.js`, `static/app.css`,
`tests/js/route.test.mjs`.

**Consumes:** Tasks 2 and 3; covers from `/api/cover/file?key=<key>&size=large`.

- [ ] **1.** Failing route test: `["connecting", {}]` and `["connecting", {comic: "796", issue: "a2"}]` round-trip.
- [ ] **2.** Route and view: one card per set, worked out as it comes into view (`IntersectionObserver`, as Extra covers
  does), one set at a time. It shows the pictures, loose pieces, "4 of 5 pieces", and names in place of unreadable covers.
- [ ] **3.** Full-size view: a dialog scrolling sideways, issue numbers under the pieces, each a link to its series.
- [ ] **4.** Arrange: drag a piece, or select it and use the arrow keys; Save; Let the app work it out.
- [ ] **5.** Save picture: canvas to JPEG at quality 0.92, at most 16 million pixels (the limit on an iPhone).
- [ ] **6.** `node --test tests/js/*.test.mjs` passes and innerHTML totals 0. Commit.

### Task 5: Links, README and a check on real covers

**Files:** modify `static/js/views/work.js` (beside "Extra covers"), `static/js/views/variants.js` ("Part of a bigger
picture" on a connecting cover), `README.md`, `docs/todo.md` (the missing-piece search, for later), `tools/smoke.py`
(the page answers).

- [ ] **1.** Links, and one README line under "Fill the gaps, the easy way".
- [ ] **2.** Dev copy on the live library, read-only: the Lower Decks covers give **15-13-14-16** and **17-18**.
- [ ] **3.** Check in the browser: full size, drag, arrow keys, save, forget, Save picture, phone width, a dark page.
- [ ] **4.** `tests.test_server`, `tests.test_connecting`, `tests.test_store`, the JS tests and `tools/smoke.py`. Commit.
- [ ] **5.** One fresh review of the whole branch; fix what matters. Merging and restarting wait for Frank.
