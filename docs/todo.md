# Bag & Board: to do

Kept up to date as things are built. Last updated 2027-01-02.

## Next, in this order

Nothing in this section: pick the next item from below.

## Specced, to plan

5. **Remote access, part three** (optional): https, for reaching the app from outside the home network. The login's
   connection isn't encrypted, so it's for a home network only. API keys that can change things: when something needs them.
6. **Image size tiers:** each comic graded S, A, B, C, D or F (no E) by page height, which `files.height` already holds.
   - S 2,900 pixels or more, A 2,400, B 1,900, C 1,600, D 1,300, F below that. S means as good as it normally gets
     (most digital releases are 3,056 tall), so it's common on purpose: about 42% of the library on 2027-01-01.
   - A heavily squashed file drops a tier. To start with, S needs 600 KB a page (file size over `page_counts.pages`). The
     other tiers need limits of their own, as black-and-white pages are smaller.
   - A damaged or incomplete copy gets a warning and no grade. The grade is for image size, not the scan's quality: a
     small scan that was blown up can't be told.
   - Ideas for where it shows: a badge on covers with a filter and sort, a series' average, the Upgrade page with F and D
     first, and a setting to replace a copy only when the new one goes up a tier.

## Smaller follow-ups

None waiting.

## Dropped, with reasons

- **Tagging inside files, and CBR to CBZ conversion:** never alter a downloaded archive (the hubs ban repacks).
  Metadata lives in the app's database.
- **series.json export for Komga or Kavita:** only if one of those readers is adopted and needs it.
- **File permissions, FTP/SSH sending:** a local Windows library; the OPDS feed covers getting comics to a tablet.

## Done

- 2027-01-02, much faster with a big library: counts are remembered until the database changes, one connection carries many requests, page files
  aren't fetched twice, answers to other devices are packed, and the library draws only the cards near the screen.
- 2027-01-02, the reading list button: its menu opens at once and in front of the big cover; an icon on library and issue cards, coloured by what's
  on a list.
- 2027-01-02, the library sorts by date added, newest first. Each issue keeps the date it came in, so Recently added is right after a library
  check too. Issues from before this are dated by when the app filed them, else by when the file was made.
- 2026-12-31, reading lists show their issues by cover, under a heading for each series, with a size slider and a Read button on each. The reader then offers the list's next issue, and
  goes back to the list. List has the plain list, with Move and Remove.
- 2026-12-31, Reading lists: New list and the other buttons show at once, not only once the lists have loaded. A page opened while the app
  is restarting says so and tries again until it answers.
- 2026-12-31, Upgrade to digital lists every issue here only as a scan, by the files, as the series page does. It went by the status
  Mylar recorded, so comics the app had filed itself were left out.
- 2026-12-31, `docs/technical.md`: how the app works, for anyone who wants to work on it. The README has this month's features, and no longer
  says everything can be undone: a file in the Recycle Bin has to be restored by hand.
- 2026-12-31, the reader: zoom (pinch, double-click, Ctrl and the wheel, + - 0), a page slider, brightness, and a way of reading kept
  per series: left to right, right to left, or one long strip (`reader_ways` in the settings).
- 2026-12-31, languages: Settings, Languages says which to look for (English until told otherwise), and Edit details gives one series its
  own. Told by the file name, now with short codes like (GER) and (FR); with English on, another language is only taken when there's no English one.
- 2026-12-31, trades added as a separate series: Add series no longer overrules what the issues' names say when its Format is left
  alone, a description that starts "Series of trade paperbacks" counts, and a trade run with its series' very name joins its Trades strip.
- 2026-12-31, an issue's cover price, order cutoff and what it reprints, from Metron, asked when you stay on an issue; the library
  sorted by Nearly complete, with "1 to go" on the cards; and the reader feed has Continue reading, Read next, Unread and search,
  and tells the reader app the page you were on. Metron's part was tried with canned answers only.
