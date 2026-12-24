# Mylar parity, core: design

**Goal.** Bag & Board stops needing Mylar for anything, and does the core jobs better. Seven features, built as
five sub-projects in this order; each one ships working on its own.

**Frank's decisions (2026-12-24).** Automatic search downloads the best pick, like Mylar, and watches Usenet RSS.
ComicInfo.xml is written in full from ComicVine. CBR→CBZ happens at filing and as a library tool for existing
files. The releases view shows Frank's series plus everything new on ComicVine, with Add series. An Opus
adjudicator stands in for Frank at the spec, plan and final-review gates.

**Ground rules carried from earlier phases.** Standard library only. Pages build DOM with `el()`; `innerHTML`
stays at 0. Everything that changes the library goes through the journal (Filing history) and can be undone;
replaced or removed files go to the Recycle Bin, never a permanent delete. Secrets never appear in logs, errors
or the activity pane. New features act only at switchover position 3, except backups (any position). ComicVine
calls go through the existing rate-limited client and stop on `ComicVineBusy`.

---

## 1. Backups (sub-project A)

- A `backups.py` module copies `app.db` with SQLite's online backup API (`sqlite3.Connection.backup`) to
  `<backup folder>/app-YYYY-MM-DD-HHMM.db`, then runs `pragma integrity_check` on the copy; a copy that fails
  the check is deleted and the failure is said in the activity pane (level error).
- Schedule: once a day, the first time the app is up after 03:00 local, and once at startup if the newest backup
  is more than 24 h old. Also a **Back up now** button in Settings → Library → Backups.
- Keep: the newest 7 daily copies plus the newest copy of each of the last 4 ISO weeks; older ones go to the
  Recycle Bin.
- Folder: setting `backup_dir`, default `data/backups` next to `app.db`. Settings shows the folder, the newest
  backup's time and size, and how many are kept.
- Restore is manual and documented in the README (stop the app, copy a backup over `app.db`, start it). No restore
  button: overwriting the live database from the page is too easy to do by accident.

## 2. Filing upgrades: CBZ and ComicInfo.xml (sub-project B)

### 2a. CBR→CBZ
- `convert.py`: `to_cbz(path, workdir) -> new_path`. Extract with the existing unrar helpers into a temp folder
  inside staging, check there is at least one page, write a ZIP with `ZIP_STORED` (pages are already compressed),
  entries in the archive's own order, keeping ComicInfo.xml if present. Verify: `zipfile.testzip()` is None and the
  page count equals the source's. Any failure leaves the CBR untouched and says why.
- A ".cbr" that is really a ZIP is just renamed .cbz (no repack). A ".cbz" that is really a RAR is converted.
- **At filing:** setting `convert_cbr` (default on). The download is converted in staging before it is placed,
  so the library only ever receives the CBZ; the CBR goes to the Recycle Bin.
- **Library tool:** a new page, **Convert & tag** (Work menu), lists library CBRs by series with a count, and
  converts a chosen series or "next 50" in the background, one file at a time, with progress in the activity pane.
  Each replacement is a journal batch ("Converted 12 files in Batman (1940)"): undo restores the originals from
  the Recycle Bin and removes the CBZs (to the Recycle Bin). The library index is told about each replacement.

