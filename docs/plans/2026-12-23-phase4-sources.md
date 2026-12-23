# Phase 4: Sources and Scoring Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Searches cover three sources at once: DC hubs, Easynews, and usenet through Newznab indexers. The best result is picked by point rules you edit, and the activity pane shows why it won ("+10 digital, +5 Empire, +2 DC").

**Architecture:**
- **One source interface** (`sources.py`): every source can search a pattern, download a hit into a folder, report progress per folder, and report its status.
  - **`DCSource`** wraps today's AirDC++ client and its pacing.
  - **`EasynewsSource`** (`easynews.py`) is the JSON search ported from the fork. Downloads go over HTTP with resume.
  - **`UsenetSource`** (`newznab.py` + `sabnzbd.py`) searches Newznab indexers and sends NZBs to SABnzbd.
- **The search job** (`search_job.py`) asks every enabled source the same pattern at the same time, each at its own pace. It pools the hits and runs the matcher's hard rules over the pool. The pick is decided by **point rules** (`scoring.py`).
- **Downloads land where they do today**, in `staging\<IssueID>\`, so the queue and the hand-off to Mylar stay as they are. The queue reads progress from every source instead of only from AirDC++ bundles.
- **Settings:** source settings and keys live in `app.db`, entered on the Settings page. Responses only ever say a secret is "set".

**Tech Stack:** Python 3.10 standard library (`urllib`, `xml.etree`, `http.server` in tests, `threading`); browser ES modules; Node 25 `node --test`.

**Spec:** `docs/specs/2026-12-22-standalone-app-design.md`: section 3 (Sources, scoring and engines), "Features carried over" (Result scoring, Easynews source), build order phase 4.

## Global Constraints

- Standard-library Python only (spec: "standard-library Python as now"). No npm packages.
- **Secrets never appear** in logs, the activity pane, errors or API responses. This covers the Easynews password, Newznab keys (which also sit inside NZB links) and the SABnzbd key. `GET` routes return `{"set": true|false}` in their place.
- **Never overwrite a file. Nothing is deleted outright:** a replaced or leftover file goes to the Recycle Bin (`downloads.recycle`).
- `mylar.db` is read-only. The library is read-only in this phase: filing stays with Mylar, as today (switchover position 1).
- Page text is set with `textContent` only. No `innerHTML`.
- **Line endings:** these files are CRLF, so edit them byte-safely and keep CRLF: `search_job.py`, `downloads.py`, `airdcpp.py`, `mylar_api.py`, `mylar_db.py`, `tests/fakes.py`, `tests/test_downloads.py`, `tests/test_search_job.py`, `tests/test_matcher.py`, `tests/test_mylar_db.py`, `tests/test_mylar_api.py`. New files are LF.
- **Tests:**
  - Python: `PYTHONUTF8=1 D:\Programs\Python310\python.exe -m unittest discover -s tests`
  - Page: `node --test "tests/js/*.test.mjs"`
  - No test may reach the internet, Easynews, an indexer, SABnzbd or AirDC++. Use fakes or a local `http.server`.
- Keys and passwords are typed by Frank into Settings. They are never read from Mylar's `config.ini`. Only indexer names and URLs may be prefilled from it (spec: "you re-enter their keys").

## What the real setup showed (2026-12-23)

- **SABnzbd 5.1.3** answers at `http://localhost:8085`. Mylar sends it the category `comic-related` and watches `q:\Comics\New\`.
- **Mylar's Newznab indexers:** AltHub (`https://api.althub.co.za`, enabled) and NZBsu (`https://api.nzb.su`, disabled). Mylar's DDL is on.
- **The fork's Easynews provider** (`easynews-ddl-provider:mylar/easynews.py`):
  - **Search:** `GET https://members.easynews.com/2.0/search/solr-search/advanced` with HTTP basic auth.
    - Parameters: `gps=<query>`, `fex=cbr,cbz,cb7,pdf`, `pby=250`, `pno=<page>`, `s1=dsize`, `s1d=-`, `spamf=1`, `st=adv`, `sb=1`.
  - **Reply:** JSON with `dlFarm`, `dlPort` and `data`. Each item has the hash in `"0"`, the extension in `"2"`, the size in `rawSize` (or `"4"`), the file name in `"10"`, plus `passwd` and `virus` flags.
  - **Download link:** `https://members.easynews.com/<dlFarm>/<dlPort>/<hash><ext>/<filename><ext>`, fetched with the same basic auth.
- **The search job today:**
  - It is built around one AirDC++ instance per issue.
  - Result IDs are `"<instance>:<result>"`.
  - The pick is `matcher.pick_points` (digital, Empire) plus `largest`, from `config.ini [scoring]`.

