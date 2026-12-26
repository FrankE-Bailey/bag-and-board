# Bag & Board: to do

Kept up to date as things are built. Last updated 2026-12-26.

## Next, in this order

1. **Take the whole run from one user's filelist.** When a good hit sits in a folder like
   `West Coast Avengers (1985-1994) [Digital-Empire]`, open that user's filelist (AirDC++) and take the other
   wanted issues of the run from that folder, with no issue-by-issue searching. Each hub search costs a fixed
   ~15 s (AirDC++'s own spacing), so this is the biggest saving left for big searches.
2. **Automatic search** (core spec, part C), together with the "do the lot" batch mode:
   - works through Wanted, or Upgrade, by itself, nightly or on a schedule, with the usual pacing, year seeds
     and Smart Search; ends with a report of what it got and what it couldn't find (and a notification);
   - watches Usenet indexer RSS feeds for new issues of your series;
   - retries failed downloads by itself;
   - skips dead ends, retrying them only after their 14 days.

## Specced, to plan

3. **Search extras** (extras spec, F): alternate names per series (each searched, any accepted by the matcher);
   hard filters — a pick rule that excludes a result, with "ignore words" (`c2c, webrip, fan edit`) and a size
   range ready-made and off by default. Excluded results stay listed, greyed, and can still be downloaded by hand.
4. **Torrents** (extras spec, K): Prowlarr or Jackett indexers, downloaded by qBittorrent into staging under its
   own category; filed only once complete; the torrent's data is never touched, so seeding stays qBittorrent's.
5. **Remote access, part two** (extras spec, H; optional): a login and API keys (read or full). Only needed for
   reaching the app from outside the home network.

## Smaller follow-ups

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
- 2026-12-26: clear buttons in text fields; full-width names in results and Add series; variant cards without
  the series name or a repeated label; wraparound covers spanning two columns and a cover size slider; a
  "Variant covers" search mode; the Dashboard (with a start-page setting); bundles (one file counting for
  several issues) with reading each issue inside one as its own book.
