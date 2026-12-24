# Explore by creator, character, team and arc — design

> **Hard rules (apply to every part of this design):**
> - **Metadata lives only in the app database.** Comic files are never opened for writing. On the DC++ hubs an
>   altered archive is a repack.
> - **The ComicVine key never appears** in logs, error text, stored error columns, API answers or page output.
>   Every message goes through `ComicVine._redact`, and no URL is ever logged.
> - **Be polite to ComicVine.** Keep the 1.1 s gap between any two requests. Treat HTTP 420/429 or status 107 as
>   "back off". Use per-resource budgets kept under the documented 200/hour.

## What Frank asked for

- Cross-cutting lookups such as "all comics written by Alan Moore", "all drawn by Jim Lee", and the same by
  character, team, story arc and first appearance.
- Agreed build order: issue fields, per-resource budgets, a volume pass, entity lookups, then arcs and firsts.

## Where things stand (master)

- `comicvine.ComicVine` spends one budget of `per_hour=180` across all requests. `FLOORS` keeps headroom for
  each priority (user 0 … bulk 80).
- `issue_details.Fetcher` fills `cv_issue_details(issue_id, json, fetched_at)` at "bulk" priority. About 150 of
  ~30,000 issues are done, and at this rate the rest would take about a week.
- `ISSUE_FIELDS` leaves out `concept_credits`, `object_credits`, `characters_died_in` and every
  `first_appearance_*` field.
- Schema is at user_version 10. This design adds migration 11 (or the next free number when it merges).
- In this app a series' `comic_id` is the ComicVine volume id, so volume credits join straight onto `series`.

## Design

### 1. Issue fields (step 1)

- Add these to `ISSUE_FIELDS`: `concept_credits, object_credits, characters_died_in, first_appearance_characters,
  first_appearance_teams, first_appearance_locations, first_appearance_objects, first_appearance_concepts,
  first_appearance_storyarcs, teams_disbanded_in`. They come with the same request at no extra cost.
- `cv_issue_details` gets a column `fields_version integer not null default 1`, and new fetches write 2. The
  background pass re-fetches version-1 rows last, after every issue that has no details at all.
- *Unconfirmed:* forum reports say `first_appearance_*` is often empty. §6 has a fallback.

### 2. Per-resource budgets (step 2)

- `ComicVine` keeps a list of sent times **per bucket**, each capped at `per_hour=180`. The **1.1 s gap stays
  global** across buckets.
- Buckets are keyed by the path's resource: `issue`, `volume`, `person`, `character`, `team`, `story_arc`,
  `search`, and `other` for the rest.
- *Unconfirmed:* whether ComicVine counts a list endpoint against the same resource as its detail endpoint.
  The safe default is that a list shares its detail's bucket (`issues` with `issue`, `people` with `person`,
  `characters` with `character`).
- `FLOORS` apply per bucket. A new priority, `explore: 20`, sits between filing and releases, for detail
  fetches a person is waiting on.
- **Backoff:** a 420/429 or status 107 pauses *every* bucket, because the limit may also be per IP
  (*unconfirmed*, [F1]). The pause is 10 min, then 30, then 60 (the cap). It resets after an hour with no
  rate-limit reply. While paused, `_get` raises `ComicVineBusy("ComicVine asked us to slow down; resuming at
  HH:MM")` without sending anything.
- A `budgets()` summary feeds the status line; `issue_details.status()` estimates from the issue bucket.
- Detail requests for people and characters use a longer timeout (120 s), because long credit lists are slow
  [F2].

### 3. Volume pass (step 3)

- One request per catalogued series:
  `volume/4050-ID?field_list=id,person_credits,character_credits,team_credits,location_credits,concept_credits,object_credits`.
- It runs at "bulk" on the volume bucket (180 − 80 = 100/h), so ~1,300 series take **about 13 h**, or one night.
  At "refresh" (140/h) it would take ~9.5 h.