- 2026-12-31, your own stars, tags and notes on an issue or a series (`mine.py`; kept if a series is taken out), and lists that fill
  themselves by rules (`smart.py`): in the library, reading, stars, tags, notes, series, publisher, creator or character, years, keys.
- 2026-12-31, key issues (`keys.py`, `#/keys`, a Key badge on the covers): where somebody first appears who is in 30 or more
  stories, by your copy of the Grand Comics Database. A plain "introduction" long after their first year is a slip or a reprint
  and is left out. Tried on the library: 385 keys among 1,361 matched series, 318 of them here.
- 2026-12-31, reading orders: Metron's reading lists by name (core, tie-in, prologue, epilogue) and `.cbl` files you pick, kept
  as lists of your own (`orders.py`, `reading_lists.bring_in`). Issues are matched by ComicVine number, else by series, first year
  and number, also when they're added later. Want missing works on any list. Not tried against Metron itself yet, only its
  published shapes.
- 2026-12-31, reading: Unread / Started / All read in the Library and Unread only on a series page, the Read next pile
  (`pile.py`, `#/pile`), Not now on Continue reading (until the series is opened again), and Surprise me.
- 2026-12-31, Replace gets what it's waiting for (`swap_get.py`): the missing trade, or the missing single issues, found on ComicVine,
  added with only what's needed wanted, searched for and downloaded; it asks when several series could be the one, and the dashboard
  says when the swap can go ahead.
- 2026-12-31, Replace with trades / Replace with issues (`swap.py`), from the Collected in strip. Issues can go when a trade
  here holds them whole; a trade when every issue its stories come from is here, the database traces 60% of its pages, and
  it has no comics of its own. Files to the Recycle Bin, marked Skipped; variants stay.
- 2026-12-31, Collected in (`collected.py`): which books hold a series' missing issues, from the copy of the Grand Comics
  Database. A book must hold 90% of an issue's comic pages. A label only: nothing counts as had, and searches don't change.
  Annuals aren't looked up. Read after the cover names, and again when a series gains issues.
- 2026-12-31, the menu went from fifteen buttons to eight (`menu.js`): Library, Reading, Wanted and Upkeep have tabs under
  them, with what waits on each. The red number on Upkeep is what came since each of its pages was last opened, kept per
  browser. The connections are one label unless one has a problem. Every address stayed the same.
- 2026-12-31, the reading diary (`reads.py`, `#/diary`): every read keeps a row of its own with its dates, which a later
  read or Reset reading leaves alone; what `reading` knew was carried over. Opened again within six hours is the same read.
  Marked by hand is kept but counted apart. Reads in OPDS apps aren't known.
- 2026-12-30, covers for this week's and next week's comics before ComicVine has them (`earlycovers.py`): from Image Comics'
  and Penguin Random House's own pages (Marvel, Dark Horse, IDW, Boom!, Oni) and Metron, each asked once a day and only
  with TalkHard on. DC's distributor needs a shop's login and marvel.com and dc.com refuse apps, so DC's come from Metron.
- 2026-12-29, Metron's unnamed pictures get their artist: by ComicVine's list of covers (`covertable.py`), checked against the
  Grand Comics Database and marked "Probably" when only the order says so. Covers are also compared by their pictures
  (`lookalike.py`, needs Pillow): one you already have is left out whatever it's called, and Add a cover says whether
  yours is Metron's, and what is still needed before it can be added.
- 2026-12-29, Coming up is cards instead of a list, with quiet weeks side by side.
- 2026-12-29, covers the app saves are marked "(cover only)", the commonest wording on DC; Add a cover's check waits
  behind a running search instead of cancelling it.
- 2026-12-29, Add a cover: a picture found on the web (Yandex's image search opens on Metron's picture) saved as a new
  one-page variant, after a search for copies already shared (`addcover.py`). Released variants in the library: half are
  1500 to 3056 tall, a tenth under 1405.