### 2b. ComicInfo.xml
- `comicinfo.py`: `build(info, cv_issue) -> bytes` for the ComicInfo 2.0 schema: Series, Number, Volume (the
  series' start year), Title, Summary (HTML stripped), Year/Month/Day (cover date), Writer, Penciller, Inker,
  Colorist, Letterer, CoverArtist, Editor (from ComicVine person credits by role), Publisher, Web (ComicVine URL),
  PageCount, Format ("TPB", "Hardcover", "Graphic Novel", "One-Shot" for collected/one-shot series), Notes
  ("Tagged by Bag & Board from ComicVine issue <id> on <date>"). `write(zip_path, xml)` rewrites the zip with the
  new ComicInfo.xml replacing any old one, via a temp file and `os.replace`.
- ComicVine: `ComicVine.issue(issue_id)` fetches one issue (name, description, cover_date, store_date,
  person_credits, site_detail_url). Results are cached in a new table `cv_issue_details` (issue_id, json,
  fetched_at) so a file is never tagged twice from two calls.
- **At filing:** setting `write_comicinfo` (default on). After conversion, the file is tagged before placement.
  If ComicVine is busy or fails, the file is tagged with the basics we store (series, number, volume, dates,
  publisher) and filing goes on; the issue is remembered in `tag_later` and the catalogue refresh's spare
  ComicVine budget re-tags it in the library later (a journal batch, undoable).
- **Library tool:** the same Convert & tag page offers "Tag" for CBZs without a ComicInfo.xml from us, by
  series or next 50, journalled like conversion.
- The filing check (`filing.confirm`) still reads an existing ComicInfo.xml before we overwrite it.

## 3. Automatic search and failed downloads (sub-project C)

### 3a. Scheduled search
- `autosearch.py`: an `AutoSearch` thread. Setting `auto_search` (off / on, default **on**), `auto_every_hours`
  (default 6), `auto_batch` (issues per run, default 40), `auto_daily_downloads` (cap, default 60).
- Each run picks up to `auto_batch` Wanted, non-paused, already-released issues, in priority order:
  1. released in the last 60 days and never searched;
  2. never searched;
  3. searched before, by oldest last search, with back-off from the dead-end history: after 1 fruitless search
     wait 1 day, after 2 wait 7 days, after 3 or more wait 30 days.
  Issues of the same series go in one search job (so Smart Search and the seed help), at most 8 series per run.
- Jobs are ordinary search jobs (`mode="auto"`), with auto-download on, Smart Search on, queued behind any manual
  search; the activity pane says "Auto search: 6 series, 23 issues". A run is skipped (and said) when no source
  can search, or when the daily download cap is reached.
- The Wanted page shows "Auto search: next run 14:00 · last run found 5 of 23" and a **Run now** button.

### 3b. Usenet RSS
- Every 15 minutes (setting `rss_every_minutes`, default 15; off when no indexer is on), each enabled Newznab
  indexer's newest comics are fetched (`t=search&cat=7030` with no query, newest first, limit 100; the
  indexer's RSS is the same feed). New items (by guid, remembered for 14 days in `rss_seen`) are matched against
  the Wanted list with `matcher.judge`, using a name index of Wanted series (normalised series name → issues).
- A match that passes the pick rules (`scoring.evaluate`) and has no download already queued is queued through
  SABnzbd like a search pick. RSS picks count towards the daily cap. Each match is said in the activity pane.
- DC and Easynews have no feed; the scheduled search covers them.

### 3c. Failed downloads
- New table `bad_releases` (issue_id, annual, name, source, why, at). A release becomes bad when:
  its download fails at the source (SAB failed verification/unpack, a DC bundle failed, Easynews download error);
  or filing holds it because the file is damaged, holds no pages, or can't be converted. A hold for a name or
  ComicInfo mismatch is **not** a bad release (the file may be right and the catalogue wrong).
- Bad releases are never picked again for that issue: search results carry `bad: true` and a "failed before: <why>"
  line, they are never the pick, and RSS skips them. A person can still press Download on one.
- On a failure the download manager asks the search runner for the job's next-best result for that issue (same
  rules, excluding bad ones). If the job is still held, the next pick is queued at once ("trying the next result");
  if not, the issue stays Wanted and is put first in the next auto run. At most 3 automatic retries per issue per
  day; then it waits for the next normal turn.

## 4. Releases (sub-project D)

- A new page **Releases** (main menu), one week at a time (Monday–Sunday), with previous/next week and "this week".
- **Your series:** catalogue issues whose release date (store date, else cover date) falls in the week, grouped by
  publisher, with cover, status (have / wanted / skipped), and the usual issue actions (search, want, skip).
