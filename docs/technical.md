# Bag & Board: technical guide

For anyone who wants to change the app, fix something, or just see how it works. The [README](../README.md) says what it does;
this says how. Names in `code` are files and functions you can search for.

- [In one minute](#in-one-minute)
- [Get it running](#get-it-running)
- [Rules that mustn't be broken](#rules-that-mustnt-be-broken)
- [How it fits together](#how-it-fits-together)
- [From Wanted to the shelf](#from-wanted-to-the-shelf)
- [The library index](#the-library-index)
- [The database](#the-database)
- [Undo](#undo)
- [ComicVine and the other services](#comicvine-and-the-other-services)
- [The HTTP server](#the-http-server)
- [Logins and secrets](#logins-and-secrets)
- [The pages](#the-pages)
- [Background work](#background-work)
- [Tests](#tests)
- [How to add things](#how-to-add-things)
- [Where everything is](#where-everything-is)
- [Finding out what went wrong](#finding-out-what-went-wrong)

## In one minute

- **One Python process.** `server.py` serves the pages and a JSON API, and runs the background work on threads.
- **Standard library only.** Python 3.10 or newer. Pillow (thumbnails, comparing covers) and pypdfium2 (PDFs) are optional, and
  the app must work without them. `.cbr` comics need the `unrar` program.
- **One SQLite file,** `data/app.db`, holds everything the app knows. The comics are ordinary files in ordinary folders.
- **No build step.** The pages are plain JavaScript modules, one stylesheet and one file of icons. No framework, no bundler, no npm.
- **Windows, Linux and macOS,** tested on all three with every push.

Two words to keep apart: a **series** is a ComicVine *volume* (`comic_id` is ComicVine's volume number), and an **issue** is one
ComicVine issue (`issue_id`). An issue is identified by `(comic_id, issue_id, annual)` together, because an annual can be listed both
as a series of its own and under its parent.

## Get it running

```
git clone https://github.com/FrankE-Bailey/bag-and-board
cd bag-and-board
cp config.ini.example config.ini      (Windows: copy config.ini.example config.ini)
python server.py
```

Open <http://localhost:8095>. A ComicVine key goes in `config.ini` or in Settings. Without one the app still starts and shows what it
has, but can't look anything up.

`config.ini` holds what must be known before the database opens: port, staging folder, library folders, AirDC++'s address and
login. Everything else is changed on the Settings page and kept in the database. `config.py` reads the file and lists every option.

What the app writes, all of it ignored by git:

| Where | What |
|---|---|
| `config.ini` | Your settings and keys. Never commit it. |
| `data/app.db` | The database |
| `data/backups/` | Nightly copies: 7 daily and 4 weekly. They hold saved logins too. |
| `data/covers/`, `data/reader-cache/` | Pictures fetched once, and `.cbr` comics unpacked for reading. Safe to delete while the app is stopped. |
| `data/staging/` | Downloads on their way in, unless `staging_dir` says otherwise |
| `logs/` | `mylar-airdcpp.log` (the project's first name) and `crash.log` |

### A safe place to try things

- `python tools/smoke.py` starts the real app in a scratch folder with made-up comics and uses its main features. It takes a minute or
  two, needs no accounts, and is the quickest proof that a change didn't break the whole.
- `python tools/devserver.py <scratch folder> [port] [--filing]` serves the real pages over a **copy** of your `data/app.db`, with fake
  sources that make up their results. With `--filing`, filing works too, on scratch folders and a scratch Recycle Bin. Use this when
  working on a page.

**Don't point code with a new migration at a database you care about.** Opening a database upgrades it, and there is no way back down.

## Rules that mustn't be broken

These shaped most of the design. A change that breaks one won't be merged, however handy it is.

1. **Never change what's inside a comic.** Files are moved, renamed and read, never rewritten, repacked or tagged. An altered archive is
   a "repack", and many places people share comics ban those. Everything the app knows about a comic lives in the database. Covers
   taken out of a comic are saved as new one-page `.cbz` files in the series' `Variants` folder.
2. **Never delete for good.** Whatever goes, goes to the Recycle Bin or Trash through `desktop.py`. If it can't, the operation fails.
3. **Never overwrite.** Moves go through `journal.safe_move`, which refuses a name that's taken. Between drives it copies to
   `<name>.partial` first, so a failure halfway leaves the original whole.
4. **Moves can be undone.** Anything that moves, renames or removes files, or edits a series, is written in the [journal](#undo).
5. **Secrets stay in.** Keys, passwords and links that contain them never reach a log, an error, the Activity pane or the page. See
   [Logins and secrets](#logins-and-secrets).
6. **Go easy on other people's servers.** Paced requests, answers kept, and our own name given honestly every time (`agent.py`). No getting
   round a site's bot check: if a site refuses programs, we do without it.
7. **Nothing is shared or searched behind the person's back.** Soulseek shares nothing until folders are picked; torrents and Soulseek
   are left out of automatic search until that's ticked.
8. **Standard library first.** A new required package needs a very good reason. An optional one must fail softly.
9. **Say things plainly.** Every message, button and error is written for somebody who collects comics, not for a programmer.

## How it fits together

```mermaid
flowchart LR
  Browser["Browser<br>static/js"] -->|JSON| Server["server.py"]
  Apps["Reader apps"] -->|OPDS| Server
  Server --> Catalogue["catalogue.py<br>data/app.db"]
  Server --> Jobs["search_job.py<br>one search at a time"]
  Auto["autosearch.py"] --> Jobs
  RSS["rss.py<br>newest on Usenet"] --> Downloads
  Jobs --> Sources["source_set.py<br>DC, Easynews, Usenet,<br>GetComics, torrents, Soulseek"]
  Jobs --> Matcher["matcher.py, scoring.py"]
  Jobs --> Downloads["downloads.py"]
  Downloads --> Sources
  Downloads --> Staging[("Staging folder")]
  Staging --> Filer["filing.py"]
  Drop["drop.py"] --> Filer
  Filer --> Library[("Your library")]
  Filer --> Journal["journal.py"]
  Library --> Index["library_index.py"]
  Index --> Catalogue
  CV["comicvine.py"] --> Catalogue
```

`server.main()` builds every part and hands each one what it needs, in one long function. **Read it first**: it is the map of the whole
app. There are no globals to hunt for, with three small exceptions: `activity.FEED` (what the app is doing), and `filetypes` and
`languages`, which are told once where the settings are.

Parts take their collaborators, clock and sleep as arguments, so tests can hand them fakes. Keep that up.

Many modules are split in two: pure functions that decide, and a small class that does. `matcher.py`, `naming.py`, `trades.py`,
`scoring.py` and `variants.py` are all deciding: no files, network or database. That is where to put a rule, because it is where a rule
is easy to test.

## From Wanted to the shelf

What happens to one issue, and which code does it.

**1. It's wanted.** An issue's status is stored in `issues.status`. Old values from Mylar are kept, but the app reads them as two:
Wanted or Skipped. "Have it" is **not** a status: it comes from the library index having matched a file. The Wanted list is the wanted
issues with no file.

**2. A search starts.** A person presses Search, or `autosearch.AutoSearch` picks the issues most worth a try (every 6 hours to begin
with). Either way it is a job for `search_job.JobRunner`, which has one worker: **one search runs at a time**. `patterns()` turns an issue
into the words to search for: "Batman 007", "Batman 7", "Batman #7", then the same for the series' other names. Trades and one-shots
have patterns of their own. For many issues at once, Smart Search tries wider searches first and shares the results out.

**3. Every source is asked at once.** `_pool()` sends each pattern to all the enabled sources on threads. What comes back is a list
of `sources.Hit`. A source that fails is reported and left out; the others carry on.

**4. The matcher decides what counts.** `matcher.judge(name, issue, …)` answers one question: is this file that issue? It reads
the name, and refuses on the wrong series, number, year, format or language, or when it is only one story from the issue. These are
hard rules: no score can buy a way past them. `None` means no.

**5. The rules pick the best.** Of those that count, `scoring.py` gives points by the person's own rules (Settings, Searching). The
defaults are +10 for "digital", +5 for "Empire", -10 for "hybrid" and +2 for the DC hubs. `JobRunner._rank` then orders them: a wanted language
before a second choice, a fitting year, points, size, match score. Trades are never the pick for a single issue, and a
pack, a bundle or a PDF only when nothing better matched. A release that failed before is never picked again.

**6. It downloads.** `downloads.DownloadManager` gives each issue a folder, `staging/<issue_id>/`, has the source download into it,
and looks at all of them every ten seconds. Automatic downloads pass `autosearch.Gate` first: the daily limit, free disk
space, and nothing that's already on its way. When a download fails or stalls, `autosearch.Retrier` sets that release aside and tries the next.

**7. It's filed.** `filing.Filer.file()`:

1. unpacks a rar set or zip that holds a comic, and puts a wrong extension right (`sniff.py`);
2. checks that the comic opens and its pages are whole (`check`);
3. confirms again that it's the issue, by its name and any `ComicInfo.xml` inside (`confirm`);
4. decides what to do (`decide`): file it, repair a damaged copy, replace a scan with a digital copy, put it with the variants, or
   bin it because it's no better than what's there;
5. names it (`naming.py`), moves it, writes the journal and tells the library index.

Anything doubtful is **held**: the file stays in its staging folder with a `.held` note saying why, and the page asks the person.
Held is always better than filed wrong.

Two things that look like one issue and aren't: a **pack** is one download with several files (`packs.py` splits it up), and a
**bundle** is one file holding several issues (`bundles.py` records which; the file stays whole).

## The library index

`library_index.LibraryIndex` walks the library folders when the app starts, every six hours after, and whenever `wake()` is called. Each comic
gets a row in `files`: what it matched, how, and if not, why not.

`match_file` tries, in order:

1. a match made **by hand** (`assignments`), which always wins;
2. the file's **folder**, which must belong to a series (`series.location`);
3. in that series, a **recorded file name**, then the **issue number** in the name, with the year to settle a tie.

A file that doesn't match is listed with its reason under Upkeep. Nothing is guessed silently. `importer.py` and `unmatched.py` work on folders
that belong to no series, and suggest which one they are.

Scan or digital is told by the height of a page: 2,000 pixels or more is digital (`library.DIGITAL_HEIGHT`).

Two things to know before you touch this:

- **It has to be cheap.** A library can be tens of thousands of files on a slow USB drive. Only new or changed files are opened; everything
  else goes by size and date. The jobs that do read every file (`damage.py`, `pagecounts.py`) read one at a time and rest in between.
- **A drive that's gone isn't an empty library.** If a folder can't be reached, the pass stops and the old rows are kept.

## The database

`store.open_db(path)` opens the file, sets it up (WAL mode, foreign keys on) and brings the tables up to date. Every connection to it in the
running app comes from there.

**Remembered answers.** Counting a library of tens of thousands of comics takes seconds, so what's counted from the database is worked
out once and kept until something is written to it: `store.remembered(path, key, work)`. `store.watch(path)` turns it on, in `main()` and the
dev server only, so the tests always count afresh. Three rules: the key names everything the answer depends on besides the database (the day,
the annuals setting, the library index's `_version`); `lasts=` is for what also depends on the time; and the answer is shared, so copy it before
changing it. `warm.py` makes the biggest ones ready at start-up and after changes settle.

**Migrations** are the `MIGRATIONS` list in `store.py`. Each entry takes the database one version up, and SQLite's `user_version`
remembers how far it got. **Only ever add to the end.** Never edit or reorder one that has shipped: somebody's database has already run it. The comments in that
list are the best description of each table.

The main tables:

| Tables | What they hold |
|---|---|
| `series`, `issues` | The catalogue: what exists, and what's wanted |
| `files`, `assignments`, `bundles` | What's on the shelf, matches made by hand, files that hold several issues |
| `journal_batches`, `journal` | What was done to files and series, for undo |
| `added` | When each issue's first file came in; kept by issue, so passes, renames and upgrades leave it alone |
| `searches`, `bad_releases`, `auto_downloads` | Searches that found nothing, releases not to try again, the download log |
| `reading`, `reads`, `pile`, `not_now` | Where you are, every read with its dates, the Read next pile, series set aside |
| `mine`, `mine_tags` | Stars, tags and notes |
| `lists`, `list_items` | Reading lists, story arcs and smart lists |
| `franchises`, `franchise_series` | Franchises and hero families |
| `cv_*` | What ComicVine said: credits, characters, arcs, details, weeks |
| `gcd_*` | What was read from the person's copy of the Grand Comics Database |
| `metron_covers`, `early_covers`, `early_week` | Answers kept from Metron, publishers and TalkHard |
| `access_keys` | Devices and reader apps that may come in (fingerprints only) |
| `meta` | Settings, one row each, as JSON |

`catalogue.py` owns the catalogue tables: `_read(fn)` for looking, `_write(fn)` for changing, each in one transaction. Settings go through
`settings_get` and `settings_set`. Parts with tables of their own (`reader.py`, `reads.py`, `pile.py`, `damage.py` and others) open
their own connections with `store.open_db`.

If you add a table with a row per series, also add it to the two lists in `catalogue.py` that clear up after a removed series. Leave
it out only when it should outlive the series, as `mine` and `reads` do.

## Undo

`journal.py` writes down each folder made, file moved, file binned and series edited, in **batches**: one filing, one rename run,
one import. The person sees batches in Filing history, and `Journal.undo()` reverses one, newest entry first.

What undo does **not** do, so don't promise it:

- A file sent to the Recycle Bin isn't fetched back. Undo says which file to restore.
- A removed series isn't put back. Undo says to add it again.
- A file that has changed or moved since is left alone, and undo says so.
- Settings, stars, reading and matches made by hand aren't journalled.

## ComicVine and the other services

**ComicVine** is where series, issues and credits come from. It allows about 200 requests an hour for each kind of thing, and
`comicvine.py` keeps well inside that: 180 an hour for each kind, at least 1.1 seconds apart, and a pause of 10, 30, then 60 minutes when it's
told to slow down.

Every call has a **priority**, and `FLOORS` says how much of the hour's budget each must leave for the ones above it: `user`, `filing`,
`explore`, `releases`, `refresh`, `import`, `bulk`. Something a person is waiting for is `user`. Background work is `bulk` unless there's a reason.
Out of budget raises `ComicVineBusy`, which says when to try again. Expect it, and carry on later.

ComicVine doesn't know a comic's language, or which trade holds which issue. That's why `languages.py` goes by the file name and `collected.py`
uses the Grand Comics Database.

| Service | Module | For | Account |
|---|---|---|---|
| ComicVine | `comicvine.py` | Series, issues, credits, covers | Free key, needed |
| Grand Comics Database | `gcd.py`, `collected.py`, `keys.py` | Cover names, what trades hold, first appearances | A copy the person downloads |
| Metron | `metron.py` | Variant pictures, reading orders, prices | Free token |
| TalkHard | `talkhard.py` | Coming weeks before ComicVine has them (off until switched on) | None |
| Image Comics, Penguin Random House | `earlycovers.py` | Covers of comics that aren't out yet | None |

Every request goes out through `agent.py`, which gives the app's own name, `BagAndBoard/1.0`. `tests/test_agent.py` fails if a module
makes up another. Never put anything about the person or their library in a request that doesn't need it.

## The HTTP server

`server.py` uses Python's own `http.server`, with a thread for each request. `make_server()` holds the routes: `route(method, path, q, body)` is a long
list of plain `if`s, one for each address. An answer is a dict (sent as JSON), a `FileOut` or a `BytesOut`. To refuse, raise
`ApiError(status, "what's wrong, in plain words")`: the message is shown to the person.

- GET looks and POST changes. There is nothing else.
- Things that take a while return a job id, and the page asks `/api/jobs/<id>` how it's going.
- `/api/health` has a `run` id that changes with each start, so an open page notices a restart.

| Address | What |
|---|---|
| `/api/series`, `/api/series/<id>/…` | Series, their gallery, search, edit, trades, removal |
| `/api/queue`, `/api/download` | Downloads |
| `/api/library`, `/api/journal`, `/api/rename`, `/api/import` | The shelf and its upkeep |
| `/api/read/…` | Reader pages, positions, diary, pile |
| `/api/explore/…`, `/api/releases`, `/api/lists`, `/api/franchises` | Finding things |
| `/api/cover/…`, `/api/cv-image` | Pictures, from the app's own copy |
| `/api/settings/…`, `/api/access/…`, `/api/login` | Settings and logins |
| `/opds/…` | The catalogue for reader apps, with page streaming (`opds.py`) |

This API is for the app's own pages. It isn't a public one, and it changes when the pages do.

## Logins and secrets

**Who gets in** (`access.py`). By default the app listens only on the computer it runs on, and asks for no password there. With
`listen = network` it answers the home network too, and any other device needs a key: a cookie it gets by typing the password or scanning a QR code that
works once, within five minutes. Reader apps have passwords of their own that open `/opds` for reading and nothing else. Only
fingerprints of keys and passwords are stored. Five wrong passwords make an address wait five minutes.

The check is `_gate()`, before any route runs, so a new address is behind the login without doing anything. It isn't https: it's for a home network.

**Other web sites.** `_foreign()` refuses a request whose `Host` isn't one of the computer's own names, and a POST that isn't JSON or comes
from another site's page. Don't add a GET that changes something: that would get round it.

**Secrets.** Settings never sends a saved password back to the page, only whether there is one. An indexer's key is part of every
Usenet link, so `Hit.link` must never be logged or returned, and errors go through a `redact()` first. If you add a service with a key,
write the test that makes it fail with the key in the address, and check the message.

**Files from strangers.** Comics, zip and rar files and Soulseek messages are all written by somebody else. Check sizes before
unpacking, never trust a path inside an archive, and show names as text, never as HTML.

## The pages

`static/index.html` loads `static/js/main.js`: the menu, the queue panel, the Activity pane, and the router that swaps views.

- **Addresses** are in the hash: `#/library`, `#/series/54461`, `#/settings/languages`. `route.js` turns them into a view and back.
- **A view** is a module in `static/js/views/` with `render(root, params)`. It fills `root` and returns a function that tidies up when
  the person leaves.
- **Logic** goes in a module beside it that never touches the page (`queue-model.js`, `reader-model.js`, `shelf.js`). Those start with "Pure:"
  and are what most page tests test.
- **`core.js`** has what every view uses: `el()` to make elements, `api()` to talk to the server, `store` for this browser's own
  choices, and `on()` and `emit()` for events.

House rules, most of them checked by tests:

- **Never `innerHTML`.** Comic names come from strangers. `el()` sets text and attributes, and only that.
- **Icons** come from `static/icons.svg` by name: `el("button", {icon: "search", text: "Search"})`. No typed symbols like ✓ or ×
  in their place.
- **Every page works at phone width,** in portrait, and by touch.
- Styles are in `static/app.css`. Use the colours it names at the top.

## Background work

All of it is daemon threads, nearly all started from `main()`:

| What | How often | Where |
|---|---|---|
| Watch downloads and file them | 10 seconds | `downloads.py` |
| Run searches | As they're asked for, one at a time | `search_job.py` |
| Automatic search | 6 hours (a setting) | `autosearch.py` |
| Newest on Usenet | 15 minutes (a setting) | `rss.py` |
| Look at the drop folder | 2 minutes | `drop.py` |
| Walk the library | 6 hours, and after changes | `library_index.py` |
| Top up series from ComicVine | 10 minutes, a few series each | `catalogue.py` |
| This week's and next week's releases | Daily | `releases.py` |
| Issue details, then who made each series | 15 minutes; 5 minutes once switched on | `issue_details.py`, `volume_pass.py` |
| Back up the database | Daily | `backups.py` |
| Check comics for damage | Always, slowly, once switched on | `damage.py` |
| Count pages, look for hidden covers and bundles | Slowly, new files only | `pagecounts.py`, `cover_finder.py`, `bundle_finder.py` |

A new one should start late, rest between files, remember where it was, and survive any exception: log it and go round again.

## Tests

```
python tools/run_tests.py                     every Python test, several modules at a time
python tools/run_tests.py test_matcher        just one module
python -m unittest tests.test_matcher.TestX   just one class
node --test tests/js/*.test.mjs               the page tests (Node 22)
python tools/smoke.py                         start the real app and use it
```

There are about 2,000 Python tests and 250 page tests. GitHub runs all of them, and the smoke test, on Linux (Python 3.10 and
3.13), macOS and Windows with every push (`.github/workflows/tests.yml`).

- **Write the test first and see it fail.** A test that has never failed hasn't proved anything.
- **No network, no real library.** Use the fakes in `tests/fakes.py` and `tests/slsk_fakes.py`, or a stand-in passed to the part.
- **Real file names.** The matcher's tests use names seen in the wild. If a comic was matched wrongly, its name is the test.
- **Paths:** wrap made-up Windows paths in `tests.paths.P()`, so they work on every system.
- **No comic art in the repository.** Tests draw their own pages.
- Anything that touches requests should run `test_agent`, and anything in `server.py` should run `test_server`.

## How to add things

**A setting.** Read it with `settings_get("name", default)` where it's needed. In `server.py`, add it to what `/api/settings` returns, and check
and save it where it's posted. Then add its key to a group in `static/js/settings-model.js` and its control in
`static/js/views/settings-groups.js`. A setting for one series goes in `editing.py` and the `series` table; `language` is a complete example of both.

**A page.** Add a module in `static/js/views/`, its name in `route.js`, its import in `main.js`, and its place in `menu.js`, with an icon.

**A matching rule.** Collect real names it should accept *and* real names it should still refuse. Add them to `tests/test_matcher.py`, see
them fail, then change `matcher.py`. The matcher is used by search, filing, the library index and the drop folder, so run those tests as
well. If you have a library, try the new rule on all its file names and look at every one that changes.

**A place to search.** Write a class with a `name` and these:

| Method | Does |
|---|---|
| `search(pattern, limit, cancelled)` | Returns a `Batch` of `Hit`s, or None if `cancelled()` turns true. Does its own pacing. |
| `release(handle)` | Lets go of whatever that search held |
| `download(hit, folder)` | Starts downloading into the folder, and returns at once |
| `progress()` | `{folder_key(folder): Progress(state, progress, error)}` |
| `forget(folder)` | Stops that download |
| `status()` | `"ok"`, or what's wrong |

For plain web downloads, build on `sources.WebDownloads`, which does the last few for you; `easynews.py` is the shortest example. Raise
`SourceError(kind, message)` when it fails. Then add it to `NAMES`, `DEFAULTS`, `secrets` and `_build` in `source_set.py`, to
`LABELS` in `sources.py`, to `SOURCES` in `scoring.py`, and to Settings. It starts switched off.

**A part that runs in the background.** Build it in `main()`, hand it to `make_server()`, and do the same in `tools/devserver.py`, which builds its own
server.

**When you're done:** the tests pass, the page works on a phone, a new feature has a line in [the to-do list](todo.md), and
the README says so if people should know. Keep one change to a pull request, and say why as well as what.

## Where everything is

Each file starts with a few lines on what it's for. This is the short version.

**Core:** `server.py` the server and start-up · `config.py` · `store.py` tables, migrations and remembered answers · `warm.py` · `catalogue.py` series and issues · `editing.py` changes
to them · `journal.py` undo · `activity.py` the Activity pane · `backups.py` · `desktop.py` Recycle Bin, open a file · `access.py` logins · `notify.py`
messages · `agent.py` our name

**Understanding names:** `matcher.py` · `languages.py` · `filetypes.py` · `trades.py` · `variants.py` · `naming.py` · `bundles.py` · `sniff.py`

**Searching and downloading:** `search_job.py` · `scoring.py` · `autosearch.py` · `autolog.py` · `rss.py` · `downloads.py` · `packs.py` ·
`source_set.py` · `sources.py` (DC hubs) with `airdcpp.py` · `easynews.py` · `newznab.py` with `sabnzbd.py` · `getcomics.py` · `torrents.py` ·
`soulseek.py` with `slsk_client.py`, `slsk_wire.py` and `slsk_shares.py`

**The shelf:** `library_index.py` · `library.py` page sizes · `filing.py` · `drop.py` · `importer.py` · `unmatched.py` · `remover.py` ·
`damage.py` · `pagecounts.py` · `bundle_finder.py` · `swap.py` and `swap_get.py` issues for trades and back

**Covers:** `covers.py` · `extracovers.py` · `cover_finder.py` · `addcover.py` · `variant_collect.py` · `connecting.py` · `lookalike.py` ·
`covertable.py` · `earlycovers.py`

**Knowing about comics:** `comicvine.py` · `issue_details.py` · `issue_info.py` · `volume_pass.py` · `cvdb.py` · `credits.py` · `explore.py` · `gcd.py` ·
`collected.py` · `keys.py` · `metron.py` · `releases.py` · `talkhard.py` · `coming.py` · `franchises.py` with `franchises.json`

**Reading:** `reader.py` · `pdf.py` · `reads.py` the diary · `pile.py` · `mine.py` · `reading_lists.py` · `smart.py` · `orders.py` · `opds.py` ·
`dashboard.py`

**Other:** `mylar_import.py` moving over from Mylar · `tools/` for developers · `docs/specs/` and `docs/plans/`

The specs and plans are **history**: how each part was thought out when it was built. They explain why, but the code has moved on since, so where
they disagree with it, the code is right.

## Finding out what went wrong

- **The Activity pane** in the app shows what it's doing now. "Show polling" adds the chatter.
- **`logs/mylar-airdcpp.log`** has the same and more, with the full story of any error. Each start is marked "Bag & Board starting".
- **`logs/crash.log`** has every thread's position if Python itself went down.
- **A comic that isn't matched** says why under Upkeep, Import. **A search that finds nothing** lists every result it turned down in the Activity
  pane, with ✗ beside it.
- **`python tools/smoke.py`** tells you whether it's the app or your set-up.

Reporting a bug? The most useful things are the exact file name, the series and issue, and the log lines around it. Look them over
first: the log has your folder names and searches in it.
