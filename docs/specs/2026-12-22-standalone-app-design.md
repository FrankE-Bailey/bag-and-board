# Standalone comic app: design

Date: 2026-12-22
Status: approved 2026-12-22.

## Goal

One app that replaces Mylar and does the job the way you collect: complete runs per volume,
digital over scans, Digital-Empire as the gold standard, every issue visible as a cover, and
nothing ever lost. AirDC++ and SABnzbd stay as engines the app runs and watches, so from your
side there is one app.

This project (`mylar-airdcpp`) grows into it. The working parts stay: the matcher with its
year and volume rules, Smart Search with seeds, the download queue, the library page-size scan,
and upgrade mode. The Mylar pieces are swapped out one at a time, and the app works at every step.
It keeps its name until you choose a new one.

## Decisions

| Question | Decision |
|---|---|
| Aim | One app, fewer moving parts. Hidden engines are fine |
| Sources | DC hubs, usenet and Easynews |
| Catalogue | ComicVine as the backbone, Metron for variant covers, both cached |
| Switchover | Side by side with Mylar, then a switch you flip |
| Naming | An editable template that keeps release tags |
| Project | Grow this project, standard-library Python as now |

## Features carried over from your Mylar fork

Found in `F:\Projects\Github Repos\_mirror-backup\mylar3-easynews-ddl.git`:

- **Bookshelf cover gallery** (`feature/bookshelf-view`): covers, size slider, lightbox, download button.
- **Variant cover inventory** (`feature/variant-covers`, plus newer work only in `wip/variant-covers-uncommitted`):
  detection rules, the `Variants` subfolder, and a 730-name test list.
- **Result scoring** (`feature/result-scoring`): point rules with a label, type, value and score.
- **Easynews source** (`easynews-ddl-provider`, `easynews-ddl-pr`): JSON search and HTTP download.
- **Configurable naming and metadata display**: no branch found. It's designed fresh here.

## 1. Overall shape and catalogue

| Part | Job | Comes from |
|---|---|---|
| Catalogue | Which series and issues exist | Mylar's DB, then our own |
| Library | What's on disk: file, page height, digital or scan, variant | `library.py`, extended |
| Wanted | Catalogue minus library, plus scans worth upgrading | Mylar's Wanted, then our own |
| Sources | DC, usenet and Easynews behind one interface | `airdcpp.py`, plus new ones |
| Scoring and filing | Pick the best result, name it, put it in place | The matcher, plus Mylar's filing replaced |
| Engines | Start and watch AirDC++ and SABnzbd | New |

All state lives in one SQLite database, `data/app.db`, which replaces the JSON caches.

**The catalogue:**
- **Series:** ComicVine volume ID, name, start year, publisher, and a Metron ID once matched.
- **Issues:** ComicVine issue ID, number, cover date and cover URL, plus variant covers from Metron.
- **Import:** the series list comes from `mylar.db` once, with ComicVine IDs carried over unchanged.
- **Refresh:** ongoing series weekly, finished series every few months, as a slow trickle that stays
  inside ComicVine's limit of about 200 requests an hour per type of lookup.
- **Covers:** downloaded once to `data/covers/`.
- **API keys:** you enter your ComicVine and Metron keys in Settings.

## 2. Library and Wanted

**The library scan:**
- **What it reads:** every comic file under the library roots (`Q:\Comics\! --- ! Mylar ! --- !` to start,
  with more roots allowed in Settings). It doesn't rely on Mylar's list.
- **Matching files to issues:** the folder gives the series and volume (`Publisher\Series\V1940`), and the
  filename gives the issue number, using the matcher's parsing. Files it can't place go to an
  **Unmatched** list, where you assign them once.
- **What it records per file:**
  - size and modified time, so only new or changed files are re-read
  - page height
  - digital or scan
  - release tags and group
  - whether it's a variant or cover-only file, using the fork's detection rules and test list

**Status of each issue:**

| Status | Meaning |
|---|---|
| Have: digital | Done |
| Have: scan | Listed in Upgrade to digital |
| Wanted | In the catalogue with no file. Issues not yet released wait until their date |
| Skipped | Not wanted, per issue or per series (e.g. annuals) |
| Dead end | Searched and not found. Retried after a while, not on every run |

**Duplicates:** two files for one issue are shown side by side with their scores. You pick the one to keep,
and the other goes to the Recycle Bin. Until the app takes over filing, it reports duplicates and doesn't touch them.

**Variants** are listed with the issue they belong to. They're moved into a `Variants` subfolder only once
the app files.

## 3. Sources, scoring and engines

**Every source can** search, start a download and report progress. Smart Search, seeds and scoring work the
same whatever the source.

| Source | Search | Download |
|---|---|---|
| DC hubs | AirDC++ search, as now (Smart Search, seeds, 2 s gap) | AirDC++ |
| Usenet | Newznab indexers (the ones Mylar uses; you re-enter their keys) | SABnzbd, via its API |
| Easynews | Its JSON search, ported from the fork | The app, over HTTP with resume |