- It can be started and paused from Settings → ComicVine, and it carries on across restarts.
- Each credit carries the entity's id, name and its count of issues in that volume. That fills
  `cv_volume_credit` and adds the names to `cv_entity`. Local search then knows tens of thousands of names
  without asking ComicVine.
- **What it unlocks at once:** "series in your library featuring Batman (count)" and "series with Alan Moore
  (12 issues)".
- Volume credits carry **no roles and no issue list**. The page says so.

### 4. Creator- and character-first lookups (step 4)

When a person opens an entity on the Explore page:

1. **Find the id.**
   - First a local name search over `cv_entity`, which costs nothing.
   - If that finds nothing, "Search ComicVine" sends
     `search?resources=person|character|team|story_arc&query=…&field_list=id,name,count_of_issue_appearances,image,deck`.
     That is 1 request on the search bucket and returns at most 10 results [D].
2. **Entity detail.**
   - Request: `person/4040-ID` (or `character/4005-`, `team/4060-`) with
     `field_list=id,name,site_detail_url,image,count_of_issue_appearances,issue_credits,volume_credits,story_arc_credits,first_appeared_in_issue,date_last_updated`.
   - Costs 1 request at "user" priority. The full `issue_credits` id list is stored in `cv_entity_issue`, not
     just the owned ids.
   - *Unconfirmed:* whether very long lists are capped. If `len(issue_credits)` is below
     `count_of_issue_appearances`, the page says "ComicVine listed N of M issues".
3. **Intersect with the catalogue** (SQL only). Each ComicVine issue id falls into one group:
   - **Have**: in `issues` with a file (`Downloaded` or `Archived` with a location).
   - **Wanted**: status `Wanted`.
   - **Skipped**: in the catalogue but not wanted. Collapsed by default.
   - **Not in catalogue**: everything else.
4. **Roles.**
   - Have, Wanted and Skipped issues that lack details are queued for `Fetcher` at priority `explore` on the
     issue bucket. At 160/h, Alan Moore's ~200 owned issues take ~1¼ h. Until they arrive their role shows as
     "role unknown".
   - `cv_issue_credit` is rebuilt from `cv_issue_details.json` whenever a row is written.
   - A role string is split on commas and lower-cased, so `"writer, artist"` makes two rows.
5. **Not in catalogue** issues are only ids until the person expands that group. Then the app sends
   `issues?filter=id:a|b|…` in batches of 100, as Mylar does in production [M], at "explore" priority on the issue
   bucket, at most 10 requests per press ("Show more (up to 10 requests)" carries on; a press while that group's job
   runs reuses it). The rows are stored in `cv_issue_stub`. Not "user" priority: one press for a big character
   (Batman, ~25,000 issues) must not drain the hourly issue budget that Add series and filing need.
   - Cost: ~10 requests for ~1,000 issues.

### 5. Story arcs (step 5a)

- Arc ids come from the `story_arc_credits` of detailed issues, or from a search.
- `story_arc/4045-ID?field_list=id,name,deck,publisher,count_of_issue_appearances,issues` costs 1 request.
- **Reading order** uses the position in the API's `issues` list, then `cover_date`, then `int_number`. *Unconfirmed*
  whether ComicVine's list is in curated reading order: Mylar keeps its own order [M]. The page labels the order
  "ComicVine order" so it can be told apart from a verified one.
- Members carry the same group labels, inline in reading order.

### 6. First appearances (step 5b)

- Sources, both stored in `cv_first_appearance` with a `source` column:
  - `issue`: from the issue `first_appearance_*` fields.
  - `entity`: from `first_appeared_in_issue`, filled whenever an entity detail is fetched.
- "First appearances in your library" lists the rows whose issue is in the catalogue.
- **Optional bulk fill, only after a one-off check:** page `characters?filter=id:a|b|…&field_list=id,first_appeared_in_issue`
  100 at a time. *Unconfirmed* whether `characters` accepts an id filter. If it does, every character seen in
  volume credits costs about 1 request per 100 characters.

### 7. What Frank sees