- 2026-12-29, pictures from Metron of the variant covers you don't have, on an issue's variants page (`metron.py`): asked once
  for each issue opened, then kept. A sample of 40 issues: it knew 37 and had pictures for 21, about half of the listed covers;
  many are named only "Variant Cover", so those are shown without saying which they are. Its terms for keeping pictures
  couldn't be read (its site refuses programs).
- 2026-12-29, a download taking the place of one cancelled for a long queue isn't stopped by, or counted in, the daily limit.
- 2026-12-29, a long queue found in the first seconds after a restart is searched for again too (it was only cancelled).
- 2026-12-29, a Soulseek download with 20 or more others ahead is cancelled, that user is left out for 24 hours (Settings
  lists them) and the comic is searched for again, up to three times a day.
- 2026-12-29, a Soulseek download waiting its turn shows its number in the user's queue, asked again every two minutes.
- 2026-12-29, the queue names each download's source in a coloured pill, as search results do.
- 2026-12-29, Coming up (a button on Releases): the next issue of each series by week, on its listed day or a guess from
  its last six issues, saying how far to trust it (coming.py has how well that did on past issues). A series whose
  description gives its length stops there; one eight weeks late is taken for finished.
- 2026-12-29, a Soulseek download in a long queue no longer goes round in circles when the other result can't be fetched
  (it was dropped and asked for again every ten seconds); downloads still coming after a restart are listed in the queue
  again. The reader's bar goes after a second instead of three, or as long as its Bar button says.
- 2026-12-29, Reset reading: for one issue (list view and the big cover view, in place of Mark unread) or a whole series,
  after asking. The Read mark and the page you were on are forgotten, so the issue leaves Continue reading too.
- 2026-12-29, Cancel on the queue: stops a download under way on any source (Easynews and GetComics can now be stopped
  half way too), empties its staging folder into the Recycle Bin and leaves the issue's status alone. A pack goes as a
  whole, after asking. A torrent stays in qBittorrent. "Has missing" in the Library: series with an issue out that you
  don't have, wanted or not. The app is under the MIT licence (GPL-3.0 or later since 2026-12-31).
- 2026-12-29, a second source for Releases: ComicVine lists most comics only around the day they come out, so TalkHard (the
  weekly list Mylar moved to when Walksoftly died) can fill in this week and next. Off until it's switched on in Settings >
  ComicVine: its volunteers haven't been asked about other apps using it. Its cover pictures come from League of Comic
  Geeks and are left out.
- 2026-12-28, damaged comics: a library check, off until it's started on the Damaged page, reads every comic once in the
  background and lists the ones with bad or missing pages, saying which. "Search for a better copy" searches for that
  issue, and any sound copy then takes the damaged one's place when it's filed (even a scan for a digital copy; the old
  one goes to the Recycle Bin, after being read once more). Extra covers says when a comic is damaged instead of showing
  empty boxes. A sample of 648 comics found 2 damaged. Old scans whose archive has a fault outside its pages, such as
  Fantastic Four (1961) #348, are no longer taken for damaged, and open in the reader.
- 2026-12-31, PDFs and file types (`pdf.py`, `filetypes.py`, Settings, File types). With the pypdfium2 add-on a PDF has a
  cover, page count, damage check and pages in the reader, each drawn as tall as the picture on it; the file is never
  changed. CBZ, CBR and PDF can each be switched off: not searched for, and held when one comes down anyway. Comics already
  there, and ones added by hand or through the drop folder, are taken and opened whatever is off. Automatic search takes a
  PDF only when nothing else matched, never in place of a scan, and the Usenet RSS watch leaves them to it. PDFs are never
  shared on Soulseek. A picture damaged inside a PDF's page can't be noticed: PDFs carry no checksums.
- 2026-12-31, only comics the app can open: a .cb7 (and a PDF without its add-on) isn't searched for or shared, and one that
  comes down inside a download is held ("... is a .cb7, which Bag & Board can't open") and another release tried. Ones
  already in a library stay listed.