Sources are searched side by side, each at its own pace, and all results go into one pool.

**Scoring has two layers:**
1. **Hard rules (pass or fail):** series, number, year and volume checks from the matcher, plus digital-only
   in upgrade mode. A wrong issue never wins on points.
2. **Point rules:** each has a label, a type (contains, regex, size range or source), a value and a score.
   The defaults are: `digital` +, `Empire` +, `hybrid` −, and a preferred source +. The activity pane shows the
   winner's breakdown, e.g. "+10 digital, +5 Empire, +2 DC".

**Engines:**
- **AirDC++** is the Windows desktop app (`Q:\AirDC\AirDC.exe`); its headless version is Linux-only. The app
  starts it minimised if it isn't running, restarts it if it dies, and drives it through its API.
  Running the Linux version under WSL is a later option.
- **SABnzbd** gets the same treatment: the app starts it, watches it and sends it NZBs.

## 4. Filing and switchover

**What happens to a finished download:**
1. **It lands in staging:** `q:\Media\mylar_airdc\<IssueID>\` (DC, Easynews) or SABnzbd's completed folder.
2. **Unpack and check.** Rar sets are unpacked, the archive must open, and the page height is measured.
3. **Confirm the issue.** The matcher checks the name, and `ComicInfo.xml` is checked too if the archive has one.
4. **Decide:**
   - **New issue:** file it.
   - **Digital replacing a scan:** upgrade it, with the old file going to the Recycle Bin.
   - **Not better than what you have:** it goes to the Recycle Bin and the reason is logged.
5. **Name and place it.** The template gives `Batman 402 (1986) (digital) (Empire).cbz`, placed in
   `Publisher\Series\V<year>`, with the folder created for a new series. Variants go to `Variants`.

**Safety:**
- Never overwrite a file.
- Nothing is deleted outright; replaced files go to the Recycle Bin.
- Every move and rename goes into an undo journal and can be reversed from the UI.

**The switchover** is one setting:

| Position | Who files | Mylar |
|---|---|---|
| 1. Mylar files (start here) | Mylar, via forceProcess and today's 10-minute fallback | Running as now |
| 2. App files | The app | Running, and told to recheck so it stays in step |
| 3. Mylar off | The app | Not contacted |

**The library rename tool** is available from position 2. It previews old → new names for a series or the whole
library, applies all or some of them, and journals every change.

**Tagging archives with `ComicInfo.xml`** is left out at first. It rewrites every archive, so it's a later,
opt-in feature.

## 5. Interface

Plain HTML and JavaScript served by the app, with no framework.

**Library (home):**
- series cards with a cover and counts, e.g. `412/850 · 61% digital`
- filters: publisher, ongoing or ended, has Wanted, has scans
- quick search
- **Add series:** search ComicVine by name and pick the volume.

**Series page:**
- **Cover gallery**, from the Bookshelf branch:
  - responsive grid
  - size slider at top right
  - lightbox with ← → and the keyboard
  - download or open button on each cover
- **Missing issues** show as faded catalogue covers with a Search button. This is a toggle.
- **Badges:** digital, scan (with height in px), wanted, dead end, and a variant count that opens that issue's variants.
- **A list view** as the alternative.

**Work pages:**
- Wanted
- Upgrade to digital
- Dead ends
- Unmatched files
- Duplicates
- Variants

Smart Search stays as a tick box.

**Activity and queue:** these stay as they are, with relative times and automatic clean-up.

**Settings:**
- library roots
- sources and keys
- scoring rules table
- naming template with a live preview against a real issue
- display fields
- switchover setting

**Display fields:** you choose which fields appear on cover cards and as list columns from one set: number, year,
cover date, tags, group, page height, source and file size. The naming template uses the same field names.

## Build order

Each phase leaves a working app, running side by side with Mylar.

1. **Database and catalogue:** `data/app.db`, the import from `mylar.db`, and ComicVine refresh.
   Reads move off `mylar.db`.
2. **Library and Wanted:** match files to issues, tags, variants, Unmatched, duplicates, statuses and dead ends.
3. **Interface:** library grid, series gallery, work pages and display fields.
4. **Sources and scoring:** the source interface, Easynews, Newznab plus SABnzbd, and point rules.
5. **Filing:** the pipeline, the undo journal, switchover positions 2 and 3, and the rename tool.
6. **Engines:** start and watch AirDC++ and SABnzbd.
7. **Metron:** variant covers per issue.

## Later (see `docs/backlog.md`)

- Hands-off batch mode.
- Take a whole run from one user's filelist.
- Remember dead ends (partly covered by the Dead end status here).
- `ComicInfo.xml` tagging.
- Headless AirDC++ under WSL.
