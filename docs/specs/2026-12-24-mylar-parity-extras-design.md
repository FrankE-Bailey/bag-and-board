# Mylar parity, extras: design

> **Hard rule (Frank, 2026-12-24): never alter a downloaded archive.** On the DC++ hubs (Comic Shack, Prime) an
> altered file is a repack, punished by a warning or ban: added metadata, removed ads or scanner pages, a format
> change. Filing and every library tool may move and rename files (the contents and so the DC++ hash stay the same)
> and may unpack a multi-part RAR download, but never rewrite, convert or tag one. CBR→CBZ (2b) is dropped.
> ComicInfo.xml writing (2c) is replaced by keeping ComicVine's details in the app database (`cv_issue_details`,
> `issue_details.py`), fetched on queue and in the background; a misnamed archive is only renamed (`sniff.py`).
> Anything below that writes into a comic file is superseded by this rule.

**Goal.** The features Mylar has beyond the core (see `2026-12-24-mylar-parity-core-design.md`), brought to
planning stage so each can be built when Frank wants it. Six sub-projects, in recommended order; each is
independent of the others except where noted. Same ground rules as the core spec (standard library, `el()` only,
journal + Recycle Bin, secrets never shown or logged, position-3 only, ComicVine budget respected).

**Recommended order.** F search extras → G notifications → H remote access → I reading (needs H for tablets) →
J story arcs and reading lists → K more sources → L drop folder. Two Mylar features are deliberately dropped (end of document).

---

## F. Search extras
- **Alternate names.** Series gain `alt_names` (list, edited in Edit details, journalled like other fields).
  Search patterns are built for the main name and each alternate; `matcher.score`/`judge` accept a file whose
  series matches any of them. Import (core E) offers the folder's guessed name as an alternate when it differs.
- **Hard filters.** Pick rules gain a fourth outcome: a rule with score `exclude` removes a result from being the
  pick (it is still listed, greyed, with "excluded: <label>"). Two ready-made rules, off by default:
  "ignore words" (a comma list matched as whole words, e.g. `c2c, webrip, fan edit`) and "size" (outside a
  min–max MB range). Auto search and RSS honour exclusions; a person can still press Download.
- Tests: patterns with alternates, matcher acceptance, excluded results never `best`.

## G. Notifications
- `notify.py` with providers chosen in Settings → Notifications: **Pushover**, **Telegram** (bot token + chat
  id), **Discord** (webhook URL), **ntfy** (server + topic), **email** (SMTP host, port, TLS, user, password,
  to). Credentials are stored like source logins: write-only, shown only as set/not set.
- Events, each switchable per provider: issue filed (with series, number, source, size); download failed or
  held (with why); auto search summary (only when something was queued); new issues added by the ComicVine
  check; backup failed; a source down for more than an hour. A **daily digest** option sends one message a day
  instead of one per event.
- Sending is a background queue with 3 retries and back-off; a provider that keeps failing is said once in the
  activity pane. **Send test** per provider.
- Tests: event → message text per provider (fake HTTP/SMTP), digest batching, secrets absent from errors.

## H. Remote access and API
- Today the server binds 127.0.0.1 and refuses other Host headers. New setting `listen`: "this computer"
  (default) or "my network" (binds 0.0.0.0 and allows the machine's LAN names/addresses).
- **Login**, required whenever `listen` is "my network": one user, password stored as PBKDF2-SHA256 (600k
  iterations, random salt) in the settings table; a session cookie (HttpOnly, SameSite=Strict, 30 days, rotated
  on login); login page; 5 failed tries lock for 5 minutes. All POSTs keep the existing cross-site checks.
  Setting a password is done in Settings while on this computer.
- **API keys:** Settings can create named keys (shown once, stored hashed) with scope `read` or `full`; a key is
  sent as `X-Api-Key`. Read scope covers GET routes and OPDS; full covers everything a logged-in page can do.
  Documented in `API.md` (routes, shapes, examples).
- Tests: password hashing/verification, lockout timing, cookie checks, key scopes on sample routes, Host checks
  in both modes.

## I. Reading
- **Web reader:** a Read button on any issue that has a file opens a full-window reader: pages streamed one at a
  time from the CBZ/CBR (`/api/read/<file key>/<page>`, images served as-is with caching headers), keyboard and
  swipe navigation, fit width/height, two-page spread, preload next 2 pages. Position is remembered per file;
  finishing marks the issue **read**. Series and gallery views show read/unread and "continue reading".
- **OPDS 1.2 feed** at `/opds`: navigation by Recently added, Series A–Z, Publisher, Reading lists (J); each issue
  is an acquisition entry (download the file) and supports Page Streaming (PSE) so tablet apps like Chunky and
  Panels can stream pages. Needs H's API key or login when used from another device.
- New tables: `reading` (file key, page, pages, updated, finished).
- Tests: page listing order for zip and rar, range of page index, OPDS XML validity against fixtures, read state.

## J. Story arcs and reading lists
- **Story arcs from ComicVine:** search arcs by name, add one: its issues (in ComicVine's reading order) are listed
  across series with have/wanted/not-in-catalogue. **Want missing** adds each missing issue's series if needed
  (series added Skipped except the arc's issues, which become Wanted). Arcs refresh monthly with the catalogue
  pass budget.
- **Reading lists:** hand-made ordered lists of any catalogue issues (add from an issue's menu, drag to reorder),
  and every arc is also a reading list. Reading lists appear in the reader (I) as "next in list".
- Tables: `arcs`, `arc_issues`, `lists`, `list_items`. Journalled edits.
- Tests: arc ordering, want-missing effects (series Skipped, arc issues Wanted), list reorder.

## K. More sources
- **Torrents:** Torznab indexers (Prowlarr or Jackett), downloaded by **qBittorrent** through its Web API into the
  staging folder (category `bagandboard`), as a fourth source with the existing source interface (search,
  download, progress, release). Seeding is left to qBittorrent's own ratio settings; the app files a copy only
  once the torrent is complete, and never deletes the torrent's data.
- **GetComics (direct download):** optional, off by default; scrapes the post page for the main download link and
  downloads over HTTPS into staging. Fragile by nature: a parse failure turns the source off with a clear message.
- Tests: Torznab XML parsing, qBittorrent API fakes (add, progress, complete), GetComics parser fixtures.

## L. Drop folder
- Mylar's check-folder / manual post-process: a setting `drop_folder`; every few minutes its comic files are matched
  to catalogue issues (`matcher` + the library index's rules) and filed through the normal filing order (sniff,
  check, convert, tag, place). Files that don't match stay where they are and are listed on the Unmatched page with
  an Assign button. Useful for files fetched outside the app.

---

## Dropped, with reasons
- **series.json export** (Mylar writes it for Komga/Kavita): ComicInfo.xml written by core B already gives those
  readers everything they use. Revisit only if Frank adopts one and finds a gap.
- **File permissions (chmod) and FTP/SSH send:** Windows library on a local drive; nothing to chmod, and OPDS (I)
  replaces sending files to a tablet.
