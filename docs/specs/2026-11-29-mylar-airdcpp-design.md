# Mylar ↔ AirDC++ missing-issue finder — design

Date: 2026-11-29 · Status: draft for review

## Purpose

Mylar's maintainers won't add DC++ as a download source, so this is a small companion tool beside Mylar. It shows which series have missing issues, searches the DC++ hubs through AirDC++ for one series at a time, and queues the hits you choose so that Mylar files them as usual.

It is for one person (Frank) on the home network. It is not exposed to the internet.

### Success looks like

1. You open `http://localhost:8095` and see every Mylar series with missing issues and how many are missing.
2. You click a series. Within about a minute, AirDC++ results for each missing issue appear, grouped by issue with the best match first.
3. You tick some results and press Download. They are queued in AirDC++ and land in Mylar's watched folder. Mylar then files them into the series folder and marks them as downloaded, with no further steps from you.

## What you said vs. what I'm assuming

**What you said**

- The page lists series with missing issues and the count for each.
- A toggle switches between **Wanted only** and **every issue you don't have**. Wanted only is the default.
- You click a series, AirDC++ results come back, and you tick the ones to download.
- AirDC++ is the Windows desktop client on this PC.

**What I'm assuming**

- It is a single user on a trusted LAN. It listens on `127.0.0.1` only, so there is no login page.
- Downloads go to Mylar's existing watched folder, `q:\Media\mylar_complete\`. Mylar's folder monitor (`enable_check_folder = True`, a 1-minute scan) does the filing.
- The tool never deletes or moves your files itself.

## Architecture

```
browser ── http://localhost:8095 ──▶ mylar-airdcpp (Python stdlib server)
                                        ├─ reads  Q:\Mylar3\mylar.db (read-only)
                                        ├─ calls  Mylar API  http://192.168.1.9:8090/api  (status changes only)
                                        └─ calls  AirDC++ Web API  http://127.0.0.1:5600/api/v1
```

- It runs on Python 3.10 at `D:\Programs\Python310\python.exe`, the same interpreter as Mylar. It uses the standard library only, so there is nothing to install.
- It lives in `D:\Programs\mylar-airdcpp\`.
- A single server process serves the page as static HTML and JS, plus a JSON API that the page calls.
- Credentials and paths are kept in `config.ini` next to the tool and are never sent to the browser.

### Units

| File | Job | Depends on |
|---|---|---|
| `mylar_db.py` | Reads series and missing issues from `mylar.db` in read-only mode. | sqlite3 |
| `mylar_api.py` | Thin wrapper over Mylar's `/api`: change issue status, force a folder scan. | urllib |
| `airdcpp.py` | AirDC++ Web API client: log in, create a search, run a hub search, read results, download a result, read bundle status. | urllib |
| `matcher.py` | Parses a result filename into series, issue, year and extension, and scores it against the issue it was searched for. | nothing, so it is unit-testable |
| `search_job.py` | Runs a series search: one paced query per missing issue, collecting scored results. | airdcpp, matcher |
| `server.py` | HTTP routes plus static files. | all of the above |
| `static/index.html` | The page. | the server's JSON API |
| `tests/` | Unit tests for `matcher`, plus a DB-reader test against a copy of `mylar.db`. | unittest |

## Data

### Missing issues

These come from the `issues` table, plus `annuals` when Mylar's annuals setting is on. An issue counts as **missing** when `Location` is empty and its date is not in the future:

- `IssueDate`/`ReleaseDate` ≤ today, or no date at all.

It counts as **wanted** when it is missing and its `Status = 'Wanted'`.

Each series is shown with its name, year, publisher, have/total, missing count and wanted count. A series appears in the current mode only if its count for that mode is greater than 0.

### Search results

Each result carries:

- issue number
- file name
- size
- extension
- users / sources
- free slots
- TTH
- score
- the AirDC++ result id

Results are kept in memory per search job. Nothing about searches is stored.

## Flow

### 1. Series list

`GET /api/series?mode=wanted|all` returns the rows. The page offers:

- a filter box (series or publisher)
- sorting by name, missing count or publisher
- the Wanted/All toggle, with the choice remembered in `localStorage`

### 2. Searching

`POST /api/series/<ComicID>/search` starts a job and returns its id. The page polls `GET /api/jobs/<id>` every 2 s, and results stream in issue by issue.

**Per issue**

- An AirDC++ search instance is created once per job.
- A hub search is run for each missing issue, with these query patterns tried in order. The next one is tried only if the previous one returned nothing usable:
  1. `<series> <NNN>` (zero-padded to 3)
  2. `<series> <N>`
  3. `<series> #<N>`
