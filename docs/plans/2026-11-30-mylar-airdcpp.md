# Mylar ↔ AirDC++ Missing-Issue Finder Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a local web page that lists Mylar series with missing issues, searches AirDC++ hubs for one series' missing issues at a time, and queues the results Frank ticks so that Mylar files them.

**Architecture:** This is one Python standard-library process (`server.py`) on `127.0.0.1:8095`.
- It serves a single static page and a JSON API.
- It reads `mylar.db` read-only.
- It talks to AirDC++ through its Web API and to Mylar through its `/api`.
- Search jobs and the download watcher run on background threads. All of their state is kept in memory.

**Tech Stack:** Python 3.10 (`D:\Programs\Python310\python.exe`), standard library only (`http.server`, `sqlite3`, `urllib`, `threading`, `unittest`), and vanilla HTML/JS.

**Spec:** `docs/specs/2026-11-29-mylar-airdcpp-design.md`

## Changes from the spec (found while planning)

1. **No Wanted flip.** Mylar's `queueIssue` API sets an issue to Wanted, but it also starts a search of Mylar's own providers. Its `forceProcess` API takes `issueid` and `comicid`, so it files a downloaded file against an exact issue. Downloads therefore go to an **unwatched staging folder**, one subfolder per issue: `q:\Media\mylar_airdc\<IssueID>\`. When a download finishes, the tool calls `forceProcess(nzb_name=<file>, nzb_folder=<that subfolder>, issueid, comicid)`. This also avoids a race with Mylar's 1-minute folder scan. If the live check (Task 9) shows that Mylar refuses a Skipped issue this way, the fallback is `queueIssue` before downloading, and Frank is told that it also triggers a provider search.
2. **One AirDC++ search instance per issue, not per job.** A new hub search on an instance clears that instance's earlier results, so result ids from previous issues could no longer be downloaded. Each instance is created with a 120-minute expiry and deleted when its job is replaced.
3. **"All missing" mode** excludes issues with Status `Archived` or `Ignored`. Those are issues Frank has told Mylar to leave alone.

## Global Constraints

- Standard library only. Nothing is installed. Run everything with `D:\Programs\Python310\python.exe`.
- The server binds to `127.0.0.1` only, on port `8095` (configurable). There is no login.
- `mylar.db` is opened with `file:…?mode=ro` (URI) and `timeout=30`. The tool never writes to it.
- The tool never deletes, moves or renames files. Only Mylar files downloads.
- Mylar settings (`api_key`, `http_host`, `http_port`, `annuals_on`) are read from `Q:\Mylar3\config.ini`.
- The tool's own settings live in `D:\Programs\mylar-airdcpp\config.ini`, which is git-ignored. `config.ini.example` is committed.
- Searched file extensions are `cbr cbz cb7 pdf`.
- Searches are at least `search_gap_seconds = 10` apart. Results are read after a 5 s collection window. The page polls every 2 s.
- A series with more than 40 missing issues prompts before searching.
- Secrets (the AirDC++ password and the Mylar API key) never appear in any API response or page.
- Values from AirDC++ results are set in the page with `textContent` only, never `innerHTML`.

## Review Focus

1. **AirDC++ is closed mid-session**, or never started. Expected: the series list still works, a banner explains the problem, and search is disabled. Nothing crashes. *Test: Task 7 `test_health_airdcpp_down`.*
2. **Issue numbers such as `½`, `0`, `1.5`, `001.MU` and `-1`.** Expected: they match the same number and do not match their neighbours. *Test: Task 1 `test_issue_number_edge_cases`.*
3. **A series name containing `&`, `:`, `/`, a leading "The", or a year/volume suffix**, for example "Wolverine/Gambit: Victims" against `Wolverine Gambit Victims 001`. Expected: it still matches. *Test: Task 1 `test_series_name_normalisation`.*
4. **A download that finishes while the server is stopped.** Expected: on the next start, the staged file is still handed to Mylar. *Test: Task 6 `test_orphan_staging_processed_on_start`.*
5. **Downloading a result after its search instance has expired.** Expected: a clear "search expired, search this series again" message, not a 500. *Test: Task 6 `test_download_expired_instance`.*

---

## File structure

```
D:\Programs\mylar-airdcpp\
  config.py          load tool config + Mylar config → Config dataclass
  matcher.py         parse filename, score against a wanted issue (pure)
  mylar_db.py        read series / missing issues (read-only)
  mylar_api.py       Mylar /api wrapper: ping, force_process
  airdcpp.py         AirDC++ Web API client
  search_job.py      Job + JobRunner (paced per-issue search, scored results)
  downloads.py       DownloadManager (queue picks, watch bundles, hand to Mylar)
  server.py          HTTP routes, static files, wiring, main()
  static/index.html  the page
  config.ini.example, start.bat, README.md, .gitignore
  tests/  test_matcher.py test_mylar_db.py test_mylar_api.py test_airdcpp.py
          test_search_job.py test_downloads.py test_server.py
          fakes.py (FakeAirDC, FakeMylarApi, fixture DB builder)
          fixtures/airdcpp/*.json (captured in Task 4)
```

Run the tests with:

```
D:\Programs\Python310\python.exe -m unittest discover -s tests -v
```

Run this from `D:\Programs\mylar-airdcpp`.

---

### Task 1: matcher

**Files:**
- Create: `matcher.py`
- Test: `tests/test_matcher.py`

**Interfaces:**
- Produces:
  - `normalise_series(name: str) -> str`
  - `normalise_issue(num: str) -> str`
  - `parse_filename(filename: str) -> Parsed | None`. `Parsed` is a dataclass with `series: str`, `issue: str | None`, `year: int | None`, `ext: str` and `tags: list[str]`.
  - `score(parsed: Parsed, want_series: str, want_issue: str, want_year: int | None, sources: int, free_slots: int) -> int | None`. `None` means hidden.
  - `query_name(series: str) -> str`

- [ ] **Step 1: Write the failing tests.** Each test is a table of `(input, expected)` checked in a loop with `subTest`.

  - `test_series_name_normalisation`:
    - `normalise_series` gives `"wolverine gambit victims"` for both `"Wolverine/Gambit: Victims"` and `"Wolverine Gambit Victims"`.
    - `"The Walking Dead"` → `"walking dead"`.
    - `"Cloak & Dagger"` and `"Cloak and Dagger"` give the same value.
    - `"Blade v2"` → `"blade"`.
    - `"X-Men Vol. 3"` → `"x men"`.
    - `"Superman - Red Son"` and `"Superman: Red Son"` give the same value.
  - `test_issue_number_edge_cases`:
    - `normalise_issue`: `"001"`→`"1"`, `"#4"`→`"4"`, `"0"`→`"0"`, `"000"`→`"0"`, `"½"`→`"0.5"`, `"1/2"`→`"0.5"`, `"1.50"`→`"1.5"`, `"001.MU"`→`"1.mu"`, `"-1"`→`"-1"`.
    - `"1"` and `"10"` stay different.
  - `test_parse_filename`:
    - `"Terra Obscura 003 (2003) (Zone-Empire).cbr"` → series `"Terra Obscura"`, issue `"3"`, year 2003, ext `"cbr"`, tags `["Zone-Empire"]`.
    - `"Blade v2 #4(6).cbr"` → series `"Blade v2"`, issue `"4"`.
    - `"The Man Of Steel #2 of 6.cbr"` → issue `"2"`.
    - `"Hellblazer 250 (2008) (digital) (Minutemen-Faessla).cbz"` → year 2008, tags include `"digital"`.
    - `"readme.txt"` → `None`, because the extension isn't in the allowed set.
  - `test_score`:
    - A wrong series → `None`.
    - A wrong issue → `None`.
    - The same file scores higher with year 2003 than with no year, when `want_year` is 2003.
    - It scores lower with year 1987 than with no year.
    - `"Terra Obscura TPB (2004).cbr"` and `"Terra Obscura Vol. 1 001.cbr"` score below the plain issue.
    - More sources and free slots score higher.
  - `test_query_name`: `query_name("The Dark Knight: Strikes Again!")` → `"Dark Knight Strikes Again"`.

- [ ] **Step 2: Run the tests and confirm they fail.**
  - Run: `python -m unittest tests.test_matcher -v`
  - Expected: `ModuleNotFoundError: matcher`.

- [ ] **Step 3: Implement `matcher.py`.**
  - `normalise_series`:
    1. Lowercase.
    2. Turn `&` into `and`.
    3. Turn every non-alphanumeric character into a space.
    4. Drop a leading `the `.
    5. Drop a trailing `v\d+`, `vol \d+` or `volume \d+`.
    6. Collapse whitespace.
  - `parse_filename`:
    1. Split off the extension and reject any not in the allowed set.
    2. Pull out every `(...)` and `[...]` group. A four-digit 1930–2039 group is the year. `c2c`, `digital` and anything else go to `tags`.
    3. Remove ` of \d+` and `\(\d+\)` count suffixes.
    4. The issue is the last token matching `#?\d+(\.\w+)?|½`. A token right after `v`, `vol` or `volume` doesn't count.
    5. The series is the text before that token, trimmed of ` -#`.
  - `score` uses these exact weights:

    | Condition | Points |
    |---|---|
    | Year within ±1 | +20 |
    | Year present but wrong | −30 |
    | `c2c` tag | +5 |
    | `digital` tag | +5 |
    | Any other tag (scanner) | +5, once |
    | Each source | +2, capped at +20 |
    | `free_slots > 0` | +10 |
    | `tpb`, `vol.`, `volume`, `omnibus`, `collection` or `trade` in the raw name (case-insensitive) | −50 |

- [ ] **Step 4: Run the tests and confirm they pass.**
  - Run: `python -m unittest tests.test_matcher -v`
  - Expected: all tests pass.

- [ ] **Step 5: Commit.** Also create `.gitignore` containing `config.ini` and `__pycache__/`.
  - Run: `git add matcher.py tests/test_matcher.py tests/__init__.py .gitignore && git commit -m "feat: filename matcher and scoring"`

### Task 2: config + Mylar DB reader

**Files:**
- Create: `config.py`, `config.ini.example`, `mylar_db.py`, `tests/fakes.py` (with `make_fixture_db(path) -> None`)
- Test: `tests/test_mylar_db.py`

**Interfaces:**
- Produces:
  - `config.load(tool_ini: str, mylar_ini: str) -> Config`. `Config` is a frozen dataclass with these fields:

    | Field | Type | Default / source |
    |---|---|---|
    | `port` | `int` | 8095 |
    | `mylar_db` | `str` | |
    | `mylar_base` | `str` | `http://<http_host>:<http_port>` |
    | `mylar_api_key` | `str` | |
    | `annuals_on` | `bool` | |
    | `airdc_url` | `str` | `http://127.0.0.1:5600` |
    | `airdc_user` | `str` | |
    | `airdc_pass` | `str` | |
    | `staging_dir` | `str` | `q:\Media\mylar_airdc` |
    | `search_gap` | `float` | 10 |
    | `collect_wait` | `float` | 5 |

  - `mylar_db.list_series(db_path: str, mode: str, annuals_on: bool, today: str) -> list[dict]`. `mode` is `"wanted"` or `"all"`. Each dict has the keys `comic_id`, `name`, `year`, `publisher`, `have`, `total`, `missing` and `wanted`. A series is included only if its count for the mode is above 0.
  - `mylar_db.missing_issues(db_path, comic_id, mode, annuals_on, today) -> list[dict]`. Each dict has the keys `issue_id`, `comic_id`, `series`, `number`, `year` (int or None), `status` and `annual` (bool). The list is sorted by `Int_IssueNumber`.
  - `mylar_db.MylarDbError(Exception)`, raised when the DB is locked or unreadable.

- [ ] **Step 1: Write the failing tests.**
  - `make_fixture_db` creates the `comics`, `issues` and `annuals` tables with the columns that are used:
    - `comics`: `ComicID`, `ComicName`, `ComicYear`, `ComicPublisher`, `Have`, `Total`
    - `issues` and `annuals`: `IssueID`, `ComicID`, `ComicName`, `Issue_Number`, `Int_IssueNumber`, `Status`, `Location`, `IssueDate`, `ReleaseDate`
  - It inserts series **A** with these issues:

    | Issue | Location | Status | Date |
    |---|---|---|---|
    | 1 | has one | Downloaded | |
    | 2 | none | Wanted | 2020-01-01 |
    | 3 | none | Skipped | 2020-02-01 |
    | 4 | none | Wanted | 2999-01-01 (future) |
    | 5 | none | Archived | |
    | 6 | none | Skipped | 0000-00-00 |

  - It inserts series **B**, which has every issue present.
  - It inserts one Wanted annual for A, with no location.
  - `test_list_series_wanted`:
    - Only A is returned.
    - With annuals on, `wanted == 2`: issue 2 plus the annual.
  - `test_list_series_all`: A has `missing == 4` (issues 2, 3 and 6 plus the annual). Issue 4 is excluded as future, issue 5 as Archived, and B because nothing is missing.
  - `test_annuals_off`: the annual is not counted.
  - `test_missing_issues_order_and_fields`: returns issue numbers `["2", "3", "6", "1"]`, where the annual (number `"1"`, `annual=True`) comes last, and `year == 2020` for issue 2.
  - `test_locked_db_raises`: a nonexistent path raises `MylarDbError`.
  - `test_config_load`:
    - Write temporary ini files and check the values.
    - `mylar_base == "http://192.168.1.9:8090"` when `http_host = 192.168.1.9` and `http_port = 8090`.

- [ ] **Step 2: Run the tests and confirm they fail.**
  - Run: `python -m unittest tests.test_mylar_db -v`
  - Expected: import error.

- [ ] **Step 3: Implement `config.py` and `mylar_db.py`.**
  - **Missing rule:** `Location` is null or empty, Status is not `Archived` or `Ignored`, and the effective date is either invalid or ≤ `today`. The effective date is `ReleaseDate` if it is a valid `YYYY-MM-DD` other than `0000-00-00`, otherwise `IssueDate`.
  - **Wanted rule:** missing and Status = `Wanted`.
  - **Annuals:**
    - Use the `annuals` table only when `annuals_on`.
    - Skip rows where `Deleted` is truthy. The column may be absent in the fixture, so check `pragma table_info` first.
    - Use the annual's `ComicName` as `series`.
  - Apply the date filter in Python, not SQL.
  - Wrap `sqlite3.Error` in `MylarDbError`.
  - Write `config.ini.example` with an `[app]` section, an `[airdcpp]` section, a `[mylar]` section (`config_ini = Q:\Mylar3\config.ini`, `db = Q:\Mylar3\mylar.db`) and every default.

- [ ] **Step 4: Run the tests and confirm they pass.** Then check against the real DB by running:

  ```
  python -c "import mylar_db,datetime;r=mylar_db.list_series(r'Q:\Mylar3\mylar.db','wanted',True,datetime.date.today().isoformat());print(len(r),r[:3])"
  ```

  Compare three series by hand with:

  ```
  select count(*) from issues where ComicID=? and (Location is null or Location='') and Status='Wanted'
  ```

  Future-dated issues will explain any difference.

- [ ] **Step 5: Commit.**
  - Run: `git commit -m "feat: config loader and read-only Mylar DB reader"`

### Task 3: Mylar API wrapper

**Files:**
- Create: `mylar_api.py`. Add `FakeHttp` to `tests/fakes.py`: a `ThreadingHTTPServer` on port 0 that records requests and returns canned bodies.
- Test: `tests/test_mylar_api.py`

**Interfaces:**
- Produces `class MylarApi(base: str, api_key: str, timeout: float = 30)` with these methods:
  - `ping() -> bool`, which calls `cmd=getVersion` and returns `True` on HTTP 200.
  - `force_process(folder: str, filename: str, issue_id: str, comic_id: str) -> str`. It calls `cmd=forceProcess` with `nzb_name=filename`, `nzb_folder=folder`, `issueid` and `comicid`, and returns the body text.
  - It raises `MylarApiError` on connection failure, a non-200 response, or a body containing `"success": false`.

- [ ] **Step 1: Write the failing tests.**
  - `test_force_process_params`: the fake receives `/api` with exactly the query keys `apikey`, `cmd=forceProcess`, `nzb_name`, `nzb_folder`, `issueid` and `comicid`. The `nzb_folder` value round-trips a path containing spaces and `\`.
  - `test_ping_down`: calling an unused port gives `ping() is False`.
  - `test_failure_body_raises`: a body of `{"success": false, "error": {"message": "x"}}` raises `MylarApiError`.

- [ ] **Step 2: Run the tests and confirm they fail.**

- [ ] **Step 3: Implement with `urllib.request` and `urllib.parse.urlencode`.**

- [ ] **Step 4: Run the tests and confirm they pass.**

- [ ] **Step 5: Commit.**
  - Run: `git commit -m "feat: Mylar API wrapper (forceProcess, ping)"`

### Task 4: AirDC++ client

**Files:**
- Create: `airdcpp.py`, `tests/fixtures/airdcpp/*.json`, `tools/probe_airdcpp.py`
- Test: `tests/test_airdcpp.py`. Add `FakeAirDC` to `fakes.py`: it serves the fixtures and records the request bodies.

**Interfaces:**
- Produces `class AirDC(url: str, user: str, password: str, timeout: float = 15)`. Every method logs in lazily and re-authorises once on a 401.

  | Method | Endpoint | Notes |
  |---|---|---|
  | `status() -> str` | | Returns `"ok"`, `"unreachable"`, `"login_failed"` or `"no_hubs"`. |
  | `create_instance(expiry_min: int = 120) -> int` | `POST /api/v1/search` | Body `{"expiration_minutes": …}`, returns `id`. |
  | `delete_instance(instance_id: int) -> None` | `DELETE /api/v1/search/{id}` | Ignores a 404. |
  | `hub_search(instance_id, pattern: str, extensions: list[str]) -> float` | `POST /api/v1/search/{id}/hub_search` | Body `{"query": {"pattern": …, "extensions": […], "file_type": "any"}}`. Returns `queue_time / 1000` in seconds. |
  | `results(instance_id, count: int = 200) -> list[Result]` | `GET /api/v1/search/{id}/results/0/{count}` | |
  | `download(instance_id, result_id: str, target_dir: str) -> None` | `POST /api/v1/search/{id}/results/{rid}/download` | Body `{"target_directory": target_dir, "priority": 3}`. |
  | `bundles() -> list[Bundle]` | `GET /api/v1/queue/bundles/0/500` | |

  - **Login:** `POST /api/v1/sessions/authorize {"username", "password"}`, then send header `Authorization: <auth_token>`.
  - **`no_hubs`:** `GET /api/v1/hubs` returns no hub whose `connect_state.id == "connected"`.
  - **`Result`** is a dataclass with `id`, `name`, `size`, `tth`, `sources` (the `users.count` field) and `free_slots` (the `slots.free` field). Results whose `type.id != "file"` are skipped.
  - **`Bundle`** is a dataclass with `id`, `name`, `target`, `state`, `progress` (0–1) and `error`. `state` is one of `"queued"`, `"downloading"`, `"finished"` or `"failed"`, mapped from `status.id`:
    - `completed`, `shared` → `finished`
    - any status containing `fail` or `error` → `failed`
    - otherwise `downloading` if `downloaded_bytes > 0`, else `queued`
  - **`AirDCError(Exception)`** has a `.kind` of `"unreachable"`, `"login_failed"`, `"expired"` (a 404 on a search-instance path) or `"api"`.

- [ ] **Step 1: Probe the real API.** This step needs Frank to enable the AirDC++ Web Server and create a user (Spec, Setup step 1).
  - `tools/probe_airdcpp.py` runs these calls in order: authorize, hubs, create instance, hub_search `"Hellblazer 001"` with extensions `cbr`/`cbz`, sleep 6 s, results, bundles.
  - It writes each response, with `auth_token` replaced by `"X"`, to `tests/fixtures/airdcpp/<step>.json`.
  - If any endpoint path or field name differs from the table above, update the table in this plan and the client together. The `AirDC` interface stays the same.

- [ ] **Step 2: Write the failing tests against `FakeAirDC`.**
  - `test_login_header`: after login, the next request carries the `Authorization` header.
  - `test_reauth_on_401`: the fake answers 401 once; the client re-authorises and retries.
  - `test_hub_search_body`: the request body equals the documented JSON.
  - `test_results_parsing`: from `fixtures/results.json`, check every field, and that non-file entries are skipped.
  - `test_bundle_state_mapping`: one bundle per `status.id` maps to the expected state.
  - `test_status_values`: checks `unreachable` on an unused port, `login_failed` on a 401 from authorize, and `no_hubs` from an empty hubs list.
  - `test_expired_instance`: a 404 on `/search/9/results/...` raises `AirDCError(kind="expired")`.

- [ ] **Step 3: Implement `airdcpp.py`.**

- [ ] **Step 4: Run the tests and confirm they pass.** Then run `python tools/probe_airdcpp.py` once more against the real client and confirm it exits 0.

- [ ] **Step 5: Commit.** Check that the fixtures contain no password or token first.
  - Run: `git commit -m "feat: AirDC++ Web API client with captured fixtures"`

### Task 5: Search job runner

**Files:**
- Create: `search_job.py`
- Test: `tests/test_search_job.py`

**Interfaces:**
- Consumes:
  - `AirDC.create_instance`, `delete_instance`, `hub_search` and `results` (Task 4)
  - `matcher.parse_filename`, `score` and `query_name` (Task 1)
  - issue dicts from `mylar_db.missing_issues` (Task 2)
- Produces:
  - `class JobRunner(airdc, gap: float, collect_wait: float, sleep=time.sleep, clock=time.monotonic)`, which runs one worker thread and handles jobs first in, first out.
    - `submit(comic_id: str, series: str, issues: list[dict]) -> str` returns a job id. A new job for the same `comic_id` cancels and replaces the old one, and deletes the old job's instances.
    - `get(job_id) -> dict` returns a JSON-safe dict:
      - `id`, `comic_id`, `state` (`"queued"`, `"running"`, `"done"`, `"cancelled"` or `"error"`), `progress` (`{"done": n, "total": m, "current": "<number>"}`) and `error`.
      - `issues`, a list of `{issue_id, number, status, annual, query, results, hidden}`. `results` is a list of `{rid, name, size, sources, free_slots, score}`, sorted by score descending, where `rid` is `"<instance_id>:<result_id>"`.
    - `lookup(job_id, rid) -> tuple[int, str, dict]` returns `(instance_id, result_id, issue_dict)` for the download step.

- [ ] **Step 1: Write the failing tests.** Use a fake airdc and a fake `sleep` that advances a fake clock.
  - `test_query_fallback`:
    - The fake returns nothing usable for `"Terra Obscura 003"`, then returns matches for `"Terra Obscura 3"`.
    - The job tries the patterns in the order `"Terra Obscura 003"`, `"Terra Obscura 3"`, `"Terra Obscura #3"`.
    - It stops after the first query that has at least one *visible* result.
    - The issue's `query == "Terra Obscura 3"`.
  - `test_pacing`: consecutive `hub_search` calls are at least `gap` apart on the fake clock. When `hub_search` returns a `queue_time` of 15 s, the gap is at least 15 s.
  - `test_dedupe_by_tth`: two results with the same TTH become one row, with `sources` summed.
  - `test_hidden_count`: results for the wrong series or issue are excluded, and counted in `hidden`.
  - `test_replace_job_same_series`: a second `submit` for the same comic cancels the first (`state == "cancelled"`) and calls `delete_instance` for its instances.
  - `test_airdc_error_marks_job`: an `AirDCError("unreachable")` sets `state == "error"` with a message, and the worker keeps serving later jobs.

- [ ] **Step 2: Run the tests and confirm they fail.**

- [ ] **Step 3: Implement.**
  - For each issue:
    1. Create an instance.
    2. For each pattern: wait until `last_search + max(gap, last_queue_time)`, run `hub_search`, `sleep(collect_wait)`, read `results`, then parse and score them.
  - Annual patterns use the annual's series name. The extensions are the global set.
  - Use a lock around the jobs dict.
  - Results from AirDC++ are data. Store only the listed fields.

- [ ] **Step 4: Run the tests and confirm they pass.**

- [ ] **Step 5: Commit.**
  - Run: `git commit -m "feat: paced per-issue search jobs with scoring"`

### Task 6: Download manager

**Files:**
- Create: `downloads.py`
- Test: `tests/test_downloads.py`

**Interfaces:**
- Consumes:
  - `JobRunner.lookup` (Task 5)
  - `AirDC.download` and `bundles` (Task 4)
  - `MylarApi.force_process` (Task 3)
- Produces `class DownloadManager(airdc, mylar_api, runner, staging_dir: str, poll: float = 10)`:
  - `queue(job_id: str, rids: list[str]) -> list[dict]`. Each pick gets `{rid, issue_id, ok: bool, error: str | None}`. The target is `os.path.join(staging_dir, issue_id) + os.sep`.
  - `start()` starts the watcher thread.
  - `items() -> list[dict]` returns `{issue_id, comic_id, series, number, name, state, progress, error, filed: bool, mylar_msg}`.
  - `tick()` runs one watcher pass and is public for tests. It:
    1. Refreshes the bundles.
    2. Matches each tracked item to its bundle by `target` starting with the item's staging subfolder.
    3. For a finished item, calls `force_process(subfolder, <the single comic file in it>, issue_id, comic_id)` once, then sets `filed = True`.
    4. Scans `staging_dir` for subfolders that have no tracked item and no active bundle but do contain a comic file. These are orphans from before a restart. It looks up their `comic_id` in `mylar.db` by `IssueID` (in the `issues` table, then `annuals`) and hands them to Mylar the same way.
  - The manager needs the DB path for that lookup, so it also takes `db_path: str` and uses a small new function, `mylar_db.comic_for_issue(db_path, issue_id) -> str | None`. Add it in this task, with a test in `test_mylar_db.py`.

- [ ] **Step 1: Write the failing tests.** Use fakes and a temporary `staging_dir`.
  - `test_queue_targets_staging`: `download` is called with target `<staging>\<IssueID>\`.
  - `test_finished_bundle_triggers_force_process_once`: the bundle goes queued → finished. `force_process` is called exactly once, with the subfolder, the file name, the issue id and the comic id, and the item has `filed == True` after two ticks.
  - `test_failed_bundle_reports_error`: a failed bundle gives `state == "failed"` and passes on the bundle's error text. `force_process` is not called.
  - `test_mylar_down_retries`: `force_process` raises `MylarApiError` on the first tick and succeeds on the next. Between the two ticks, `mylar_msg` says that Mylar is not reachable and that the tool will retry.
  - `test_orphan_staging_processed_on_start`: a pre-existing `<staging>\<IssueID>\x.cbz` in the fixture DB, with no bundle, causes `force_process` with the right `comic_id`.
  - `test_download_expired_instance`: `AirDCError(kind="expired")` from `download` gives `ok == False` and the error `"Search expired — search this series again."`
  - In `test_mylar_db.py`, `test_comic_for_issue` checks an issue, an annual and an unknown id (which returns `None`).

- [ ] **Step 2: Run the tests and confirm they fail.**

- [ ] **Step 3: Implement.**
  - The watcher thread loops `tick()` every `poll` seconds and logs exceptions without dying.
  - A comic file has an extension in the global set. If a subfolder holds more than one, process each.

- [ ] **Step 4: Run the tests and confirm they pass.**

- [ ] **Step 5: Commit.**
  - Run: `git commit -m "feat: download manager hands finished bundles to Mylar"`

### Task 7: HTTP server

**Files:**
- Create: `server.py`, `start.bat` (`@"D:\Programs\Python310\python.exe" "%~dp0server.py"`)
- Test: `tests/test_server.py`

**Interfaces:**
- Consumes everything above.
- Produces:
  - `make_server(cfg: Config, airdc, mylar_api, runner, downloads, host="127.0.0.1", port=None) -> ThreadingHTTPServer`. Dependencies are injected so the tests can use fakes.
  - `main()`, which builds the real objects from `config.load(...)`, starts the runner and the download watcher, and serves.

**Routes.** JSON in and out. Errors are returned as `{"error": "<message>"}` with a 4xx/5xx status.

| Method and path | Returns |
|---|---|
| `GET /` | `static/index.html`. Static files are served only from `static/`, with path traversal rejected. |
| `GET /api/health` | `{"mylar_db": "ok"\|msg, "mylar_api": "ok"\|"unreachable", "airdcpp": AirDC.status()}`. Cached for 15 s. |
| `GET /api/series?mode=wanted\|all` | `{"series": [...]}`. Returns 503 with an error if `MylarDbError` is raised. |
| `GET /api/series/<comic_id>/issues?mode=` | `{"issues": [...]}` from `missing_issues`. |
| `POST /api/series/<comic_id>/search` | Body `{"mode": "wanted"\|"all", "issue_ids": [optional subset]}`. Returns `{"job": id}`. Returns 409 `{"error": "AirDC++ isn't reachable at <url>"}` (or the login/no-hubs message) when health says AirDC++ isn't ok. |
| `GET /api/jobs/<id>` | `JobRunner.get`, or 404. |
| `POST /api/download` | Body `{"job", "picks": [rid]}`. Returns `{"results": [...]}` from `DownloadManager.queue`. |
| `GET /api/queue` | `{"items": DownloadManager.items()}` |

- [ ] **Step 1: Write the failing tests.** Start `make_server` on port 0 in a thread, with the fixture DB and fakes, and call it with `urllib`.
  - `test_series_wanted_and_all`: checks the counts from the Task 2 fixture.
  - `test_health_airdcpp_down`: the fake status is `"unreachable"`. `/api/health` reports it, `/api/series` still returns 200, and `POST .../search` returns 409 with the text `"AirDC++ isn't reachable at http://127.0.0.1:5600"`.
  - `test_search_subset`: when `issue_ids` is given, only those issues are submitted.
  - `test_no_secrets`: no response body from any route contains the configured password or API key.
  - `test_static_traversal`: `GET /static/../config.ini` returns 404.
  - `test_binds_localhost`: `server.server_address[0] == "127.0.0.1"`.

- [ ] **Step 2: Run the tests and confirm they fail.**

- [ ] **Step 3: Implement with `http.server.BaseHTTPRequestHandler`.** Suppress the default per-request stderr logging and log one line per API call instead.

- [ ] **Step 4: Run the tests and confirm they pass.** Also run the whole suite.

- [ ] **Step 5: Commit.**
  - Run: `git commit -m "feat: JSON API server"`

### Task 8: The page

**Files:**
- Create: `static/index.html`. One file containing inline CSS and JS.
- Test: a manual check in the built-in browser against `start.bat`, using the real Mylar DB and a fake or real AirDC++.

**What the page must do** (spec, Flow sections 1–3):
- **Header:**
  - A health banner from `/api/health`, refreshed every 15 s. It shows the messages from the spec's Errors table.
  - The search buttons are disabled when `airdcpp != "ok"`.
- **Series table:**
  - Columns: name (year), publisher, have/total, missing, wanted.
  - A filter box matches name or publisher.
  - Clicking a column header sorts by name, missing or publisher.
  - A **Wanted only / All missing** toggle, saved in `localStorage` key `mad.mode`. Wrap `localStorage` access in try/catch.
- **Clicking a series:**
  1. A detail pane opens with the missing issues from `/api/series/<id>/issues`.
  2. If there are more than 40, it shows a prompt with **All**, **First 40** and **Range from–to**, which decides `issue_ids`.
  3. Otherwise the search starts at once.
  4. While searching, the page polls `/api/jobs/<id>` every 2 s and shows "searching #N of M".
  5. Each issue block lists its top 5 results, with "show all (k)" for the rest and "Nothing found (h hidden)" when it has none.
  6. Each result row has a checkbox, the name, a human-readable size, sources, slots and score.
- **Download:**
  - A **Download ticked (n)** button posts to `/api/download` and shows a per-pick ok/error.
- **Queue panel:**
  - Shows `/api/queue` every 5 s: series #number, state, a % bar, and either "filed by Mylar ✓" or the error / Mylar message.
  - When an item becomes filed, the page refreshes the series row.
- **Rendering:**
  - Every value from the API goes in with `textContent`.
  - Light and dark colours come from `prefers-color-scheme`.
  - The layout works at 1280 px and down to 800 px.

- [ ] **Step 1: Write the page.**

- [ ] **Step 2: Run it.**
  1. Start `start.bat`.
  2. Open `http://localhost:8095` in the built-in browser.
  3. Confirm that the series list loads, the toggle persists across a reload, the filter and sort work, and that the banner appears while AirDC++ is closed.

- [ ] **Step 3: Commit.**
  - Run: `git commit -m "feat: series list, search and queue page"`

### Task 9: Live check + docs

**Files:**
- Create: `README.md` (setup per the spec, how to start, autostart via a shortcut in `shell:startup`)

- [ ] **Step 1:** Frank enables the AirDC++ Web Server and the user (spec, Setup) and fills in `config.ini`. `/api/health` should then show all three as `ok`.

- [ ] **Step 2:** Search one real series with 3 to 10 Wanted issues. Frank reviews the ranking. Record any filename pattern that matched wrongly as a new `test_matcher` case, and fix it.

- [ ] **Step 3:** Tick one result for a **Skipped** issue and download it. Confirm all of the following:
  - The file lands in `q:\Media\mylar_airdc\<IssueID>\`.
  - `forceProcess` is called.
  - Mylar moves it into the series folder.
  - The issue's `Location` is set.

  If Mylar refuses because the issue is Skipped, add the `queueIssue` fallback (change 1 at the top of this plan) and tell Frank.

- [ ] **Step 4:** Write `README.md`.

- [ ] **Step 5: Commit.**
  - Run: `git commit -m "docs: setup and usage"`
