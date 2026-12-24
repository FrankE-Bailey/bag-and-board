# GetComics source, with packs: design

**Goal.** GetComics (getcomics.org, Mylar3's "DDL" provider) as a fourth source beside DC, Easynews and usenet:
turned on in Settings, searched alongside the others, picked in the Finder, downloaded into staging with progress in
the queue, and filed by the existing filer. A GetComics **pack** (one post covering `#1 – 6`) is downloaded once and
fills every wanted issue of the search it covers.

**Ground rules** (as for every source): standard library only; `el()` only on the page; no secrets involved (GetComics
needs no login); the Recycle Bin, never a permanent delete; **never alter a downloaded archive** — a .zip that holds
comics is a container and is unpacked like a multi-part RAR (each comic's bytes copied unchanged); a .zip that holds
pages is a comic and is only renamed .cbz.

## Survey (2026-12-24): which of Mylar3's sources are still worth having

| Mylar3 source | Today | Decision |
|---|---|---|
| DDL (GetComics) | Search, RSS and post pages answer plain requests; "Download Now" `/dls/` links 302 to a direct file with ranges | **Built here** |
| GetComics mirrors | "Mirror Download" (a second direct server) and Pixeldrain (simple API) work; Mega needs AES (not in the stdlib); Mediafire, Terabox, Datanodes, Vikingfile, Userscloud are captcha/wait pages | Main, Mirror, Pixeldrain, in that order |
| Experimental (nzbindex) | nzbindex.com rebuilt, JSON search + NZBs, would feed SABnzbd | Viable, not wanted now (Frank) |
| Torznab + torrent client | Works with Prowlarr/Jackett (none installed) | Not wanted now |
| 32P, Demonoid, WWT, TPSE | 410 Gone / closed | Dead |
| DDL (External server) | Mylar-to-Mylar | Not applicable |

## 1. The source: `getcomics.py`

`GetComicsSource` (name `getcomics`, label "GetComics") with the usual interface: `search`, `release`, `download`,
`progress`, `busy`, `status`. One instance, one HTTP pace for everything it fetches: a request at most every
`GAP` = 2 s, a search page at most every `SEARCH_GAP` = 10 s (Mylar used 15 s).

**Search** `search(pattern, limit, cancelled)`:
1. GET `https://getcomics.org/?s=<pattern>` (a second page, `/page/2/?s=`, only when `limit` > 200, i.e. Smart
   Search seeds). GetComics' WordPress search drops zero-padded numbers ("Batman 028" finds nothing; "Batman 28"
   and "Batman #28" do), so the pattern's numbers are sent unpadded.
2. Parse `<article id="post-N">` → post id, `h1.post-title a` → link and title (HTML entities decoded, `–` → `-`).
   Body class `search-no-results` is an empty answer; a results page with no articles parsed is **"page layout
   changed"** (`SourceError("other")`, status `layout changed`).
   WordPress also needs every word in the title, so "Batman Dark Detective 3" never finds the `#1 - 6` post: when
   the pattern has an issue number, the series name alone is searched too (once per series per 30 min, best-effort:
   if it fails, only packs are missed), and the pack posts from it are added.
3. **Prefilter by title** (keeps page fetches few): every word of the pattern's series part must be in the title,
   and when the pattern has an issue number (not a year) the title must hold that number, or a range covering it.
4. For up to `MAX_POSTS` = 4 kept posts (in GetComics' order), read the post page (cached per source instance for
   30 min) and split it into **sections**: a `<strong>title</strong><br><strong>Language :</strong>… Size : N MB`
   header, then its `a.aio-*` buttons until the next header. A section's links: `Download Now` / `DOWNLOAD NOW`
   (main), `Mirror Download` (mirror), `PIXELDRAIN` / `Pixeldrain Link` (pixeldrain); other hosts are ignored. A
   section with none of the three is skipped.
5. **The real file name**, so the matcher and point rules see release tags: one HEAD of the main (else mirror)
   `/dls/` link without following the redirect, reading `Location`'s last path part; else Pixeldrain's
   `api/file/<id>/info` name; with neither, the section is skipped (a made-up name would mislead the matcher).
6. Each section becomes a `Hit("getcomics", "<post id>-<n>", name, size, key=<post id>-<n>, link=<main or mirror>,
   mirrors=(...rest...), pack=(first, last) or None)`. Size comes from the header ("179 MB", "1.2 GB"), or
   Pixeldrain's exact size. `pack` is set when `matcher.parse_pack` reads a range from the file name or title.

**Errors.** No answer → `unreachable` (and searches skip GetComics for 5 min, like Easynews); 403/503 with a
Cloudflare page ("Just a moment", `cf-` headers) → `limited`, "GetComics is behind a Cloudflare check right now",
status `blocked`; layout → as above. Each is said in the activity pane by the search job as for other sources.
The source never turns itself off.

**Download** `download(hit, target_dir)`: queued to worker threads (2 at a time), as Easynews does. For each link in
order (main, mirror, Pixeldrain `https://pixeldrain.com/api/file/<id>?download`): GET following redirects, the file
saved under the final URL's file name (made safe), into `<name>.part`, resuming with `Range` on retries (5 tries per
link, back-off), renamed when whole. A link that fails all its tries moves on to the next; all failing →
`failed` with the last reason. Progress per folder as `Progress`. `/dls/` links are never logged (they are
session-like tokens); the activity pane names the file and the host.

## 2. Packs

