# Automatic search Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or
> superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Bag & Board searches for Wanted issues by itself on a schedule, downloads the best picks within a daily
cap, watches Usenet RSS for new digital releases, and retries a failed download with the next-best result.

**Architecture:** A new `autosearch.py` thread picks issues from the catalogue and submits *scheduled* jobs to the
existing `JobRunner`; their auto-download goes through a gate (pipeline, daily cap, free space) before
`DownloadManager.queue_hit`. `rss.py` polls Newznab feeds and queues matches through the same gate.
`DownloadManager` records release faults in `bad_releases` and asks the runner for the next result.

**Tech Stack:** Python 3.10 standard library, SQLite (`store.MIGRATIONS`), plain ES modules for pages.

**Spec:** `docs/specs/2026-12-24-mylar-parity-core-design.md`, section 3 (sub-project C) plus 0c, Data changes,
Errors, Testing.

## Global Constraints

- Standard library only. Pages build DOM with `el()`; `grep -rc innerHTML static/js` totals 0.
- Never alter a downloaded archive. A failed file goes to the Recycle Bin (`downloads.recycle`).
- Secrets never appear in logs, errors or the activity pane (Newznab keys live inside NZB links).
- Settings live in `meta` via `settings_get`/`settings_set`, shown in Settings with the existing save pattern.
- Store migrations are append-only: the new one is `MIGRATIONS[19]` (user_version 19 → 20).
- Every background job catches its own failures, says them once per change in the activity pane, and retries next turn.
- Defaults: `auto_search` on, `auto_every_hours` 6, `auto_batch` 40, `auto_daily_downloads` 60, `min_free_gb` 5,
  `rss_every_minutes` 15, `rss_digital_only` on, `stall_hours` 12. First auto run ≥ 10 min after startup.