- **New on ComicVine:** issues with a store date in that week from ComicVine (`issues` filter
  `store_date:<mon>|<sun>`, paged, at most 5 pages a week), excluding volumes already in the catalogue, grouped by
  publisher, each with **Add series** (the existing add dialog, format pre-guessed). A publisher filter remembers
  which publishers Frank hides (setting `releases_hidden_publishers`).
- The ComicVine week list is cached in `cv_week` (week, json, fetched_at) for 24 h for this week and next, and kept
  for past weeks. Fetching runs in the background on page open and is said in the activity pane; the page shows
  the cache straight away.

## 5. Import existing folders (sub-project E)

- A new page **Import** (Work menu) finds candidate folders: folders under the library roots that hold comic
  files, none of which the library index matched to a catalogue series, and that are not inside a catalogue
  series' folder. Nested folders count separately ("Batman/V1940", "Batman/V2016").
- For each folder, `importer.py` guesses name, year and count:
  - name: the most common parsed series name across its files, else the folder name with "(2016)", "V2016",
    "Vol 2" and scene tags removed; the parent folder is used when the folder itself is only a volume ("V2016");
  - year: the earliest parsed year among files, else a year in the folder name;
  - count and the highest issue number.
- ComicVine candidates come from `search_volumes(name)`, scored: exact normalised name +40, start year within 1
  +30 (exact +35), issue count on ComicVine ≥ highest number found +15, publisher matches a folder above +10,
  ComicVine "deck"/format matching the files (trades vs singles) +5. Confidence: **sure** ≥ 80 and 15 ahead of the
  next; **likely** ≥ 60; else **unsure**.
- Each row shows the folder, a few file names, the guess, the best candidate (cover, name, year, publisher, issue
  count) and other candidates; Frank can pick another or search by hand. **Import** adds the series from
  ComicVine with that folder as its location (no file is moved or renamed), then re-indexes that folder so its
  files mark issues Have. **Import all sure** does every sure row.
- Issues of an imported series that have no file are set **Skipped** by default, with a per-row and a page-wide
  "Want missing issues" switch: importing must not start a flood of downloads through auto search.
- Each import is a journal batch; undo removes the series (its files stay where they were).
- ComicVine lookups are cached per folder (`import_guesses`, folder, json, at) and done 10 at a time in the
  background with progress; the page fills in as they arrive.

---

## Data changes
One store migration adds: `cv_issue_details`, `tag_later`, `bad_releases`, `rss_seen`, `cv_week`,
`import_guesses`. Settings live in the existing settings table: `backup_dir`, `convert_cbr`, `write_comicinfo`,
`auto_search`, `auto_every_hours`, `auto_batch`, `auto_daily_downloads`, `rss_every_minutes`,
`releases_hidden_publishers`. All new settings appear in Settings with the existing save pattern.

## Errors
- Every background job (backup, auto search, RSS, tagging pass, conversion tool, import lookups) catches its own
  failures, says them once per change in the activity pane, and retries on its next turn. None can stop the
  others or the server.
- Conversion and tagging work on temp copies and only replace a file after verifying the new one.
- ComicVine busy (HTTP 420/503) ends the current pass quietly; the next one resumes.

## Testing
- Unit tests per module with fakes (no network, no real library): backup rotation and integrity failure;
  `to_cbz` with RAR and zip-named-cbr fixtures (made with the bundled unrar where available, else a stub runner);
  `comicinfo.build` against expected XML; auto-search priority and back-off ordering with a fixed clock; RSS
  matching and de-duplication; bad-release exclusion and next-pick retry, including the 3-a-day limit; releases
  week bounds and exclusion of catalogue volumes; importer name/year guessing and candidate scoring tables.
- Page tests (node) for the pure helpers each page uses.
- A dev-server browser check per sub-project on the scratch copy (never the real library or real logins).

## Out of scope (nice-to-haves, planned separately)
Notifications, story arcs and reading lists, OPDS and a web reader, alternate search names, ignore-words and
size filters beyond the current pick rules, torrent and GetComics sources, login and an API, series.json export,
file permissions, FTP.
