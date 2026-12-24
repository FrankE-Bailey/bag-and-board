# Mylar parity, core: design

> **Hard rule (Frank, 2026-12-24): never alter a downloaded archive.** On the DC++ hubs (Comic Shack, Prime) an
> altered file is a repack, punished by a warning or ban: added metadata, removed ads or scanner pages, a format
> change. Filing and every library tool may move and rename files (the contents and so the DC++ hash stay the same)
> and may unpack a multi-part RAR download, but never rewrite, convert or tag one. CBR→CBZ (2b) is dropped.
> ComicInfo.xml writing (2c) is replaced by keeping ComicVine's details in the app database (`cv_issue_details`,
> `issue_details.py`), fetched on queue and in the background; a misnamed archive is only renamed (`sniff.py`).
> Anything below that writes into a comic file is superseded by this rule.

**Goal.** Bag & Board stops needing Mylar for anything, and does the core jobs better. Seven features, built as
five sub-projects in this order; each one ships working on its own.

**Frank's decisions (2026-12-24).** Automatic search downloads the best pick, like Mylar, and watches Usenet RSS.
ComicInfo.xml is written in full from ComicVine. CBR→CBZ happens at filing and as a library tool for existing
files. The releases view shows Frank's series plus everything new on ComicVine, with Add series. An Opus
adjudicator stands in for Frank at the spec, plan and final-review gates.

**Revision 3** takes in the adjudicator's required changes R1–R15 and N1–N3 and suggestions S1–S7 and S-a–S-d
(S8 went to the extras spec). Approved by the adjudicator on that basis. Section references to them are in brackets.

**Ground rules carried from earlier phases.** Standard library only. Pages build DOM with `el()`; `innerHTML`
stays at 0. Everything that changes the library goes through the journal (Filing history) and can be undone.
Secrets never appear in logs, errors or the activity pane. New features act only at switchover position 3, except
backups (any position). Settings live in the `meta` table through `settings_get`/`settings_set` [S6].

---

## 0. Shared groundwork (built with the first sub-project that needs it)

