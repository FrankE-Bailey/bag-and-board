# Backlog: ideas for later

Ideas parked on 2026-12-22, not yet designed or built.

## Hands-off batch mode
A "do the lot" button, or a nightly schedule, that works through every series on the
Wanted list (or the Upgrade list) by itself, with the usual pacing, seeds and Smart Search.
It finishes with a report of what it grabbed and what it couldn't find.

## Take the whole run from one user's filelist
When a hit comes from a folder like `West Coast Avengers (1985-1994) [Digital-Empire]`,
open that user's filelist and take the rest of the run from that folder, with no
issue-by-issue searching. A good hit usually means the run is sitting right next to it.

## Remember dead ends
Record which issues came up empty, and when ("nobody has Batman #417 digital, tried
3 days ago"). Repeat runs skip known dead ends and retry them only now and then.

## Series detection and import (subproject)
Added 2026-12-23. Mylar's new-series detection and import is weak: folders and issue files have to be named
almost perfectly before it recognises and imports them. The app should do far better, as a subproject of its own
with its own spec. Things to cover:
- Find folders under the library roots that hold comics but belong to no series in the catalogue.
- Work out the series from loose evidence: folder and file names in any common layout, `ComicInfo.xml`,
  `cvinfo` and `series.json` files, issue numbers and years, and page counts. Then match it against ComicVine,
  with candidates ranked and a confidence shown.
- Let Frank confirm or correct a match in one step, then add the series and match its files to issues at once,
  without renaming or moving anything unless he asks.
- Handle messy cases: several series in one folder, one series split across folders, annuals and one-shots
  mixed in, and volumes told apart by year.
- Builds on the library index's Unmatched list and the add-series-from-ComicVine route (position 3).

## Batman (Novaro): Spanish-language issues
Added 2026-12-24 (Frank: "the Batman (Novaro) issues _es _en Espanol_"). The Batman (Novaro) issues are
Mexican Spanish-language editions (Editorial Novaro), not the English DC run. No Novaro series is in the
catalogue, so check whether these files are being matched to, or searched as, the English Batman issues. Later
tweak: tell foreign-language editions apart (publisher Novaro, "Español"/"es" in names) so they are neither
filed as nor counted against the English run, and decide where they live.