A new **Explore** view (`route.js` `VIEWS` gains `"explore"`):

- **Addresses:** `#/explore?tab=creators|characters|teams|arcs|firsts`, plus `#/explore?kind=person&id=1234`
  for one entity.
- DOM built with `createElement`/`textContent` like the other pages; no `innerHTML`.
- **Tabs:** Creators · Characters · Teams · Arcs · First appearances. Each tab has a search box with local
  suggestions as you type, and a "Search ComicVine" button that says it uses 1 request.
- **Entity page:**
  - Header: name, image, ComicVine link, and "ComicVine lists N issues · fetched 3 days ago · Refresh".
  - **Series in your library:** from the volume pass, available before any entity fetch. Each row links to
    `#/series/<comic_id>`.
  - **Role filter chips:** Any, Writer, Artist (artist, penciler and inker together), Penciler, Inker,
    Colorist, Letterer, Cover, Editor. These filter only issues whose roles are known. A note counts the rest:
    "48 issues without roles yet — about 20 min".
  - **Groups:** Have / Wanted / Skipped / Not in catalogue, each grouped by series with counts. Issue rows link
    to their series page. Not-in-catalogue series link to the existing Add-series flow, prefilled with the
    volume.
- **Arc page:** the members in reading order with their Have / Wanted / Missing labels, and a "how ordered"
  note.
- **Status line** (Settings → ComicVine, and the Explore footer): one budget per bucket, the volume-pass
  progress, and any backoff with its resume time.

### 8. Routes (JSON, local only, `route_interface` style)

`GET /api/explore/search` (local names) · `POST /api/explore/search-cv` · `GET /api/explore/entity/<kind>/<id>`
and `POST …/fetch` (a job, polled at `/api/jobs/<id>`) · `POST …/stubs` · `GET|POST /api/explore/arc/<id>[/fetch]`
· `GET /api/explore/firsts` · `GET /api/explore/status` · `POST /api/explore/volume-pass {run}`.

## Data model (migration 11, app DB only)

| Table | Key | Columns / notes |
|---|---|---|
| `cv_entity` | (kind, entity_id) | name, site_url, image_url, issue_count, date_last_updated, fetched_at (null = name only, from credits), cv_error. kind ∈ person, character, team, location, concept, object, arc |
| `cv_entity_issue` | (kind, entity_id, issue_id) | every issue id from `issue_credits`; index (issue_id) |
| `cv_issue_credit` | (issue_id, kind, entity_id, role) | derived from details, role '' for non-person; index (kind, entity_id, role). Can be rebuilt from `cv_issue_details` |
| `cv_volume_credit` | (volume_id, kind, entity_id) | count; index (kind, entity_id) |
| `cv_volume_fetch` | volume_id | fetched_at, cv_error: volume-pass progress |
| `cv_issue_stub` | issue_id | volume_id, volume_name, number, int_number, cover_date, name, fetched_at |
| `cv_arc_issue` | (arc_id, issue_id) | position (API order) |
| `cv_first_appearance` | (kind, entity_id) | issue_id, source ('issue' / 'entity'); index (issue_id) |
| `cv_issue_details` | issue_id | + fields_version |

Answers are plain SQL joins against `issues` and `series`. Nothing about the comic files is read or written.

## Freshness

- **Issue details:** never re-fetched, except for an older `fields_version`.
- **Entity credits:** re-fetched only when Frank presses Refresh, or when he opens an entity fetched more than
  90 days ago. In the second case the cached answer shows at once and is refreshed in the background.
- **Volume credits:**
  - Continuing series: re-fetched every 30 days at "bulk", alongside the series refresh.
  - Ended series: re-fetched yearly.
- **Arcs:** re-fetched after 180 days, or on Refresh.

## Errors

- **`ComicVineBusy`** (budget or backoff): jobs show "waiting for ComicVine — resuming ~HH:MM" and carry on
  later. The cached answer stays visible.
- **Unexpected reply or network failure:** stored in `cv_entity.cv_error` / `cv_volume_fetch.cv_error`,
  redacted. The volume pass skips that series and retries it next pass.
