# Bag & Board: to do

Kept up to date as things are built. Last updated 2026-12-27.

## Next, in this order

Nothing in this section: pick the next item from below.

## Specced, to plan

3. **Search extras** (extras spec, F): alternate names per series (each searched, any accepted by the matcher);
   hard filters — a pick rule that excludes a result, with "ignore words" (`c2c, webrip, fan edit`) and a size
   range ready-made and off by default. Excluded results stay listed, greyed, and can still be downloaded by hand.
4. **Torrents** (extras spec, K): Prowlarr or Jackett indexers, downloaded by qBittorrent into staging under its
   own category; filed only once complete; the torrent's data is never touched, so seeding stays qBittorrent's.
5. **Remote access, part two** (extras spec, H; optional): a login and API keys (read or full). Only needed for
   reaching the app from outside the home network.

## Smaller follow-ups

- **Connecting covers, the missing pieces:** a button that searches for the covers a picture lacks. Waits until joining
  has proved itself on more sets. To settle first: what to do with a piece of a series that isn't in the library.
6. **Find existing bundles:** after a library scan, flag files that look like a release group's bundle (chapters
   c001-c004 in the page names, or a range like 001-004 in the name) as a "Possible bundles" chip on the
   dashboard, to confirm. For now a bundle is marked by hand with "Covers issues…" on the series page.
7. **Bundles in search results:** a hit named like "001-004" offered as covering those issues (GetComics packs
   already work this way).
8. **Search timing:** end the 5 s results wait early once hub results stop coming in (measure first); log
   Easynews request times (they aren't logged, so its share is only inferred). Leave AirDC++'s 15 s spacing
   alone: hubs kick clients that search too fast.
9. **Dashboard:** a "variant covers to collect" chip (needs a cheaper count than a folder walk); after the last
   issue of a bundle, Continue reading should offer the next issue outside it (the reader already does).
10. **Metron** as a second metadata source alongside ComicVine (chosen at the start, not built).
    **Grand Comics Database** too, for covers above all: its records list an issue's variants and printings with
    their artists, which could name the covers on the Extra covers page and in the variants gallery. It has offered
    whole-database dumps; check first that it still does, and on what terms.
11. **Automatic search extras:** the Upgrade list on a schedule too (only Wanted is searched by itself now); an
    end-of-run report of what it got and what it couldn't find, sent as a notification.

## Dropped, with reasons

- **Tagging inside files, and CBR to CBZ conversion:** never alter a downloaded archive (the hubs ban repacks).
  Metadata lives in the app's database.
- **series.json export for Komga or Kavita:** only if one of those readers is adopted and needs it.
- **File permissions, FTP/SSH sending:** a local Windows library; the OPDS feed covers getting comics to a tablet.

## Done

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