- 2026-12-31, a login for other devices (`access.py`, Settings, Login). One password; each device that logs in gets a key in
  a cookie that skips the login until it's gone 90 days unused, or by scanning a QR code (`qr.js`) that works once within
  five minutes. Only fingerprints are kept. Everything but the login page is shut without a key; the computer itself needs
  none at localhost, unless a proxy or tunnel passed the request on. Reader apps get their own passwords, for OPDS only.
  Five wrong passwords make that address wait five minutes. A tunnel that hides itself would pass for this computer.
- 2026-12-31, what to want when adding a series: Add series asks for every issue, only new ones (out from that day on; one
  with no date counts as old) or nothing yet, which also pauses the series, and says what each does. It keeps your last choice
  on that device. Adding used to want every issue without saying so.
- 2026-12-31, the comic's own cover: a button on each issue you have shows its file's first page instead of ComicVine's picture,
  and back (`own_covers`). The series' picture follows when it's that issue's. A bundle's file isn't offered. The cover's
  address holds the file's size, so a replaced comic's new cover shows at once; another device can keep an old picture on
  the dashboard and Releases for up to a week.
- 2026-12-31, download log (Download log on Wanted, `autolog.py`): what each automatic search queued, by series, newest first,
  with links to the series and to what it still wants. That link (`#/wanted?series=…&look=1`) lists the issues and searches only
  when told to. Each download now keeps its run's start and its series' name, so a series removed later is still named.
- 2026-12-30, page counts on issue cards ("24pp", `pagecounts.py`): counted in the background, an opened series first. Pages is
  also a field in Settings, for cards and the list.
- 2026-12-30, single stories: a release of one story from an issue ("(B Story)", "(A story only)") never counts as the
  issue. Searches pass it over; one that was downloaded goes to the Recycle Bin and the issue is searched for again; one in
  the library is listed in Import with the reason, and its issue shows as missing. Matching it by hand still works.
- 2026-12-30, damaged comics, looked at again: a .cbr with only the repair data after its pages clipped was called cut
  short, though every page was there (7 of the 109 listed), and some of those didn't open in the reader. Eight others that
  "couldn't be read" are damaged and now say how. The list is split into comics that open with pages bad or missing, ones
  that won't open, and ones you've called fine; "Look at page 17" opens the reader there without changing your place.
- Mylar and AirDC++ glue replaced by one app: own catalogue, library index, sources (DC hubs, Easynews, Usenet,
  GetComics), filing, series and issue editing, trades, ComicVine mining (Explore, credits, tag bar), Releases,
  Import (and from Mylar), remove series, image caching, Settings, backups.
- Dead ends; foreign-language editions kept out of English runs; notifications; story arcs and reading lists;
  the web reader and OPDS feed; the drop folder; identical-duplicate auto-clean.
- Whole runs from one user's folder: when a Smart Search pick (from a seed or an issue search) sits in a
  folder of someone's share, that folder of their filelist is opened (a few seconds, no hub search) and its files
  fill the issues not searched yet. West Coast Avengers #1-46: one hub search and one folder, 7 seconds.
- 2026-12-26: clear buttons in text fields; full-width names in results and Add series; variant cards without
  the series name or a repeated label; wraparound covers spanning two columns and a cover size slider; a
  "Variant covers" search mode; the Dashboard (with a start-page setting); bundles (one file counting for
  several issues) with reading each issue inside one as its own book.
- Automatic search: every few hours (6), the Wanted issues most worth a try (new ones first, then the never
  searched, then the longest since; dead ends wait 1, 7, then 30 days) are searched as scheduled Smart Searches
  that wait behind yours, and their picks downloaded within a daily limit (60) while the staging drive keeps
  room (5 GB). The Wanted page shows the next run, the last one, Run now and what the next run searches. A
  Usenet RSS watch queues digital matches for Wanted issues as they appear. A download that fails or arrives
  damaged is never picked again for that issue and the next result is tried (3 a day); one with no progress
  for 12 hours is given up on. Usenet release titles now match at all.
