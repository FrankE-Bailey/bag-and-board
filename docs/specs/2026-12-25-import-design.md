# Import and series detection — design

> **Hard rule: never alter a downloaded archive.** Import adds catalogue rows and, for Import from…, copies files
> byte for byte. No file is opened for writing, renamed or repacked.

Builds out section 5 of `2026-12-24-mylar-parity-core-design.md` on top of the Unmatched folders engine
(`unmatched.py`, `2026-12-24-unmatched-folders-design.md`) rather than beside it.

## Decisions taken with Frank (2026-12-25)

- Both situations, ongoing detection first: new folders that land in the library are noticed and turned into
  series; big batches (today's 36 folders) are worked through on the same page.
- A **sure** match inside the library is **added automatically**; likely and unsure ones wait on the page.
- Where: the library roots, plus **Import from…** any folder Frank points at.
- Import from… **copies** into the library layout, checks every copy byte for byte, leaves the originals, and then
  offers **Send originals to Recycle Bin** once a folder is fully copied.
- Section 1 (finding and judging folders) approved as presented; "build it and don't stop" — the rest below was
  decided by Claude and is recorded here.

## 1. Finding and judging folders

- `LibraryIndex` calls its pass listeners after every finished pass. The importer groups unmatched files by folder
  (as `UnmatchedFolders` does); a folder whose plan action is `add` (no catalogue series fits) and whose
  fingerprint (its files' names and sizes) changed since its last guess is queued. Folders the catalogue already
  explains (`link`, `files`, `rematch`) need no ComicVine lookup.
- One worker thread, one folder at a time, ComicVine priority `import`. Busy: the folder stays queued and the
  worker waits 10 minutes. An error is kept with the guess and tried again after 24 h or when the folder changes.
- **Guess:** name = the most common series name parsed from the file names (with "Vol 2", "TPB", "HC" taken off) when more than half the files agree,
  else the folder's own name (`folder_identity`, so "V2016" folders, and generic ones like "Trade Paperbacks", "Annuals" or "new", use the parent) with "(Digital)",
  "[...]", "Vol 2", "V2016", "(2016)" removed; year = the earliest parsed year, else the folder's year; highest
  issue number; whether the files look like collected books (marked trade volumes).
- **Score** each ComicVine result: exact normalised name +40; start year exact +35, within 1 +30; ComicVine issue
  count ≥ highest number +15; publisher matches a folder above +10; collected-vs-singles agreement +5.
- **Match preview:** the best candidate's issue list (`volume_issues`, cached for the process) is put in a
  throwaway `SeriesIndex` and every file is run through `match_in_series`: "38 of 40 files match".
  When the top two are within 15 points the runner-up is previewed too, and the one matching more files wins.
- **Confidence:** sure = score ≥ 80, ≥ 15 ahead of the next, ≥ 80 % of files match; likely = score ≥ 60; else
  unsure. Stored per folder in `import_guesses`.

## 2. Importing

- `Importer.import_folder(folder, volume_id, fmt, want_missing, auto)` adds the series **in place** through
  `trades.add_from_cv(..., folder=folder, issue_status=...)`; missing issues are **Skipped** unless
  "Want missing issues" is ticked (per card, remembered on the page). Then the folder is re-matched and the index
  woken; files that still don't match stay on the page as the folder's leftovers.
- Every import — automatic, from a card, or Import all sure — is a journal batch of kind `import` with one
  `import` entry (`{"comic_id", "folder"}`), so it shows in Filing history with Undo.
- A guess counts a file as matching only when its issue matches the volume **and** the series name in the file
  name is the volume's (with "Vol 2", "TPB" and the like taken off), so a folder of several series is never sure.
- **Automatic:** a sure guess, folder inside a library root (never a root itself), best volume not already in the catalogue, and the
  setting **Add sure matches automatically** (Settings → Library, on by default). Activity says
  "Imported X (2016) from <folder>: 38 of 40 files matched". The page lists recent automatic imports with Undo.
- **Import all sure** imports every sure card on the page (inside the library) in one go.
- The existing Unmatched page's "Add" goes through the same path (journalled, Skipped by default).

## 3. Undo

- Undoing an `import` entry removes the series: `Catalogue.remove_series(comic_id)` deletes the series, its issues,
  hand matches, search history and trades rows in one transaction; the folder is re-matched so
  its files show as unmatched again. Files are never touched.
- Refused, with the reason, before anything changes: when a file has been filed into the series since (a later
  `file` batch moved something into the folder it was imported into, or into the series' folder now), or when any of
  its issues is in the download pipeline (downloading, or downloaded and not filed yet).
- Once undone, a folder is never imported automatically again (its guess is kept, marked undone); it can still be
  imported by hand. That holds for a folder an Import from… undo left copies in, too.

## 4. Import from…

- The page takes a folder path (any drive), refused when it is in the library or holds the library (by name, or as
  the same folder under another name such as a share's network path). It is walked like a library root (same comic-file rules); every
  folder holding comic files gets a guess through the same engine (never automatic).
- Importing one copies each file to the folder the naming rules give the series
  (`naming.series_folder(first root, publisher, name, year)`), keeping its file name, via `<name>.partial` then a
  rename, never overwriting; each copy is compared byte for byte with its original before it counts. The series is
  added with that folder; the batch journals `mkdir`, `copy` and `import` entries.
- Undo of a `copy` entry sends the copy to the Recycle Bin only while its original is still there; otherwise the
  copy stays and the undo says so.
- When every file of an imported folder copied cleanly, **Send originals to Recycle Bin** appears; it recycles them
  (journalled as `recycle`) after comparing each copy with its original byte for byte. Originals on a network share
  stay: Windows has no Recycle Bin there and would delete them for good, so the page says to delete them by hand.
- ComicVine over budget or unreachable: the folder stays queued and is tried again later, never marked failed.

## Data

- Migration 16: `import_guesses(key text primary key, folder text not null, fingerprint text not null,
  state text not null, json text, checked_at real not null, error text)`.
- Setting `import_auto` (bool, default true).
- `Catalogue.add_cv_issues(..., status=None)`; `Catalogue.remove_series`; journal ops `import` and `copy`.

## API

- `GET /api/library/folders` plans gain `guess` (state, confidence, score, best, matched, total).
  `GET /api/library/folders/cv` answers from the cached guess when there is one.
- `POST /api/library/folders/apply` action `add` takes `want_missing`.
- `GET /api/import` → `{auto, queue, checking, recent}`; `POST /api/import/sure` imports every sure folder.
- `POST /api/import/scan {path}` → that tree's folders with guesses; `POST /api/import/copy {folder, volume_id,
  format, want_missing}`; `POST /api/import/originals {batch}` recycles a fully copied folder's originals.

## Errors

- No ComicVine key: guesses wait (state `waiting`) and the page says so. Busy: queued. A scan path that isn't a
  folder: 400. A copy target that already exists: that file is skipped and reported, never overwritten.

## Testing

- Pure: name guess, scoring, confidence, preview; fingerprinting; queue decisions.
- Importer with fakes: automatic import only when sure + inside roots + setting on; journalled; undo removes the
  series and refuses after a filing or with an issue in the pipeline; Busy keeps the folder queued.
- Copy: byte check, `.partial`, no overwrite, undo keeps copies whose original is gone; originals recycled.
- Server routes and the page's pure helpers.

## Review focus

1. A folder of one-shots or mixed series: the guess must not auto-import something with < 80 % of files matching.
2. A folder already being filed into, or a series already in the catalogue under another folder: never added twice.
3. Undo after files were filed into the imported series: refused, nothing changed.
4. Import from… onto a library folder that already has files of the same names: nothing overwritten.
5. ComicVine down or out of budget mid-queue: no crash, no endless retry loop, page still usable.