**Reading a pack** — `matcher.parse_pack(name)` → `PackParsed(series, first, last, year, tags)` or None, for names
like `Batman - Dark Detective 001-006 (2005) (digital) (Marika-Empire).zip` or the post title
`Batman - Dark Detective #1 - 6 (2005)`: a whole-number range `a-b` (a < b, b − a < 200) after the series, before
the tags. `matcher.pack_covers(name, issue)` → match score or None: series equal (as `score()` compares), issue a
whole number in `first..last`, and the wanted year within `year − YEAR_TOLERANCE … year + span + YEAR_TOLERANCE`
where `span = (last − first) // 12 + 1`. Only for series of format `issues`, and never in Upgrade mode.

**Matching** (`search_job._match`): a hit with `pack` set is judged by `pack_covers`, not `judge`. Its row has
`pack: "#1–6"` and `how: "pack #1–6"`. **The pick**: a pack is an issue's pick only when no single (non-trade,
non-variant, non-pack) result matched; Frank can always choose one by hand.

**Which issues a pack fills** (`JobRunner.pack_cover(job_id, rid)`): every issue of that job (not siblings) the pack
covers by `pack_covers` — the job's issues are the ones Frank asked to search, so the wanted ones.

**Queue** (`downloads.DownloadManager.queue`): picking a pack hit for issue #3:
- The pack downloads into its own folder `staging\pack.<sha1(source:key)[:8]>\` holding a `.pack` manifest (JSON:
  comic id, the hit's name, the source, and each covered issue: id, number, annual, series, year, volume, format).
- One row per covered issue that has no live download already (the picked issue first; an issue already queued
  keeps its own). The rows go in before the download starts (and come out again if it can't start), so a watcher
  pass never meets the pack folder without them and takes it for a leftover. Each row carries `pack` (the folder name) and `pack_name`, and shows the pack's progress.
- Queueing the same pack again (auto-download picks it for #2 and #4) is **ok** for every issue already in it: no
  second download, no error.

**Split** (`packs.split(pack_dir, staging, recycle)`), run by the watcher once the pack's download is finished:
1. `filing.unpack(pack_dir)` (zips and rar sets become their comics; §3).
2. Each comic file is matched to the manifest's issues with `matcher.judge`; the best-scoring file per issue is
   moved (rename) into `staging\<issue id>\` — a folder that already holds comic files is left alone and the issue
   counts as not filled.
3. Every file left (other issues, extras) goes to the Recycle Bin, then the empty pack folder is removed.
4. Returns `{issue id: file name or None}`. The rows then follow their own folders: a filled one is finished and
   filed by the existing filer; an unfilled one fails "not in the pack" (Retry is not offered: search again).

A split that fails (unpack error) writes `.held` into the pack folder with why; its rows fail with that reason; the
folder stays for Frank. **After a restart** a pack folder with a manifest and no live download is split by the
watcher's orphan pass, its rows rebuilt from the manifest.

## 3. Zips in staging (`filing`, every source)

`filing.staged()` counts `.zip` files as staged. `filing.unpack()` gains zips beside rar sets: a zip whose entries
include comic files has those extracted (flat, names made safe, bytes copied unchanged, an existing name is an
error) and the zip recycled; a zip of only images is renamed `<stem>.cbz`; anything else is "holds no comic".
Encrypted entries are an error.

## 4. Settings, page, scoring

- `source_set`: `NAMES` gains `getcomics`; default `{"enabled": False}`; nothing secret; built as
  `GetComicsSource(feed=...)`. The Test button searches "Batman" as for the others.
- `sources.LABELS`, `scoring.SOURCES`, `rules.js SOURCE_NAMES` gain `getcomics: "GetComics"`; a point rule can name
  it. Default rules unchanged.
- Settings → Sources: a GetComics box (on/off, Test, one line: "Searches getcomics.org and downloads directly.
  Packs fill every wanted issue they cover. No login."). `main.js` header status shows GetComics like Easynews.
- Finder: the `src-getcomics` badge colour; pack rows show "pack #1–6" in the existing `how` text.
- Queue rows of a pack show "in pack <name>" under the row's name.

## 5. Testing

- `tests/test_getcomics.py` over saved pages (`tests/fixtures/getcomics/`: two search pages, an empty one, a single
  post, a pack post) and a fake HTTP layer: articles parsed, empty vs layout-changed, prefilter, sections and their
  links, file name from `Location`, Pixeldrain fallback, Cloudflare page, pacing, downloads with resume, mirror
  fallback, failure after every link.
- `test_matcher`: `parse_pack` / `pack_covers` on file names and post titles, year span, non-ranges.
- `test_search_sources`: pack rows, the pick prefers a single, a pack picked only when alone, `pack_cover`.
- `test_downloads`: pack queue → manifest + one row per covered issue, dedupe, split hand-off to rows, not-in-pack
  failure, restart rebuild.
- `tests/test_packs.py`: split on built zips (filled, extras recycled, occupied folder, held on error).
- `test_filing`: zip of comics, zip of pages, zip of nothing.
- `test_source_set` / `test_server`: the new name, defaults, statuses; `rules.test.mjs`: the new source name.
- `tools/devserver.py`: a fake GetComics source (a single and a pack) for a page check of Settings, Finder rows and
  the queue.

## Out of scope

nzbindex, Torznab/torrents, GetComics' RSS feed (no RSS for any source yet), FlareSolverr, Mega/Mediafire, packs on
other sources, packs in Upgrade mode.