- Dead ends: 1 empty search → auto search waits 1 day; 2 in a row → "Dead end" for 7 days; 3+ → 30 days.
- Tests: targeted modules only (Frank's standing preference); test_server runs in the background.

## Review Focus

1. A restart must neither reset the schedule nor run at once: `auto_last_run` in `meta`, 10-minute floor.
2. The daily cap counts auto *and* RSS queues and is checked before every single queue, local midnight to midnight.
3. A manual search for a series cancels that series' scheduled job; a scheduled job never cancels a manual one.
4. An issue already downloading, held, or with files in staging is never queued again (pipeline check).
5. Our own faults (disk full, staging, unrar missing) never mark a release bad.

---

### Task 1: Store tables and the dead-end schedule

**Files:** `store.py`, `catalogue.py`, `tests/test_store.py`, `tests/test_catalogue.py`

- Migration 19: `auto_downloads(at real, issue_id text, source text, how text)`;
  `bad_releases(issue_id text, annual integer, name text, source text, why text, at real)` with index on
  `(issue_id, annual)`; `rss_seen(guid text primary key, at real)`.
- `catalogue._dead_until(h, now)` takes the issue's search history (newest first, up to 3) and returns the end of
  the wait for the run of empty searches at its head: 2 → +7 days, 3+ → +30 days, else None (shown as Dead end).
  `catalogue.next_try(h)`: the same plus 1 → +1 day; None when the latest search found something.
  `_dead_end_history` keeps 3 per issue. Docstrings/pages saying "14 days" updated.
- Tests: `test_dead_end_after_two_for_seven_days`, `test_dead_end_after_three_for_thirty_days`,
  `test_one_empty_search_is_not_a_dead_end`, `test_next_try_waits_a_day_after_one`, migration creates tables.

### Task 2: Auto-search candidates

**Files:** `catalogue.py`, `tests/test_catalogue.py`

- `Catalogue.auto_candidates(today: str, annuals_on: bool, now: float, limit: int) -> list` of issue dicts shaped
  like `missing_issues` (incl. `volume`, shape fields, `last_searched`), Wanted/Missing file in non-paused series
  (skip-annuals honoured), released (`effective date <= today`; undated last), `next_try <= now`.
  Order: released in the last 60 days and never searched; never searched; searched, oldest last search first.
- `Catalogue.search_issues(comic_id, issue_ids)`: the `missing_issues(…, "all")` dicts for those ids (spec 3c).
- Tests: priority order, unreleased excluded, paused excluded, waits honoured, limit.

### Task 3: Scheduled jobs in the runner

**Files:** `search_job.py`, `tests/test_search_job.py`

- `submit(..., scheduled=False)`. Scheduled: cancels nothing except an unfinished scheduled job of the same
  series. Manual: today's behaviour, but leaves running/queued scheduled jobs of *other* series alone.
- Scheduled jobs release their searches after `_auto_download`. `autopick` for scheduled jobs is
  `self.autogate(job_id, rids)` when set.
- `prune(now)`: finished jobs older than 24 h are dropped (released); called from `submit`.
- `next_result(job_id, issue_id, skip_names)`: the next best non-bad result row of that issue, or None.
- Tests: scheduled doesn't cancel manual; manual cancels same-series scheduled only; release after auto; prune.

### Task 4: Queueing without a job, pipeline check, the gate

**Files:** `downloads.py`, `autosearch.py` (gate only), `tests/test_downloads.py`, `tests/test_autosearch.py`

- `DownloadManager.queue_hit(name, hit, iss, job_id=None, rid=None) -> dict` holds today's per-rid code; `queue`
  looks up and calls it. Rows record `job_id`, `rid`.
- `DownloadManager.in_pipeline(issue_id) -> bool` (any row not failed, or a non-empty staging folder).
- `autosearch.Gate(store, dl, staging, settings, feed, clock)`: `allow(issue_id) -> (ok, why)` checks pipeline,
  daily cap (count of `auto_downloads` since local midnight), free space (`shutil.disk_usage(staging)`);
  `queue(job_id, rids, how)` queues allowed rids one by one, records each in `auto_downloads`, says the cap once.
- Tests: pipeline true for held/staging files; cap persisted (new Gate on same db), checked per queue; free space.

### Task 5: AutoSearch thread, routes and page

**Files:** `autosearch.py`, `server.py`, `static/js/views/work.js` (Wanted header) or the finder view,
`static/js/settings-groups.js`, `static/js/settings-model.js`, tests in `tests/test_autosearch.py`,
`tests/test_server.py`, `tests/js/settings-model.test.mjs`

- `AutoSearch(cat, runner, gate, settings, feed, clock, wall)`: `due(now)`, `run_once(manual=False)` (candidates →
  ≤ 8 series → one scheduled Smart job each with auto-download), `status()` → `{on, next_at, last:{at, searched,
  queued}, preview:[…]}`, `start()` thread (checks every minute).
- Routes: `GET /api/auto` (status + preview), `POST /api/auto/run`. Settings keys in GET/POST with validation.
- Wanted page line "Auto search: next run 14:00 · last run searched 23, queued 5", **Run now**, preview list.
  Settings → Searching group: auto search on/off, every N hours, issues per run, downloads per day, min free GB.
- Tests: first run ≥ 10 min after start, restart keeps schedule, grouping ≤ 8 series, off means no runs.

### Task 6: Usenet RSS

**Files:** `rss.py`, `newznab.py` (feed call), `server.py` wiring/settings, `tests/test_rss.py`

- `Newznab.newest(limit=100)`: `t=search&cat=7030` → fallback `t=search&q=` → `/rss`; same hit shape as search.
- `RssWatch(store, sources, cat, gate, settings, feed)`: every `rss_every_minutes`, unseen guids (14 days in
  `rss_seen`) matched against a name index of Wanted series via `matcher.judge`; queue when pick rules allow,
  digital (if `rss_digital_only`), not a bad release, gate allows. Off when no Newznab indexer is on.
- Tests: match, digital-only, dedupe, fallback chain, bad release skipped.

### Task 7: Failed downloads, retries, stalls

**Files:** `downloads.py`, `catalogue.py` (bad_releases rw), `search_job.py` (`bad` flag on rows), tests.

- `release_fault(error) -> bool`: source failure / damaged / no pages → True; staging, disk, unrar, recycle → False.
- On a release fault: record in `bad_releases`; recycle the staged file; drop the row and hold mark; remove the
  failed DC bundle / SAB history entry when the source supports it; then `runner.next_result` → `queue_hit`
  through the gate, or a one-issue scheduled job; at most 3 retries per issue per local day.
- Result rows get `bad: true` and `why: "failed before: …"`; `_mark_pick` never picks a bad row.
- Stall: no progress for `stall_hours` → abandon the same way without marking bad.
- Tests: classification, slot clearing + next-pick retry, expired-search fallback, 3-a-day limit, stall.

### Task 8: Dev-copy check and docs

- Dev copy: Wanted page line, Run now, preview, Settings group; RSS and retries via fakes only.
- `docs/todo.md`: automatic search to Done.
