# Series and issue editing: design

Status: draft 2026-12-23, for review.
Builds on: `docs/specs/2026-12-22-standalone-app-design.md` (sections 1, 2 and 4).

## Goal

The app replaces Mylar entirely. Everything Frank does to a series or an issue in Mylar has to be doable in the
app: say which issues he wants, pause a series, skip its annuals, and correct its details. Today the app shows
statuses but can't change them, and at switchover position 3 nothing can.

This design covers series and issue editing only. Other Mylar features the app may still lack (story arcs, the
weekly pull list) are separate work.

## Decisions

| Question | Decision |
|---|---|
| Issue states | Two: **Wanted** and **Skipped**. Mylar's four levels are more than the app needs |
| Series actions | Pause, Skip annuals, Edit details (name, start year, publisher, folder). No removing a series |
| When editing works | At switchover position 3 only |
| Switching back after edits | Blocked: once anything is edited at position 3, positions 1 and 2 close |
| Storage | The catalogue rows in `data/app.db` are edited directly; `mylar.db` is never written |

## 1. What Wanted means

This applies at every position, so the Wanted list matches before the switch.

- **Have:** an issue with a file in the library index. Its status doesn't matter.
- **Wanted:** an issue with no file whose status is Wanted. From Mylar, both **Wanted** and **Snatched** count
  as Wanted.
- **Skipped:** an issue with no file whose status is anything else. From Mylar: **Skipped**, **Ignored** and
  **Archived**.
- **Paused series:** none of its issues show in Wanted or get searched, whatever their own status.
- **Skip annuals:** that series' annuals count as Skipped, whatever their own status. The main run is unaffected.
- **Not yet released:** Wanted issues wait until their date, as now.
- **New issues from ComicVine** arrive Wanted, or Skipped when the series is paused, or when the issue is an
  annual of a series with Skip annuals on.

### Snatched

Mylar's Snatched meant "a download was sent". Downloads that never arrived stayed Snatched with no obvious way
out. All 303 of Frank's Snatched issues have no file. The app has no Snatched status:

- with a file, the issue is Have;
- without one, it's Wanted, so it shows in Wanted and gets searched again;
- the app's own downloads are queue rows: running, held with a reason and Retry filing, or filed. Once filed,
  the library index sees the file and the issue is Have.

### Effect today

Wanted drops from every issue with no file that isn't Ignored or Archived (Mylar's Skipped included) to about
1,124 issues (821 Wanted plus 303 Snatched). About 4,147 issues are Skipped.

## 2. Edit controls

At positions 1 and 2 the controls are shown greyed out, with "Editing opens at position 3".

**Issues:**
- **Series gallery:** each issue with no file has a Want/Skip toggle. Cards can be selected (click, shift-click
  for a range) and wanted or skipped together. The header has **Skip all missing** and **Want all missing**.
- **Wanted list:** each row has **Skip**.

**Series** (gallery header):
- **Pause / Resume.**
- **Skip annuals:** on/off.
- **Edit details:** name, start year, publisher, folder.
  - **Folder:** must be an existing folder under a library root, or the change is refused with the reason and
    nothing changes. It changes where the app looks and files; no file moves. The library index re-matches
    that series' files at once.
  - **Name or start year:** new filings use the new details. Rename files suggests names from them for
    existing files; nothing is renamed by itself.
  - **ComicVine refreshes** never overwrite a detail Frank edited. They still add new issues.

**Undo:** every edit is an entry in Filing history, of kind `edit`, holding the old values. A bulk action is one
entry. The entry reads like "Skipped 12 issues of Batman (1940)". Undo puts the old values back. A value changed
again since is left alone and named in the result, as with file undo.

## 3. Storage, lock and safety

**Storage** (migration in `data/app.db`; `mylar.db` is never written):
- **issues.status** stays. Mylar's values are read through the mapping in section 1. Edits write `Wanted` or
  `Skipped`.
- **series** gains:
  - `paused`
  - `skip_annuals`
  - `edited`: which of name, year, publisher and folder Frank changed, so ComicVine leaves them alone.

**Switchover lock:**
- The first edit at position 3 sets a "catalogue edited" mark.
- After that, positions 1 and 2 are greyed out in Settings with "Your edits would be overwritten by Mylar's". The
  server refuses the switch with 409.
- Before any edit, switching back works as now, so position 3 can be tried first.

**Requests:** the edit routes are POSTs under the same local-only, JSON-only guard as every other route. At
positions 1 and 2 they answer 409 "Editing opens at position 3".

## Testing

- **Catalogue:**
  - the mapping, including Snatched
  - pause and skip annuals
  - new ComicVine issues arriving with the right status
  - edited details surviving a refresh
- **Server:**
  - 409 at positions 1 and 2
  - single and bulk edits
  - undo, including a value changed since
  - the switchover lock
  - a folder outside the library roots refused
- **Pages:** the toggles, bulk selection, and the greyed-out state.
- **Live check:** after Frank turns off Mylar's searches, switch to 3, skip and un-skip an issue, and undo it.
  Frank decides when.

## Review Focus

- A ComicVine refresh running while a bulk edit writes the same series.
- Undo of a bulk edit after a ComicVine refresh added new issues to that series.
- A folder edit to a folder another series already uses.
- Pausing a series that has a download in the queue: the download still finishes and is filed.
- A series whose annuals are its only missing issues, with Skip annuals on: it leaves Wanted entirely.
