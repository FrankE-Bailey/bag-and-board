# GetComics source, with packs: plan

Spec: `docs/specs/2026-12-24-getcomics-source-design.md`. Branch `getcomics` (worktree
`D:\Programs\mylar-airdcpp-getcomics`). Each task: failing test first, then the code, then that test file green.
CRLF files keep CRLF (downloads.py, search_job.py, tests/test_matcher.py). No commits unless Frank asks.

1. **Zips in staging** — `filing.staged` counts `.zip`; `filing.unpack` handles zips (comics extracted unchanged and
   the zip recycled; pages-only renamed `.cbz`; else FilingError). Tests in `tests/test_filing.py`.
2. **Pack names** — `matcher.parse_pack`, `matcher.pack_covers`, `matcher.as_comic` (a `.zip` name read as `.cbz`
   for matching). Tests in `tests/test_matcher.py`.
3. **Hit fields** — `sources.Hit` gains `mirrors: tuple = ()` and `pack: tuple | None = None`; `LABELS`,
   `scoring.SOURCES`, `static/js/rules.js` gain `getcomics`. Tests: `test_sources`, `test_scoring`, `rules.test.mjs`.
4. **GetComics search** — `getcomics.py`: page parsing (search, sections), prefilter, file-name resolution, errors,
   pacing, post cache. Tests over `tests/fixtures/getcomics/*` with a fake HTTP layer (`tests/test_getcomics.py`).
5. **GetComics downloads** — worker queue, links in order, resume, retries, progress, busy. Same test file.
6. **Settings** — `source_set` NAMES/DEFAULTS/build; Settings box in `settings.js`; header status in `main.js`;
   badge colour in `app.css`. Tests: `test_source_set`, `test_server` (statuses include getcomics).
7. **Pack matching in the search job** — `_match` uses `pack_covers` for pack hits (`pack`, `how` on rows); `_mark_pick`
   prefers singles; `JobRunner.pack_cover(job_id, rid)`; `lookup` passes `pack` through. Tests in
   `tests/test_search_sources.py`.
8. **`packs.py`** — manifest write/read, `split()`. Tests in `tests/test_packs.py`.
9. **Pack queue** — `DownloadManager.queue` fans a pack out (folder, manifest, rows, dedupe); `tick` follows the pack
   folder, splits when finished, hands rows to their own folders, fails unfilled rows; `_orphans` rebuilds pack rows
   and splits after a restart; `_clear_done` leaves pack rows alone until split. Queue page shows "in pack …".
   Tests in `tests/test_downloads.py`.
10. **Dev server** — a fake GetComics source in `tools/devserver.py` (a single and a pack hit; downloads write small
    zips); page check of Settings, Finder rows and the queue.
11. **Verify** — full unittest suite (background) and `node --test tests/js/*.test.mjs`.