- 2026-12-27, search extras: other names for a series (Edit details), each searched and matched; rules that leave
  a result out, with "Leave out words" and "Leave out sizes" ready-made (greyed in the list, never picked by
  itself, still yours to tick); a file named for a range ("001-004") offered for each issue in it, picked only
  when no single issue turns up, and filed as a bundle; a hub search ends 1.5 s after the last result came in
  (measured: they arrive within about 3.5 s) instead of always waiting 5 s; Easynews request times are logged.
- 2026-12-27, library and dashboard: a Possible bundles list (files whose page names run through several issues'
  chapters, in series with a gap), read slowly in the background and marked only when you say so; a dashboard line
  for it and for variant covers to collect (counted once a day: the walk takes most of a minute); Continue reading
  goes through a bundle's own issues, then on to the next one after it.
- 2026-12-27, automatic search: looks for digital copies of your scans too, when you turn it on (off at first): a few a
  run, never the same one twice in 30 days, with a daily limit of their own. One report when a run is done, in Activity
  and as a notification: what it's downloading and what it couldn't find.
- 2026-12-27, torrents: Prowlarr or Jackett indexers, downloaded by qBittorrent in a category of its own, off until
  turned on. A finished comic is copied into staging; the torrent's data is never moved or deleted, and seeding stays
  qBittorrent's. A torrent of several issues fills the ones wanted. Automatic search leaves torrents out until allowed.
- 2026-12-27, cover names from the Grand Comics Database: reads your own copy of it (Settings, ComicVine) for the series
  in the catalogue only. The variants page gives each cover its name there and lists the ones not in the library, and
  Extra covers offers the issue's names to pick from. Tried on the real catalogue: 1,356 of 1,497 series, 17,864 names.
- 2026-12-28, Soulseek: the app speaks it itself (from MuzikBot's client), off until turned on, with an account of its
  own. The same file from several users is one result, and the next user is asked when one doesn't come through; a cut-off
  file carries on where it was. Users who ask to be paid or "verified" are
  banned at once: nothing is taken from them or sent to them (Settings lists them, to lift a ban). Folders picked in Settings can be browsed and
  downloaded from; they don't show up in other people's searches (that needs Soulseek's relay network, not built).
  Automatic search leaves it out until allowed.
- 2026-12-28, extra covers by hand: "Extra covers…" on every issue opens its pages to pick covers from, whatever its name
  says. Every comic's page names are also read once in the background, and those with a page named as another cover
  ("cover-b", "Lee variant") join the Extra covers list. A bare letter ("000b") doesn't count there: in scans that's
  often an inside cover or an ad.
- 2026-12-28, icons: "off register", an outline over a layer of ink that has slipped, like cheap comic printing. All are in
  `static/icons.svg`; `icon: "name"` on any `el()` draws one, and the inks are at the end of `app.css`, for light and dark.
  The menu has its icons above the words. `tests/js/icons.test.mjs` fails when a page names an icon that isn't drawn.
  The three styles that were compared: `docs/design/icons/index.html`.
- 2026-12-28, double pages in the reader: with "Two pages" on, a page wider than it is tall is shown by itself and the
  pages before it pair up to meet it (`/api/read/wide` says which they are). In any view a page wider than the window
  opens at its left edge, and a swipe moves across it before it turns the page.
- 2026-12-28, variant covers by series: "Find variant covers" on a series searches "<name> variant" and "<name> cover"
  once and sorts what comes back onto the issues, then opens the folders those covers came from (hubs send only some of
  each user's matches). One issue's own search is as it was, and "Search those one at a time" does the rest the old way.
- 2026-12-28, several covers in one variant file: an issue's variants page has a card for each front cover in a file ("2
  Variant Covers Only"), named from its page. Scanners' credit pages ("zzz...") and back covers are passed over.
- 2026-12-28, Recycle Bin: Windows deletes for good, without a word, anything whose path is over 259 characters, or a
  folder with such a file in it. The app now leaves those where they are and says so.