## Rulings made while planning

1. **Same patterns for every source.** Each pattern (`patterns()`, `seed_patterns()`) goes to every enabled source at once. An issue stops searching once any source's hits match it. *Cost if wrong:* an indexer that words names differently finds less. A per-source pattern hook can come later.
2. **One pool, then hard rules.** The matcher's `score()` and upgrade mode's digital-only check stay the pass/fail layer for every source. A wrong issue never wins on points. Hits from different sources are never merged into one row: the same release on DC and Easynews shows twice, and the rules pick between them.
3. **Point rules replace `pick_points` and `largest`.**
   - A rule is `{label, type, value, score}`. The types:

     | Type | Matches when |
     |---|---|
     | `contains` | the name contains the value, case ignored |
     | `regex` | `re.search` finds the value, case ignored |
     | `size` | the size is within `"min-max"` MB; either end may be blank |
     | `source` | the source is `dc`, `easynews` or `usenet` |

   - **Defaults:**

     | Label | Type | Value | Score |
     |---|---|---|---|
     | `digital` | contains | `digital` | +10 |
     | `Empire` | regex | `\bempire\b` | +5 |
     | `hybrid` | contains | `hybrid` | −10 |
     | `DC` | source | `dc` | +2 |

   - **Ties** go to the larger file, then the match score. This keeps today's "largest wins" behaviour without a fifth rule type.
   - `config.ini [scoring]` is no longer read.
   - *Cost if wrong:* someone relying on `[scoring] empire=10` sees Empire count +5 until the rule is edited in Settings.
4. **Result IDs become `"<source>:<id>"`** for every source, e.g. `dc:3:abc`, `easynews:<hash>`, `usenet:<indexer>|<guid>`. Tests that spell the old `"3:abc"` form are updated. *Cost if wrong:* none. IDs never outlive a run.
5. **AirDC++ instances:** `DCSource` makes one instance per search call. The job releases a search's instance as soon as none of its hits were kept, and releases all of them when the job is replaced. *Cost if wrong:* more instances alive at once than today, though each expires after 120 minutes anyway.
6. **A source that fails doesn't fail the search.**
   - The error goes to the activity pane and the other sources carry on.
   - A job fails only when every enabled source failed on its first search.
   - Empty results count towards dead ends only when no source errored during the job.
   - *Cost if wrong:* a source that silently returns nothing (a bad indexer) still feeds dead ends.
7. **Pacing:**

   | Source | Gap between searches | Notes |
   |---|---|---|
   | DC | today's `search_gap` plus AirDC++'s queue time | |
   | Easynews | 3 s | at most 2 pages of 250 |
   | Each Newznab indexer | 5 s | |

   - An indexer that reports its API limit (error code `500` or HTTP 429) is paused for an hour.
   - Bad credentials (codes `100`–`102`, HTTP 401/403) pause that source until its settings change.
   - *Cost if wrong:* slower searches, or an indexer ban if 5 s is too fast.