- Results are limited to file extensions `cbr cbz cb7 pdf`.
- The series name has punctuation removed and "The " dropped for the query. The full name is still used for scoring.

**Pacing**

- Searches are spaced at least 10 s apart (configurable), so hubs don't flood-ban the client.
- A 20-issue series therefore takes about 3–4 minutes, and the page shows progress such as "searching #7 of 20".
- Results for each issue are read after AirDC++'s collection window (about 5 s) and shown as soon as they arrive.

**Long series**

- Above 40 missing issues the page asks first. You can search all of them, the first 40, or a range.

**Scoring** (in `matcher.py`)

| Check | Effect |
|---|---|
| Series name matches after normalising (case, punctuation, "The", "&"/"and", volume markers) | Required. Otherwise the result is hidden. |
| Issue number matches (handles `004`, `4`, `#4`, `4.1`, `0`, `½`) | Required. Otherwise hidden. |
| Year in the filename within ±1 of the issue's cover year | Bonus |
| Year present but wrong | Penalty |
| Filename contains `c2c`, `digital` or a scanner tag | Small bonus |
| More sources | Bonus |
| Free slots | Bonus |
| Filename says TPB, Vol./Volume, omnibus or collection when the issue isn't one | Penalty |
| Duplicates by TTH | Collapsed into one row, with sources summed |

Results are grouped by issue, sorted by score, and the top 5 are shown with "show all" for the rest. Hidden (non-matching) results are counted, and that count is shown per issue.

### 3. Download

`POST /api/download {job, picks:[result ids]}` does this for each pick:

1. If the issue isn't Wanted, it sets the issue's status to **Wanted** through the Mylar API, so Mylar's post-processor will accept the file. If Mylar turns out to file Skipped issues anyway, this step is dropped. That is checked during testing.
2. It calls AirDC++ `download` for the result, with target directory `q:\Media\mylar_complete\` and normal priority.

After that:

- The page shows a **Queue** panel built from AirDC++ bundle status: queued, downloading with %, finished or failed.
- Once a bundle finishes, the server calls Mylar's `forceProcess` for that folder, so filing doesn't wait for the next scan.
- The series row's missing count refreshes from the DB.

## Setup (one-off)

1. In AirDC++ desktop, go to **Settings → Web server**, turn on HTTP on port 5600 bound to localhost, and add a user for this tool. Then put that user's name and password into `config.ini`.
2. Start the tool with `start.bat`, which runs `python.exe server.py`. If you want it always on, it can be added to Windows startup.

## Errors

| Situation | What the page shows |
|---|---|
| Mylar DB locked or unreadable | A banner, with a retry on the next request. Reads use `mode=ro` and a 30 s timeout. |
| Mylar API unreachable | Downloads still queue, a warning says "status not changed", and Mylar files them on its own scan. |
| AirDC++ not running or the web server is off | A banner: "AirDC++ isn't reachable at 127.0.0.1:5600". The search button is disabled. |
| AirDC++ login fails | A banner pointing at `config.ini`. |
| Not connected to any hub | A banner: "AirDC++ has no hubs connected". |
| No results for an issue | "Nothing found" on that issue, with the hidden-result count. |
| Download fails or bundle fails | Shown in the Queue panel with AirDC++'s reason. |
| Second search while one is running | It is queued behind the first. One job runs at a time. |

## Testing

- **Unit tests:** `matcher.py` against real filenames collected from your library: the archive-name corpus already gathered in the import scan, plus 'wrong' cases such as TPB and other series.
- **DB-reader test:** against a copy of `mylar.db`. Missing and wanted counts are checked against a hand-written SQL count for three series.
- **Live check:** one series searched against your AirDC++ with results reviewed by you. One ticked download is followed through to Mylar filing it.

## Out of scope

- Automatic or scheduled downloading.
- Changing Mylar's code or UI.
- Searching for whole series or packs (TPBs).
- Multiple users or remote access.
- Story arcs and weekly pull lists.