- **Truncated credit list** (count mismatch): shown as a note, not an error.
- **A catalogue series with no ComicVine volume id:** left out of the volume pass and listed in its status.

## Testing

- **`comicvine` with a fake `fetch` and clock:**
  - Buckets are independent and the global gap holds across them.
  - Floors apply per bucket.
  - A 420 pauses every bucket and the backoff steps 10/30/60 and then resets.
  - `ISSUE_FIELDS` has the new fields.
  - The key never appears in an exception, a log record or a stored error. Test this with an `HTTPError` whose
    text holds the URL.
- **Credit derivation:** from fixture details JSON, comma-separated roles split and lower-cased, and a rebuild
  after re-fetch is idempotent.
- **Intersection:** Have / Wanted / Skipped / Not-in-catalogue from a seeded catalogue, including annuals and
  issue ids held twice.
- **Stubs:** batches of 100, and the `id:a|b` filter is formatted correctly.
- **Arcs:** API order first, then the cover-date and number fallback.
- **Volume pass:** resumes after a restart, honours its floor, and skips and records failures.
- **Migration 10→11** on a copy of a v10 schema.
- **Node tests:** `route.js` parse and href for explore, the role-filter and grouping helpers, and a check that
  no page uses `innerHTML`.
- **One-off live checks before rollout** (about 6 requests, run by hand at "user" priority):
  - whether search honours limit 20,
  - whether the Stan Lee `issue_credits` length matches his count,
  - whether arc order is curated,
  - whether `first_appearance_*` is filled on a known first appearance (e.g. Batman's),
  - whether `characters` accepts an id filter.

  Record the answers in this spec.

### Live check results (2026-12-24, about 17 requests at "user" priority)

- **Field names differ per resource:**
  - person: the issue list is `issues`, not `issue_credits`; the count is the misspelled
    `count_of_isssue_appearances` and is None.
  - character: `issue_credits` and a real `count_of_issue_appearances` (Batman: 25456, both).
  - team: `issue_credits`; the misspelled count is 0.
  - story arc: `issues`; the misspelled count is 0.

  So a count is used only when it is a positive `count_of_issue_appearances`. Otherwise the count is the list's
  length, and person, team and arc lists are treated as complete: the "listed N of M" note never fires for them.
  Stan Lee lists 5159 issues, not a round cap. Person and team search results have no count, which shows as
  unknown, not as 0.
- **Search:** limit 20 is honoured. `/search` never returns story arcs, so arcs are found with
  `story_arcs?filter=name:<text>`, a contains-match on names like `"Batman" Knightfall`. The text has `,` `|` `:`
  taken out. The request is billed to the story_arc bucket, and the Arcs tab's "Search ComicVine" uses it.
- **Arc order is curated:** Knightfall's `issues` come in reading order and interleave titles, so ComicVine's
  order is shown as is.
- **First appearance:** `first_appeared_in_issue` is filled on characters and teams (Batman → issue 105764).
- **`characters` accepts `filter=id:a|b`:** the deferred bulk first-appearance fill (§6) is viable.

## Out of scope

- Writing any metadata into comic files (ComicInfo.xml or similar).
- Roles for issues outside the catalogue, and speeding the full ~30k details pass past its budget.
- Auto-adding or auto-wanting missing issues. Explore links to Add series instead.
- Other data sources (Metron, GCD), recommendations, and character relationships (friends, enemies).

## Decisions (Frank, 2026-12-24)

1. The volume pass runs at **bulk** priority (~13 h, overnight); searches and filing always come first.
2. **Artist** combines artist, penciler and inker; Penciler and Inker also stay as their own chips; Cover is separate.
3. **Explore** is a top-level nav item, and each **series page gets a small Creators / Characters strip** from the
   volume pass (top few of each by issue count, linking into Explore).
4. **Skipped** issues are their own collapsed group: Have / Wanted / Skipped / Not in catalogue.