8. **Usenet downloads go through SABnzbd's `addurl`.**
   - `nzbname` is the IssueID and the category is the one in Settings (blank means SABnzbd's default).
   - When SABnzbd's history says `Completed`, the comic files under its `storage` folder are moved into `staging\<IssueID>\` and the emptied folder goes to the Recycle Bin. `Failed` fails the queue row with SABnzbd's `fail_message`.
   - The category must not be `comic-related`, because Mylar's own post-processing watches that one. Settings refuses it.
   - *Cost if wrong:* SABnzbd keeps a copy of the NZB link, with the indexer key in it, in its own history. Mylar does the same today.
9. **Easynews downloads run in the app.**
   - At most 2 at a time, written to `<name>.part`, which is renamed to `<name>` when complete.
   - A broken connection retries up to 5 times with `Range: bytes=<part size>-`.
   - A `.part` left from an earlier run is resumed when the same issue is queued again.
   - The queue already ignores `.part` because it isn't a comic extension.
10. **Engines are phase 6.** This phase assumes SABnzbd and AirDC++ are already running, and a source whose engine is down shows `unreachable`.
11. **Health pills:** the header gains `Easynews` and `Usenet` pills, shown only when the source is enabled.

## Review Focus

1. **One source slow, down or answering garbage** (Easynews timing out, an indexer returning HTML or an error page, SABnzbd stopped). Expected: the other sources' hits still arrive at their usual pace, the job finishes, the activity pane names the failing source, and no thread hangs. A whole search waits no longer than the slowest source's timeout of 30 s. Tested in Task 3 (`test_failing_source_does_not_stop_the_others`) and Task 7 (`test_indexer_returns_html`).
2. **Secrets leaking:**
   - an indexer key inside an NZB link shown in a result row, the activity pane or an error message
   - the Easynews password in an exception text
   - the SABnzbd key in a logged URL

   Expected: never shown. Tested in Task 7 (`test_key_never_in_hits_or_errors`), Task 8 (`test_sab_key_never_logged`) and Task 9 (`test_settings_never_return_secrets`).
3. **An interrupted Easynews download** (the connection drops at 40 %, or the app restarts mid-file). Expected: it resumes from the `.part` size, never restarts from zero, and never leaves a half file under the real name. Tested in Task 6 (`test_resume_after_drop`, `test_part_from_earlier_run_resumes`).
4. **The same release on two sources.** Expected: two rows, each with its source shown. The pick follows the rules, so DC's +2 decides between otherwise equal hits, and downloading one doesn't block the issue for the other. Tested in Task 3 (`test_same_release_on_two_sources`).
5. **Hostile or odd names from Easynews and indexers** (HTML in a title, a path separator in a file name, non-ASCII). Expected: shown as text, and the saved file name can't escape `staging\<IssueID>\`. Tested in Task 6 (`test_filename_cannot_escape_folder`) and pinned by the `textContent` constraint.

---

### Task 1: Point rules

**Files:**
- Create: `scoring.py`
- Test: `tests/test_scoring.py`

**Interfaces:**
- Produces:
  - `DEFAULT_RULES: list[dict]` (ruling 3) and `TYPES = ("contains", "regex", "size", "source")`
  - `validate(rules) -> list[dict]`: returns cleaned rules, or raises `ValueError` with a message naming the bad rule
  - `evaluate(rules, name: str, size: int, source: str) -> tuple[int, list[str]]`: returns `(total, why)`, where `why` is `["+10 digital", "+5 Empire", "+2 DC"]`, the matching rules in rule order, with the sign always shown

- [ ] **Step 1: Write the failing tests** in `tests/test_scoring.py`:
  - `test_defaults_for_an_empire_digital_on_dc`: `evaluate(DEFAULT_RULES, "Batman 402 (1986) (digital) (Son of Ultron-Empire).cbz", 30<<20, "dc") == (17, ["+10 digital", "+5 Empire", "+2 DC"])`
  - `test_hybrid_cancels_digital`: `"X 001 (2001) (digital-hybrid).cbr"` from `"easynews"` gives `(0, ["+10 digital", "-10 hybrid"])`
  - `test_size_range`: rule `{"label":"big","type":"size","value":"20-","score":3}` matches 20 MB and up, not 19.9 MB; `"-5"` matches up to 5 MB; `"10-20"` is inclusive at both ends
  - `test_regex_is_case_blind_and_word_bound`: `\bempire\b` matches `"(EMPIRE)"` but not `"Empires"`
  - `test_validate_rejects`: each raises `ValueError` with the rule's label in the message:
    - an unknown type
    - a bad regex `"("`
    - a size `"abc"`
    - a source `"ftp"`
    - a score that isn't an int, or is outside −100…100
    - an empty label
    - more than 50 rules
  - `test_validate_trims_and_keeps_order`
- [ ] **Step 2: Run** `python -m unittest tests.test_scoring`. Expected: ImportError.
- [ ] **Step 3: Implement `scoring.py`.** Source labels in `why` are `DC`, `Easynews` and `Usenet` when the rule's own label is the source value; otherwise the rule's label is used.
- [ ] **Step 4: Run it.** Expected: OK.
- [ ] **Step 5: Commit** `feat: point rules for picking the best result`

### Task 2: The source interface and DCSource

**Files:**
- Create: `sources.py`
- Modify: `airdcpp.py` (CRLF): `AirDCError` subclasses `sources.SourceError`
- Test: `tests/test_sources.py`

**Interfaces:**
- Produces, in `sources.py`:
  - `class SourceError(Exception)`: `__init__(self, kind: str, message: str = "")`, with `kind` one of `expired`, `auth`, `unreachable`, `limited`, `other`
  - `@dataclass Hit`: `source: str`, `id: str`, `name: str`, `size: int`, `sources: int = 0`, `free_slots: int = 0`, `key: str = ""`, `link: str = ""`
    - `rid` is a property: `f"{source}:{id}"`
    - `link` may hold a secret. It is never logged, and `server.py` never returns it.
  - `@dataclass Batch`: `handle: object`, `hits: list`
  - `@dataclass Progress`: `state: str` (`queued`, `downloading`, `finished` or `failed`), `progress: float`, `error: str | None`
  - `LABELS = {"dc": "DC", "easynews": "Easynews", "usenet": "Usenet"}`
  - The protocol every source meets:
    - `name: str`
    - `search(pattern: str, limit: int, cancelled: Callable[[], bool]) -> Batch | None`: returns `None` when cancelled
    - `release(handle) -> None`
    - `download(hit: Hit, target_dir: str) -> None`: raises `SourceError`
    - `progress() -> dict[str, Progress]`: keyed by `os.path.normcase(target_dir)`
    - `status() -> str`: one of `ok`, `off`, `not configured`, `unreachable`, `auth failed`, `limited`
  - `class DCSource`:
    - `__init__(self, airdc, gap: float, collect_wait: float, sleep=time.sleep, clock=time.monotonic, feed=None)`
    - `name = "dc"`
    - It holds today's `_wait_turn` and `_hub` logic and the `next_allowed` pacing, moved out of `JobRunner`.
    - `search` creates an instance, runs `hub_search` and collects. The `Hit` id is `"<instance>:<result id>"`, `key` is the TTH, and `handle` is the instance.
    - `release` deletes the instance.
    - `download` calls `airdc.download(instance, result_id, target)`.
    - `progress` maps `airdc.bundles()` by the folder of each bundle's target.
    - `status` returns `airdc.status()`.
    - Its feed lines are today's: `searching hubs for "…"` and `AirDC++ queued the search, sending in N s`.

- [ ] **Step 1: Write the failing tests**, reusing `FakeAirDC` and `Clock` from `tests/test_search_job.py` (move them to `tests/fakes.py` if importing across test modules is awkward):
  - `test_dc_search_paces_and_collects`: two searches 10 s apart with gap 10; with `queue_time=3` they are 13 s apart, and hits come back with `rid == "dc:1:r1"`
  - `test_dc_search_cancelled_mid_wait_returns_none_and_frees_instance`
  - `test_dc_progress_by_folder`: a bundle targeting `q:\stage\i1\X.cbz` reports under `normcase("q:\\stage\\i1")`
  - `test_dc_download_passes_instance_and_result`
  - `test_airdc_error_is_a_source_error`
- [ ] **Step 2: Run** `python -m unittest tests.test_sources`. Expected: ImportError.
- [ ] **Step 3: Implement `sources.py`; make `AirDCError` subclass `SourceError`.**
- [ ] **Step 4: Run** `tests.test_sources tests.test_airdcpp`. Expected: OK.
- [ ] **Step 5: Commit** `feat: source interface, with DC hubs as the first source`

### Task 3: Search jobs over all sources

**Files:**
- Modify: `search_job.py` (CRLF), `server.py` (construction only)
- Test: `tests/test_search_job.py` (CRLF), `tests/test_activity.py`

**Interfaces:**
- Consumes: `sources.*` (Task 2), `scoring.evaluate` (Task 1).
- Produces:
  - **Constructor:** `JobRunner(airdc=None, gap=10, collect_wait=5, *, sources=None, rules=None, sleep, clock, feed, on_searched)`. `sources` is an object with `enabled() -> list[Source]` and `get(name) -> Source | None`. When `sources` is None, the runner wraps `airdc` in a one-source set (`DCSource(airdc, gap, collect_wait, sleep, clock, feed)`), so existing callers and tests keep working. `rules` is a callable returning the current rule list (default `lambda: scoring.DEFAULT_RULES`).
  - **Result rows** gain `source` (the name), `label` (the `LABELS` value) and `why` (`list[str]`). `pick` becomes the rules' total. `rid` is `Hit.rid`. Rows never carry `link`.
  - **`lookup(job_id, rid) -> tuple[str, Hit, dict]`** returns `(source name, hit, issue dict with result_name)`. Downloads use it.
  - **Pooled search:** `_pool(job, pattern, label, limit) -> list[tuple[Source, Batch]] | None`. It runs each enabled source's `search` in its own thread and joins them all; `None` means the job was replaced.
- [ ] **Step 1: Update the existing tests** for ruling 4 (`"1:r1"` becomes `"dc:1:r1"`) and ruling 3 (expected `pick` values under the default rules). Run them, and expect failures only on those lines.
- [ ] **Step 2: Write the failing tests:**
  - `test_failing_source_does_not_stop_the_others`: source A raises `SourceError("unreachable")` and source B returns a matching hit. The job is `done`, the issue has B's row, the activity pane names A, and the job is not reported to `on_searched`.
  - `test_all_sources_failing_fails_the_job`
  - `test_sources_search_side_by_side`: two fake sources whose `search` sleeps 0.3 s each on a real clock; the pattern takes under 0.5 s in total
  - `test_same_release_on_two_sources`: identical names from `dc` and `easynews` give two rows; `best` is the DC row (+2); and `lookup` on the Easynews rid returns `"easynews"`
  - `test_pick_breakdown_in_activity`: the winner's line in the feed contains `+10 digital, +5 Empire, +2 DC`
  - `test_pick_tie_goes_to_larger_file`
  - `test_unkept_batches_are_released`: a pattern whose hits match nothing releases its handle; a kept batch isn't released until the job is replaced
  - `test_smart_search_fills_from_the_pool`: a seed's Easynews hits fill later issues
- [ ] **Step 3: Run them.** Expected: they fail.
- [ ] **Step 4: Implement.**
  - Move the AirDC++ pacing into `DCSource`.
  - `_search_issue` and `_seed` call `_pool`. `_match` takes `[(source, hit)]` and computes `pick`/`why` from `evaluate(rules(), hit.name, hit.size, source.name)`.
  - `_mark_pick` orders the singles by `(pick, size, score)`.
  - `_report` follows ruling 6.
  - The job error message for "all failed" is `"No source could search: " + "; ".join(f"{label}: {error}")`.
- [ ] **Step 5: Run** `tests.test_search_job tests.test_activity tests.test_server`. Expected: OK.
- [ ] **Step 6: Commit** `feat: search every enabled source at once and pick by point rules`

### Task 4: Downloads from any source

**Files:**
- Modify: `downloads.py` (CRLF)
- Test: `tests/test_downloads.py` (CRLF)

**Interfaces:**
- Consumes: `JobRunner.lookup` (Task 3); the source set's `get(name)` and `enabled()`.
- Produces:
  - **Constructor:** `DownloadManager(airdc, mylar_api, runner, staging_dir, db_path, ..., sources=None)`. With `sources` None it wraps `airdc` as in Task 3.
  - **`queue`** calls `sources.get(name).download(hit, sub + os.sep)` and catches `SourceError`. The message for `kind == "expired"` is today's "Search expired — search this series again."
  - **Queue rows** gain `source` (the label).
  - **`tick`** merges `progress()` from every source into one map by folder, in place of `airdc.bundles()`. One source's failing `progress()` is logged once per change and skipped.
  - `check_stall` and `_orphans` stay AirDC++-only. They read `DCSource.progress()`.
- [ ] **Step 1: Write the failing tests:**
  - `test_queue_uses_the_hits_source`: an Easynews hit goes to the fake Easynews source's `download` with `staging\<iid>\`
  - `test_tick_reads_progress_from_every_source`
  - `test_source_progress_failure_skipped`
  - `test_row_shows_source`
- [ ] **Step 2: Run** `tests.test_downloads`. Expected: the new tests fail.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `tests.test_downloads tests.test_server`. Expected: OK.
- [ ] **Step 5: Commit** `feat: the download queue follows every source`

### Task 5: Easynews search

**Files:**
- Create: `easynews.py`
- Test: `tests/test_easynews.py`

**Interfaces:**
- Produces:
  - **Constants:** `SEARCH_URL` (from "What the real setup showed"), `GAP = 3.0`, `PER_PAGE = 250`, `PAGES = 2`, `TIMEOUT = 30`
  - **`EasynewsSource(user, password, staging_parallel=2, http=None, sleep=time.sleep, clock=time.monotonic, feed=None)`**, with `name = "easynews"`
    - `http(url, headers) -> (status, headers, body_bytes)` is injectable, using `urllib` by default. Basic auth goes in a header that is built once and never logged.
    - `search` pages up to `PAGES`, stopping on a short page.
    - It skips items with `passwd` or `virus`, and items without a hash or file name.
    - `Hit.id` is the hash, `name` is `filename + ext`, `size` is `rawSize`, `link` is the download link, `key` is the hash, and `handle` is None.
    - `release` is a no-op.
    - `status()` returns `ok`, `not configured` (no user or password), `auth failed` (the last answer was a 401), or `unreachable`.
  - **`Hit.name` is made safe at build time:** path separators and `:*?"<>|` become `_`, and leading dots are stripped.
- [ ] **Step 1: Write the failing tests**, with a fake `http`:
  - `test_query_parameters`: the URL carries `gps=Batman 402`, `fex=cbr,cbz,cb7,pdf`, `pby=250`, `pno=1`, `s1=dsize`, `s1d=-`, `spamf=1`, `st=adv` and `sb=1`; the Authorization header is `Basic <base64(user:pass)>`
  - `test_hits_from_reply`: a canned reply with `dlFarm`, `dlPort` and three items (one passworded, one flagged as a virus) gives one hit, with `link == "https://members.easynews.com/<farm>/<port>/<hash>.cbz/<name>.cbz"`
  - `test_pages_stop_on_short_page`: a full page then a short page means 2 requests; full pages every time stop at `PAGES`
  - `test_paced`: two searches are at least 3 s apart on the fake clock
  - `test_401_is_auth_failed`: `search` raises `SourceError("auth")` and `status()` returns `auth failed`; neither the exception text nor the feed contains the password
  - `test_not_json_is_unreachable`
  - `test_not_configured`
- [ ] **Step 2: Run** `tests.test_easynews`. Expected: ImportError.
- [ ] **Step 3: Implement the search half of `easynews.py`.**
- [ ] **Step 4: Run it.** Expected: OK.
- [ ] **Step 5: Commit** `feat: Easynews search source`

### Task 6: Easynews downloads with resume

**Files:**
- Modify: `easynews.py`
- Test: `tests/test_easynews.py`

**Interfaces:**
- Produces, on `EasynewsSource`:
  - `download(hit, target_dir)` queues the job and returns at once. Up to `staging_parallel` worker threads run the queue.
  - `progress()` reports each target: `queued`, `downloading` (with bytes done / Content-Length), `finished`, or `failed` (with the error after 5 failed tries).
  - **Constants:** `RETRIES = 5`, `CHUNK = 1 << 20`.
- [ ] **Step 1: Write the failing tests** against a local `http.server` in the test. The server serves a 3 MB body, honours `Range`, and checks basic auth.
  - `test_download_writes_part_then_renames`
  - `test_resume_after_drop`: the server closes the connection after 1 MB on the first request. The second request carries `Range: bytes=1048576-`, and the final file is byte-identical to the original.
  - `test_part_from_earlier_run_resumes`: a 2 MB `.part` already in the folder means one request with `Range: bytes=2097152-`
  - `test_existing_file_is_not_overwritten`: when the target name already exists, the download fails with "already in the staging folder" and the existing file is untouched
  - `test_filename_cannot_escape_folder`: a hit named `..\..\evil.cbz` lands inside `target_dir`
  - `test_gives_up_after_retries`: `progress` reports `failed`
  - `test_401_fails_without_retrying`
  - `test_two_at_a_time`
- [ ] **Step 2: Run them.** Expected: fail.
- [ ] **Step 3: Implement.**
  - The final name is `os.path.join(target_dir, safe_name)`, checked with `os.path.commonpath` against `target_dir`.
  - `.part` is the final name plus `.part`, opened for append.
  - A `206` appends. A `200` to a ranged request truncates the `.part` and starts over.
  - The final `os.replace` happens only once the size matches Content-Length (or the stream ended cleanly with no length given).
- [ ] **Step 4: Run** `tests.test_easynews`. Expected: OK.
- [ ] **Step 5: Commit** `feat: Easynews downloads with resume`

### Task 7: Newznab search

**Files:**
- Create: `newznab.py`
- Test: `tests/test_newznab.py`

**Interfaces:**
- Produces:
  - **Constants:** `CATEGORY = "7030"` (comics), `GAP = 5.0`, `LIMIT_PAUSE = 3600`, `TIMEOUT = 30`
  - **`Indexer(name: str, url: str, key: str, enabled: bool = True)`**, a dataclass
  - **`NewznabSearch(indexers, http=None, sleep, clock, feed)`**
    - `search(pattern, limit, cancelled) -> list[Hit]` asks each enabled indexer in turn, each paced by its own `GAP`, at `<url>/api?t=search&q=<pattern>&cat=7030&limit=<limit>&extended=1&apikey=<key>`.
    - It parses RSS with `xml.etree`. Each `item` gives `title`, the `enclosure`'s `url`, and `length`, falling back to `newznab:attr name="size"`.
    - `Hit(source="usenet", id=f"{indexer.name}|{guid}", name=title, size=…, link=nzb_url)`.
    - The status of each indexer: `ok`, `auth failed` (codes `100`–`102`, HTTP 401/403), `limited` (code `500` or HTTP 429, paused `LIMIT_PAUSE`) or `unreachable`.
    - **One indexer failing logs and skips it.** It raises `SourceError` only when every enabled indexer failed.
  - **`redact(text, keys) -> str`** replaces each key with `•••`. It runs on every error message and feed line here.
- [ ] **Step 1: Write the failing tests** with a fake `http`:
  - `test_query`
  - `test_hits_from_rss`: enclosure length is used, then the attr fallback
  - `test_indexer_returns_html`: an HTML body gives `unreachable` for that indexer, the other indexer's hits still return, and the feed names the indexer
  - `test_limit_pauses_indexer_for_an_hour`: an `<error code="500" description="Request limit reached"/>` means no request to that indexer for 3,600 s on the fake clock
  - `test_bad_key_is_auth_failed`
  - `test_key_never_in_hits_or_errors`: the key appears in no `Hit` field except `link`, in no exception text and in no feed line
  - `test_disabled_indexer_not_asked`
- [ ] **Step 2: Run** `tests.test_newznab`. Expected: ImportError.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run it.** Expected: OK.
- [ ] **Step 5: Commit** `feat: Newznab indexer search`

### Task 8: SABnzbd and the usenet source

**Files:**
- Create: `sabnzbd.py`
- Modify: `newznab.py` (adds `UsenetSource`)
- Test: `tests/test_sabnzbd.py`

**Interfaces:**
- Produces:
  - **`SAB(url, key, category="", http=None)`**:
    - `add_url(nzb_url, nzbname) -> str` (the `nzo_id`), via `mode=addurl&name=…&nzbname=…&cat=…&output=json`
    - `queue() -> dict[nzo_id, dict]` (`percentage`, `status`)
    - `history() -> dict[nzo_id, dict]` (`status`, `storage`, `fail_message`)
    - `version() -> str`
    - Errors raise `SourceError`, with the key and the NZB link redacted.
  - **`UsenetSource(search: NewznabSearch, sab: SAB, recycle=downloads.recycle, feed=None)`**, with `name = "usenet"`:
    - `search` and `status` come from `NewznabSearch`; `status` is `unreachable` when SAB doesn't answer `version()`.
    - `download(hit, target)` calls `add_url(hit.link, <IssueID from target's folder name>)` and remembers `nzo_id → target`.
    - `progress()` maps the queue and history. On `Completed` it moves the comic files found under `storage` (walking it) into `target`, refusing to overwrite. It then recycles `storage` and reports `finished`.
    - The move happens once, guarded per `nzo_id`.
- [ ] **Step 1: Write the failing tests** with a fake `http` and temp folders:
  - `test_add_url_params`
  - `test_progress_from_queue`
  - `test_completed_moves_files_into_staging`: files two levels deep under `storage` end up in `target`, and `storage` is handed to the fake recycle
  - `test_completed_name_clash_fails`: a file already in `target` gives `failed` with the name; nothing is overwritten and nothing is recycled
  - `test_failed_reports_fail_message`
  - `test_sab_key_never_logged`: the key and the NZB link appear in no error or feed line
  - `test_sab_down_is_unreachable`
- [ ] **Step 2: Run** `tests.test_sabnzbd`. Expected: ImportError.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `tests.test_sabnzbd tests.test_newznab`. Expected: OK.
- [ ] **Step 5: Commit** `feat: usenet source through SABnzbd`

### Task 9: Source settings, the source set and the server

**Files:**
- Create: `source_set.py`
- Modify: `server.py`, `config.py` (adds `mylar_indexers(mylar_ini) -> list[dict]`, giving name, url and enabled only)
- Test: `tests/test_source_set.py`, `tests/test_server.py`, `tests/test_config.py`

**Interfaces:**
- Consumes: Tasks 1–8.
- Produces:
  - **Settings stored** with `Catalogue.settings_set`:

    ```
    "sources" = {
      "dc": {"enabled": true},
      "easynews": {"enabled": false, "user": "", "password": ""},
      "usenet": {
        "enabled": false,
        "indexers": [{"name", "url", "key", "enabled"}],
        "sab": {"url": "http://localhost:8085", "key": "", "category": ""}
      }
    }
    ```

    The rules are stored separately: `"rules" = [...]`.
  - **`SourceSet(cat, airdc, cfg, feed=None)`**:
    - `enabled() -> list[Source]` and `get(name) -> Source | None` (the source, even if it is now disabled, so its downloads in flight can finish)
    - `statuses() -> dict[name, str]`, with `off` when a source is disabled
    - `rules() -> list`
    - `reload()`: sources are rebuilt from settings on the next `enabled()` after a change. A source with a download in flight is kept until its queue is empty.
  - **Routes:**
    - `GET /api/settings/sources`: the stored settings with every `password` and `key` replaced by `{"set": bool}`, plus `statuses`, plus `mylar_indexers` (name and URL only)
    - `POST /api/settings/sources`: a partial update. An omitted secret, or `{"set": true}`, keeps the stored value; `""` clears it.
      - It validates that URLs are `http(s)`, indexer names are unique and non-empty, and the SAB category isn't `comic-related` (ruling 8).
      - It answers like the `GET`.
    - `POST /api/sources/<name>/test`: runs a 1-result search for `"Batman"` (Usenet: also SAB `version()`) and returns `{ok, status, message}`, with the message redacted.
    - `GET /api/settings` gains `"rules"` and `"rule_types"`.
    - `POST /api/settings {rules}`: validated by `scoring.validate`, with 400 and its message on a bad rule.
    - `GET /api/health` gains `"sources": statuses()`.
  - **`main()`** builds `SourceSet` and passes it to `JobRunner(sources=…, rules=source_set.rules)` and `DownloadManager(sources=…)`.
- [ ] **Step 1: Write the failing tests:**
  - `test_settings_never_return_secrets`: after posting a password and two indexer keys, the JSON of every `GET` (settings, sources, health, test) contains none of the three values
  - `test_omitted_secret_is_kept_and_empty_clears`
  - `test_sources_validation`: bad URL, duplicate indexer name, and the `comic-related` category each give 400
  - `test_rules_round_trip_and_400`
  - `test_source_set_rebuilds_on_change`: disabling Easynews removes it from `enabled()` while `get("easynews")` still answers
  - `test_mylar_indexers_without_keys`: the fixture ini holds keys, and none appear in the result
- [ ] **Step 2: Run them.** Expected: fail.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `tests.test_source_set tests.test_server tests.test_config`. Expected: OK.
- [ ] **Step 5: Commit** `feat: source settings, keys kept server-side, and health per source`

### Task 10: Settings and finder pages

**Files:**
- Create: `static/js/rules.js` (pure), `tests/js/rules.test.mjs`
- Modify: `static/js/views/settings.js`, `static/js/finder.js`, `static/js/main.js` (health pills), `static/app.css`

**Interfaces:**
- Consumes: Task 9's routes.
- Produces, in `rules.js`:
  - `TYPE_NAMES`
  - `describe(rule) -> string`, e.g. "name contains “digital”: +10"
  - `checkRule(rule) -> string | null`, the client-side check matching `scoring.validate`'s messages for the empty label, the score range, the size format and the source value
  - `formatWhy(why) -> string`, which joins with ", "
- **Settings page:**
  - A "Sources" section: DC (enabled), Easynews (enabled, user, password), and Usenet.
    - Usenet's indexers are a list with name, URL, key, enabled, plus Add and Remove. "Add Mylar's" prefills a name and URL from `mylar_indexers`.
    - SABnzbd has URL, key and category.
  - Secret inputs are `type=password`, blank, with the placeholder "set — leave blank to keep" or "not set".
  - Each source has a Test button that shows its message.
  - A "Picking the best result" section edits the rules (label, type select, value, score, plus Remove and Add) and saves them with one Save.
- **Finder:** each result row shows a source badge (`DC`, `Easynews`, `Usenet`). The pick column's tooltip, and the text under the best row, show `formatWhy(row.why)`.
- **Header:** `Easynews: ok` and `Usenet: ok` pills appear only for enabled sources.
- [ ] **Step 1: Write the failing node tests** for `describe`, `checkRule` (each message) and `formatWhy`.
- [ ] **Step 2: Run** `node --test "tests/js/*.test.mjs"`. Expected: the new tests fail.
- [ ] **Step 3: Implement** `rules.js` and the views.
- [ ] **Step 4: Run the node tests; check in the browser on `tools/devserver.py`.**
  - The dev server gains fake Easynews and usenet sources that return canned hits.
  - Check: save rules and see the pick change; secrets show as "set"; Test buttons; source badges; the breakdown under the best row.
  - `grep -c innerHTML` stays 0.
- [ ] **Step 5: Commit** `feat: source and scoring settings; results show their source and why the pick won`

### Task 11: Live check

- [ ] **Step 1:** Run the full Python suite and the node tests.
- [ ] **Step 2:** Check `/api/activity` and `/api/queue` on the live finder. **Ask Frank before restarting it** on the new code.
- [ ] **Step 3: Frank enters his Easynews login, his AltHub key and his SABnzbd key in Settings.** Claude never types them.
  - Press Test on each source and report the results.
- [ ] **Step 4:** Search one Wanted series with all sources enabled.
  - Report hits per source and the pick breakdown from the activity pane, and confirm no key appears there (search `server.log` for each key's first 6 characters).
  - **Don't download** unless Frank asks.
- [ ] **Step 5:** Report the results.

### Final review

Whole-branch review, as for phases 2 and 3: the review package, an Opus reviewer with this plan's Review Focus, then a fix pass with RED→GREEN tests.
