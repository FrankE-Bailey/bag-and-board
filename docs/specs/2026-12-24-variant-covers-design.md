# Variant covers — design

> **Hard rule (applies to every part of this design): never alter a downloaded archive.** On the DC++ hubs an
> altered file is a repack (warning or ban). Variant files may be moved and indexed; their contents are only ever
> read (to show a cover), never written.

## What Frank asked for

- "We get a number of variant covers on the issue display with a click-through to the variant view page."
- "Grab all the variants you can find and tie them to their original issues while you're at it — like the
  Supergirl: Woman of Tomorrow ones."
- Collected variants **move into their series** (chosen over indexing them where they lie): matched files go to
  `<series folder>\Variants\`, undoable from Filing history; unmatched ones stay put and are listed.

## Where things stand (2026-12-24, master f264854)

- `variants.py` tells a variant cover file from a full issue by name and size. 104 comic files on Q: pass it:
  70 under `Q:\Comics` (some in `!Pre-Mylar` and `New`, outside the library root), 34 under
  `Q:\Media\mylar_complete` (e.g. `Supergirl Woman of Tomorrow (2021)\Variants\`, 9 files).
- The library index flags 14 variants and ties **none** to an issue: `library_index._in_variants_folder` only
  accepts a subfolder named exactly `variants`, and the library's folders are called `Variant Covers`, so
  `match_file` answers "folder isn't a series".
- Issue cards already have a "N variants" badge (`fields.js`) opening a small popover (`series.js
  showVariants`): a list of paths with Open buttons. It never shows, because no variant is tied.
- `filing.VARIANTS = "Variants"` is the subfolder filing and the Variants page move variants into.

## Design

### 1. The index understands variant folders

- `variants.VARIANT_FOLDERS = ("variants", "variant covers", "variant")`, compared case-insensitively.
  `_in_variants_folder` uses it, so a file in `<series folder>\Variant Covers\` (or `Variants`, `Variant`) is
  matched against its series folder exactly as a file in the series folder is, by number and year.
- A file in such a folder is always a variant (as today for `Variants`), whatever its size.
- Nothing moves for this: the next library pass ties the in-library ones (Star Wars: Ahsoka, Darth Vader…).
- Work pages that test for a `variants` folder (`work.js inVariants`) use the same three names.

### 2. Collect variants (one job, preview then apply)

A new `variant_collect.py`, run from the Variants page:

- **Finds** comic files that are variants (`variants.is_variant` or in a variant folder) and are **not tied** to
  an issue, under the "collect from" folders. Default folders: the library roots plus `Q:\Media\mylar_complete`
  and `Q:\Comics` (setting `variant_sources`, a list of folders, editable in Settings → Library). It walks the
  folders itself (no Everything dependency); a walk is read-only.
- **Matches** each file to an issue:
  1. Series: `matcher.parse_filename` on the name (falling back to the parent folder's name, e.g.
     `Supergirl Woman of Tomorrow (2021)`) → normalised series name (`matcher.normalise_series`) compared with the
     catalogue's series names, normalised the same way. Several catalogue series with that name: take the one
     whose start year is the latest one not after the file's year; no year or a tie → unmatched
     ("N series called X").
  2. Issue: the same number/annual/year rules `library_index.match_file` uses inside a series folder (one shared
     helper, not a copy).
  3. Series with no folder (`comic_location` empty): unmatched ("series has no folder yet").
- **Preview** (`GET /api/variants/collect`): `{matched: [{key, path, comic_id, series, number, label, target}],
  unmatched: [{path, reason}]}`. `target` is `<series folder>\Variants\<same file name>`.
- **Apply** (`POST /api/variants/collect {keys}`): moves each ticked file to its target through the Filer's lock
  and journal, one Filing-history batch "Collected N variant covers" (kind "variant"), so Undo puts every file
  back. Name clash at the target: identical file (byte compare) → the source goes to the Recycle Bin; different
  file → skipped and reported. Files are moved with the same move helper filing uses (same-drive rename, else
  copy-then-recycle); archives are never opened for writing.
- After an apply, one library pass runs (`lib.wake`), which ties the moved files.

### 3. Issue display: badge and variant view page

- The badge stays as it is ("N variants"); clicking it now goes to the **variant view page**
  `#/series/<comic_id>/variants?issue=<issue_id>&annual=0|1` instead of the popover (the popover is removed).
- The page shows the issue's main cover first, then one card per variant: its cover (large, click to zoom in the
  existing lightbox style, arrow keys step through them), its label ("Gary Frank Variant"), file name and size,
  and Open (as today) and Show in folder. A back link returns to the series.
- Covers for variants come from the file itself: `GET /api/covers/file?key=<file key>&size=small|large` reads
  the first page with `library.cover_image` (read-only) and caches it under `data/covers/file-key/`. Unknown key
  → 404. The issue's main cover uses the existing issue cover route.

## Errors

- A file vanishes between preview and apply → reported as skipped ("no longer there"), the rest go ahead.
- A collect folder that doesn't exist or can't be read → listed under unmatched with the reason; the rest of the
  walk goes on.
- Apply while another filing operation runs waits for the Filer's lock, as rename and duplicates do.

## Testing

- `variants`: the three folder names, case-insensitively; any size counts inside them.
- `library_index.match_file`: a file in `<series>\Variant Covers\` matches its issue by number; in-library
  Ahsoka-style rows come back tied.
- `variant_collect`: series by name and year (latest start year not after the file's; ties unmatched); parent
  folder name fallback; issue rules shared with the index; no folder → unmatched; preview never touches a file
  (mtime and bytes unchanged); apply moves only ticked keys, one journal batch, undo restores every path, files
  byte-identical after move and after undo; identical clash → Recycle Bin; different clash → skipped.
- Server: preview and apply routes (JSON only, local only), `/api/covers/file` 404 on unknown key, cached reads.
- Pages (node tests): route parse/format for the variant view; badge links to it.
- A dev-server check on a scratch library seeded with the Supergirl names, then a real preview on the live app
  for Frank before the real apply.

## Out of scope

- Downloading variant covers, or listing variants ComicVine knows about that aren't on disk.
- Renaming variant files.