### 0a. ComicVine budget [R11]
- `ComicVine.remaining()` returns calls left in the current rolling hour (the client's existing 180/hour budget).
- Every call names a priority: `user` (Add series, a page lookup a person asked for), `filing` (tags for a file
  being filed), `releases`, `refresh` (catalogue pass, trades pass), `import`, `bulk` (library tagging,
  `tag_later`). A call is refused with `ComicVineBusy` when `remaining()` is below the priority's floor:
  user 0, filing 10, releases 30, refresh 40, import 60, bulk 80. So background work always leaves room for
  what a person is doing.

### 0b. Journal kinds [R4]
- `journal.KINDS` gains `convert`, `tag` and `import`; Filing history renders each with its own wording
  ("Converted 12 files in Batman (1940)", "Tagged 40 files in Air (2008)", "Imported Concrete (1987)").

### 0c. Pipeline check [R2]
- `DownloadManager.in_pipeline(issue_id) -> bool`: true when the issue has any download row (queued,
  downloading, finished, filed-but-not-cleared, held) or a non-empty staging folder. Auto search, RSS and
  retries never queue an issue that is in the pipeline.

---

## 1. Backups (sub-project A)

- `backups.py` copies `app.db` with SQLite's online backup API to `<backup_dir>/app-YYYY-MM-DD-HHMM.db`, then
  runs `pragma integrity_check` on the copy; a copy that fails is deleted and the failure said (level error).
- Schedule: once a day, the first time the app is up after 03:00 local, and at startup if the newest backup is more
  than 24 h old. **Back up now** in Settings → Library → Backups.
- Keep the newest 7 daily copies plus the newest copy of each of the last 4 ISO weeks; older ones are deleted
  (they are the app's own files, not library files).
- `backup_dir` setting, default `data/backups` next to `app.db`; any folder, including another drive [S6].
  Settings shows the folder, newest backup's time and size, and how many are kept.
- Restore is manual, documented in the README (stop the app, copy a backup over `app.db`, start it). The README
  says backups hold the ComicVine key and source logins stored in `app.db`, so keep them private [S6].

## 2. Filing upgrades: CBZ and ComicInfo.xml (sub-project B)

### 2a. Filing order [R10]
1. **Sniff** the first bytes of the downloaded file (`PK\x03\x04` zip, `Rar!` rar) and fix the extension to match
   (`.cbz`/`.cbr`) before anything else.
2. **Check and confirm** the file as downloaded (existing `check()`/`confirm()`).
3. **Convert** (if `convert_cbr`, default on) a CBR to CBZ.
4. **Tag** (if `write_comicinfo`, default on).
5. **Place** it in the library.
If conversion of a CBR that passed the check fails, the CBR is filed as it is, the failure is said, and it shows in
Convert & tag; filing is not held. If tagging fails, the file is placed untagged and added to `tag_later`.

### 2b. CBR→CBZ
- `convert.py`: `to_cbz(path, workdir) -> new_path`. Extract with the existing unrar helpers into a temp folder in
  staging, require at least one page, write a ZIP with `ZIP_STORED` in the archive's own entry order, keeping any
  ComicInfo.xml. Verify `testzip()` is None and the page count equals the source's. Any failure leaves the CBR
  untouched and says why.
- **At filing** the CBR, once converted in staging, is simply removed from staging (it was never in the library).
- **Library tool — Convert & tag page** (Work menu): lists library CBRs by series with counts and converts a
  chosen series or "next 50" in the background, one file at a time, with progress in the activity pane.
  - Originals are **moved**, journalled, into an app-managed originals folder on the same drive:
    `<library root>\.bagboard-originals\<batch id>\` (never through the Windows Recycle Bin, which silently
    purges when full) [R4].
  - Undo of a convert batch moves each original back and moves the CBZ into the originals folder.
  - Originals older than `originals_keep_days` (default 30) are sent to the Recycle Bin by a daily tidy.
  - Before each file the tool checks free space on that drive and stops, saying why, below
    `min_free_gb` (default 20) [R4][S3].
  - A file is skipped when a `.cbz` of the same name already exists beside it [R10].
  - The library index is told about each replacement.
  - The library index, Import's folder scan and the Convert & tag lists all skip `.bagboard-originals` folders
    [N1].
  - Undo of a convert batch older than `originals_keep_days` says its originals have gone to the Recycle Bin [S-c].

### 2c. ComicInfo.xml
- `comicinfo.py`: `build(info, cv_issue, volume) -> bytes` for the ComicInfo 2.0 schema: Series, Number, Count
  (the volume's issue count), Volume (series start year), Title, Summary (HTML stripped), Year/Month/Day (cover
  date), Writer, Penciller, Inker, Colorist, Letterer, CoverArtist, Editor (from person credits by role),
  Publisher, Characters, Teams, Locations, StoryArc, Web (ComicVine URL), PageCount, LanguageISO `en`, Format
  ("TPB", "Hardcover", "Graphic Novel", "One-Shot" for collected/one-shot series), Notes
  `Tagged by Bag & Board on <date> [CVDB<issue_id>]` (the form ComicTagger, Komga and Kavita recognise) [R12].
- `write(zip_path, xml)` rewrites the zip with the new ComicInfo.xml replacing any old one, through a temp file
  and `os.replace`, after verifying the temp zip.
- `ComicVine.issue(issue_id)` fetches one issue with `field_list` naming name, description, cover_date,
  store_date, person_credits, character_credits, team_credits, location_credits, story_arc_credits,
  site_detail_url, volume [R12]. Results are cached in `cv_issue_details` (issue_id, json, fetched_at).
- **When the details are fetched [S4]:** when a download is queued (priority `filing`), in the background, so
  filing (inside `Filer.lock`, on the watcher thread) never waits on ComicVine. At filing the cache is used; if
  it is empty, the file is tagged with the basics we store and the issue goes into `tag_later`.
- **tag_later** is worked through by the catalogue refresh at priority `bulk`; each re-tag is a `tag` journal
  entry.
- **Library tagging** (Convert & tag page, "Tag" for CBZs without our `[CVDB…]` note), by series or next 50, at
  priority `bulk`; the page shows an estimate ("about 6 h at the current ComicVine budget") [R11].
- A `tag` journal entry stores the file's previous ComicInfo.xml bytes (or "none"); undo writes them back. No
  copy of the whole file is kept [R4]. If the file has since been renamed, converted or removed, undo says so for
  that file instead of failing silently [S-c].
- `filing.confirm` still reads an existing ComicInfo.xml before we overwrite it.

## 3. Automatic search and failed downloads (sub-project C)

### 3a. Scheduled search jobs [R1][R8]
- `JobRunner.submit(..., scheduled=False)`. A **scheduled** job never cancels another job, and only a job for the
  **same series** cancels it. A manual search keeps today's behaviour for manual jobs and, for a scheduled job of
  the same series, takes over its issues (the scheduled job is cancelled).
- Download rows record the `job_id` and `rid` they came from.
- A scheduled job releases its source searches (`_release_all`) once its auto-download step is done.
- Finished jobs, manual or scheduled, are dropped from `runner.jobs` 24 h after they finish (releasing anything
  still held).

### 3b. Auto search
- `autosearch.py`: an `AutoSearch` thread. Settings: `auto_search` (default on), `auto_every_hours` (6),
  `auto_batch` (issues per run, 40), `auto_daily_downloads` (60).
- **When:** the first run is 10 minutes after startup at the earliest [S5]; afterwards `auto_every_hours` after the
  last run's start. The last-run time is stored in `meta`, so a restart neither resets the schedule nor runs at
  once [R5].
- **What:** up to `auto_batch` issues that are Wanted (incl. Missing file), in a non-paused series, **released**
  (effective date — store date, else cover date — today or earlier; undated issues included but last) [R6], not
  dead-ended (below), and not in the pipeline (0c). Priority:
  1. released in the last 60 days and never searched;
  2. never searched;
  3. searched before, oldest last search first.
  Issues of one series go in one scheduled job (Smart Search on, auto-download on), at most 8 series per run.
- **Dead ends — one rule for the page and auto search [R6][S-a]:** after 1 fruitless search auto search waits
  1 day; after 2 an issue is a **Dead end** (on the pages too) for 7 days; after 3 or more, 30 days (replacing
  "two, then 14 days"). The Wanted and Dead ends pages show the same dates auto search uses.
- **Daily cap [R5]:** a table `auto_downloads(at, issue_id, source, how)` records each auto/RSS queue. The cap is
  checked **before every queue**; "a day" is local midnight to midnight. At the cap, auto search and RSS stop
  queueing (searches may still run and show results) and say so once.
- **Free space [S3]:** auto search and RSS don't queue when the staging drive has less than `min_free_gb`.
- The Wanted page shows "Auto search: next run 14:00 · last run searched 23, queued 5", **Run now**, and a preview
  of the issues the next run would pick [S5].

### 3c. Queueing without a job [R7]
- `DownloadManager.queue_hit(source_name, hit, issue) -> result dict` holds today's queueing code; `queue(job_id,
  rids)` looks each rid up and calls it.
- The issue dict is the one the search route builds today (`issues_for` in server.py); that builder moves to
  `catalogue.py` (`Catalogue.search_issues(comic_id, issue_ids)`) so the server, AutoSearch and RSS share it.

### 3d. Usenet RSS
- Every `rss_every_minutes` (15; off when no indexer is on) each enabled Newznab indexer is asked for its newest
  comics: `t=search&cat=7030` with no query, newest first, limit 100; if the indexer rejects that, `t=search&q=`,
  then its `/rss` endpoint [S7]. Calls use the existing limited/pause handling.
- Each item becomes a `Hit` exactly as a Newznab search result does (title, size, guid, the NZB link SAB fetches).
  New items (by guid, remembered 14 days in `rss_seen`) are matched to Wanted issues with `matcher.judge`
  through a name index of Wanted series (normalised name → issues).
- A match is queued with `queue_hit` when: it passes the pick rules, it is digital by `matcher.is_digital`
  (setting `rss_digital_only`, default on — scans are left for the scheduled search, which compares every
  source) [R15], it isn't a bad release, the issue isn't in the pipeline, and the cap and free space allow.
- DC and Easynews have no feed; the scheduled search covers them.

### 3e. Failed downloads
- Table `bad_releases(issue_id, annual, name, source, why, at)`. **Only faults of the release** make it bad [R9]:
  the source reports a failure (SAB verification or unpack failed, DC bundle failed, Easynews transfer error),
  or the downloaded archive is damaged or holds no pages. Our own faults never do: unrar missing, a conversion
  error, couldn't create or move into staging, disk full, Recycle Bin errors, name/ComicInfo mismatches.
- Bad releases are never the pick for that issue: results carry `bad: true` and "failed before: <why>"; RSS skips
  them; a person can still press Download.
- **Retry [R3][R8]:** on a bad release the download manager
  1. clears the staging slot: the failed file goes to the Recycle Bin, the hold mark is removed, and the failed
     DC bundle / SAB history entry is removed at the source so its folder no longer reports progress;
  2. asks the runner for the job's next-best non-bad result for that issue; if the job is still held, queues it
     ("trying the next result"); if the job is gone or its DC search expired, submits a one-issue scheduled job
     for that issue at once.
  Clearing the slot also **drops the issue's download row**, so the retry passes the pipeline check [N2].
  "Still held" means the job is still in `runner.jobs` [S-d].
  At most 3 automatic retries per issue per local day; then the issue waits for its normal turn.
- **Stalled downloads [S2]:** a download with no progress for `stall_hours` (12) is abandoned the same way
  (slot cleared and row dropped, next result tried), without marking the release bad.

## 4. Releases (sub-project D)

- A new page **Releases** (main menu), one week at a time (Monday–Sunday), previous/next/this week.
- **Your series:** catalogue issues whose effective date falls in the week, grouped by publisher, with cover,
  status (have / wanted / skipped) and the usual issue actions.
- **New on ComicVine:** issues with a store date in the week (`issues` filter `store_date:<mon>|<sun>`, paged, at
  most 5 pages; the page says when the cap cut the week short [R13]), excluding volumes already in the
  catalogue, grouped by publisher, each with **Add series** (the existing add dialog, format pre-guessed).
  Publishers come from a batched `volumes` lookup (`filter=id:a|b|…`, up to 100 ids a call), cached in
  `cv_volume_publisher` [R13]. Frank can hide publishers (setting `releases_hidden_publishers`).
- **Pull-list behaviour [S1]:** issues in this week's and next week's ComicVine list whose volume **is** in the
  catalogue are added with `add_cv_issues(..., mark_refreshed=False)` (Wanted, or Skipped if the series is
  paused), so new issues appear without waiting for the weekly series refresh, and the series' own next full
  refresh is not pushed back [N3].
- The ComicVine week list (`cv_week`: week, json, fetched_at) is fetched on a schedule — this week and next, once a
  day at priority `releases` — and on page open if older than 24 h. Past weeks are kept. The page shows the cache
  straight away.

## 5. Import existing folders (sub-project E)

- A new page **Import** (Work menu) finds candidate folders: folders under the library roots holding comic
  files, none matched by the library index to a catalogue series, and not inside a catalogue series' folder.
  Nested folders count separately ("Batman/V1940", "Batman/V2016").
- `importer.py` guesses each folder's name, year and count:
  - name: the most common parsed series name across its files, else the folder name with "(2016)", "V2016",
    "Vol 2" and scene tags removed; the parent folder's name when the folder is only a volume ("V2016");
  - year: the earliest parsed year among files, else a year in the folder name;
  - file count and highest issue number.
- ComicVine candidates come from `search_volumes(name)` (priority `import`), scored: exact normalised name +40,
  start year within 1 +30 (exact +35), ComicVine issue count ≥ highest number +15, publisher matches a folder above
  +10, collected-vs-singles agreement +5.
- **Match preview [R14]:** for the best candidate (and any candidate Frank picks) its issue list is fetched
  (`volume_issues`, cached) and every file in the folder is run through `library_index.match_file` against it:
  "38 of 40 files match". Confidence: **sure** = score ≥ 80, 15 ahead of the next, and ≥ 80 % of files match;
  **likely** = score ≥ 60; else **unsure**.
- Each row shows the folder, some file names, the guess, the best candidate (cover, name, year, publisher, issue
  count, files matched) and other candidates; Frank can pick another or search by hand.
- **Import** adds the series with `trades.add_from_cv(..., location=<folder>, issue_status=...)` — new parameters:
  the folder is used as is (nothing moved or renamed) and issues are inserted in the **same transaction** with the
  given status [R14]. Default status for issues with no file: **Skipped**, with a per-row and page-wide "Want
  missing issues" switch, so importing never floods auto search. Then the folder is re-indexed; files that still
  don't match go to the existing Unmatched page for manual assignment.
- **Import all sure** imports every sure row.
- **Undo [R14]:** each import is an `import` journal entry; undo removes the series and its issues through
  `Catalogue.remove_series(comic_id)` and leaves files untouched. `remove_series` also clears the series' rows in
  `files` and assignments, its search history and bad releases. Undo is refused, with the reason, if anything has
  been filed into the series since, or if any of its issues is in the pipeline [S-b].
- Guesses and lookups are cached per folder (`import_guesses`) and run 10 at a time in the background; the page
  fills in as they arrive.

---

## Data changes
Store migrations add: `cv_issue_details`, `tag_later`, `bad_releases`, `rss_seen`, `auto_downloads`, `cv_week`,
`cv_volume_publisher`, `import_guesses`; download rows persist `job_id`/`rid` where rows are persisted. Settings in
`meta`: `backup_dir`, `convert_cbr`, `write_comicinfo`, `originals_keep_days`, `min_free_gb`, `auto_search`,
`auto_every_hours`, `auto_batch`, `auto_daily_downloads`, `rss_every_minutes`, `rss_digital_only`, `stall_hours`,
`releases_hidden_publishers`, plus `auto_last_run`. All appear in Settings with the existing save pattern.

## Errors
- Every background job (backup, auto search, RSS, releases fetch, tagging, conversion tool, import lookups,
  originals tidy) catches its own failures, says them once per change in the activity pane, and retries on its
  next turn. None can stop the others or the server.
- Conversion and tagging work on temp copies and replace a file only after verifying the new one.
- `ComicVineBusy` (rate limit or budget floor) ends the current pass quietly; the next resumes.

## Testing
- Unit tests per module with fakes (no network, no real library): backup rotation and integrity failure; sniffing
  and `to_cbz` (RAR via a stub runner, zip-named-cbr); originals folder move/undo/tidy and free-space stop;
  `comicinfo.build` against expected XML incl. `[CVDB…]`; ComicVine budget floors; scheduled jobs not cancelling
  each other and manual takeover; auto-search priority, release date rule, new dead-end schedule; cap persisted
  across a restart and checked per queue; pipeline check incl. held rows; RSS matching, digital-only, dedupe,
  fallbacks; bad-release classification (release faults vs our faults), slot clearing and next-pick retry incl.
  expired search fallback and 3-a-day limit; stall abandonment; releases week bounds, publisher batching, pull-list
  adds; importer guessing, scoring, match preview, Skipped default, undo refusal.
- Page tests (node) for the pure helpers each page uses.
- A dev-server browser check per sub-project on the scratch copy (never the real library or real logins).

## Out of scope (see the extras spec)
Notifications, story arcs and reading lists, OPDS and a web reader, alternate search names, hard filters, torrent
and GetComics sources, login and an API, a drop folder.
