# Trade paperbacks: design

Status: draft 2026-12-23, for review.
Builds on: `docs/specs/2026-12-23-series-issue-editing-design.md` (journalled edits, position 3).

## Goal

Trade paperbacks and other collected editions are first-class in Bag & Board: you can know which series are
trades, find them, match them, file them under trade-style names, see them beside the series they collect, and
collect a series' trades as easily as its issues.

Trigger: "The Unbelievable Gwenpool: Lost In The Plot" (a one-book trade in the catalogue) found three good
releases and matched none. The matcher wanted an issue number, read "Vol. 05" as a volume marker and skipped it,
didn't uninvert "Gwenpool, The Unbelievable", and penalised the word "Vol." as a trade.

Out of scope: what a trade covers. Owning a trade does not mark the issues it collects as owned, and a missing
issue does not suggest the trade holding it ("option B/C"). That needs per-trade contents that ComicVine has only
patchily, and gets its own design if wanted.

## Decisions

| Question | Decision |
|---|---|
| Trades vs single issues | Trades are their own items. No coverage of single issues |
| How the app knows | A **format** per series: Issues, Trade, One-shot, Graphic novel, Hardcover |
| Collected | Trade, Graphic novel and Hardcover. Matching and naming treat the three alike |
| Naming | Trade-style: `Series Vol. 05 (2006)`, `Parent - Subtitle (2018)` / `Parent Vol. 05 - Subtitle (2018)` |
| Per-series trades setting | On the parent series: Off, **Show** (default), Collect |
| Storage | `data/app.db` only; `mylar.db` is read once, read-only, for starting formats |

## 1. Format

### Storage

- `series.format`: `issues` (default), `trade`, `oneshot`, `gn`, `hc`.
- `series.format_source`: `mylar`, `cv` or `you`. A `you` value is never overwritten by an import or a ComicVine
  refresh.
- `issues.trade_volume`: integer or null. The volume number of a one-book trade, learnt from the file that
  matched it (section 2) or from the library index. Numbered trade runs don't need it: their issue number is the
  volume number.

### Starting values

One-off, at the first start with the new schema, for every series whose format is still unset: read `Type` from
`mylar.db` (read-only) by ComicID. `TPB` → trade, `GN` → gn, `HC` → hc, `One-Shot` → oneshot, anything else
(`Print`, `Digital`, blank) → issues. Source `mylar`. It writes only the format columns, so it runs whether or not
the catalogue has been edited and at any switchover position. If `mylar.db` is missing, every series stays
`issues` and the app says so once in the activity feed.

Today's counts: 57 TPB, 14 GN, 6 HC, 127 One-Shot. Some are wrong (Mylar labels The New Mutants (1983), 107 single
issues, as TPB); you correct those (below).

### New series from ComicVine

`ComicVine.VOLUME_FIELDS` gains `deck` (the short description). The guess, source `cv`, on Add series and on
refresh for series whose source isn't `you`:

- Name or deck contains "trade paperback", "TPB", "collects", "collected edition" or "omnibus" → trade.
- "hardcover" or "HC" → hc. "graphic novel" or "OGN" → gn.
- Otherwise one issue → oneshot; more → issues.

The Add series dialog shows the guess in a Format dropdown you can change before adding (source `you` if changed).

### Correcting

Edit details gains a Format dropdown. It is a series edit like the others (`set_series_fields`, field `format`,
journalled, undoable, position 3 only) and sets the source to `you`. Undo puts the old format and source back.

The Library page gains a Format filter (All, Issues, Collected, One-shot) so the collected series can be reviewed
together.

Changing a format changes how the series is searched, matched and named from then on. No file moves.

## 2. Search and matching

Single-issue series (`issues`) keep today's rules exactly, except the uninversion rule below, which applies to all.

### Uninversion

A name of the form "X, The Y" is read as "The Y X" before normalising ("Gwenpool, The Unbelievable" → "The
Unbelievable Gwenpool"). Also "X, A Y" and "X, An Y". Applies to file names and to ComicVine names.

### Reading a file for a collected or one-shot series

`matcher.parse_filename` gains a trade reading used only when the wanted series is collected or one-shot:

- A volume marker becomes the number: `Vol. 05`, `Vol 5`, `v05`, `Volume 5`, `TPB 5`, `TPB 05`, `Book 5`. A plain
  trailing number (`005`) is also the number.
- The rest of the name, with the marker, a following " - ", and the words TPB, HC, GN, OGN, Omnibus, Deluxe Edition
  and Collection removed, is the series name to compare.

### What matches

- **Numbered trade run** (collected, more than one issue): series name equal, number equal. A file with a trade
  marker earns `TRADE_MARKER_BONUS` (15) and matches within `YEAR_TOLERANCE` as today. A bare number (`The Walking
  Dead 005 (2006)`) matches only if its year is within `TRADE_BARE_YEAR_TOLERANCE` (1) of the trade's cover date,
  so a single issue two years older (`The Walking Dead 005 (2004)` against Vol. 5 of 2006) doesn't.
- **One-book trade** (collected, one issue): the series name is "Parent: Subtitle". A file matches when its
  compared name equals "Parent Subtitle", whatever its volume number. A file named by the subtitle alone
  ("Lost In The Plot (2018)") matches only when its year is within `YEAR_TOLERANCE`. The file's volume number, if
  any, is reported with the match so filing can store it in `issues.trade_volume`.
- **One-shot:** a file with no issue number, or with `1`/`001`, whose name equals the series name.
- **Never:** a collected series never takes a file whose compared name is the parent alone plus an issue number
  ("Unbelievable Gwenpool 024" is not Lost In The Plot).

### Scoring

`TRADE_PENALTY` applies only when the wanted series is `issues`. For collected series it is not applied, and
digital, Empire, group, year and sources score as today.

### Queries

`search_job` builds the queries from the format:

- Numbered trade run, volume n: `<name> Vol <nn>`, `<name> v<nn>`, `<name> TPB <nn>`, `<name> <nnn>`. Smart
  Search's seed query is `<name> TPB`.
- One-book trade: `<parent> <subtitle>`, `<parent> Vol <subtitle>`, `<subtitle> <year>`.
- One-shot: `<name>`, then `<name> 001`.

### Siblings

When a search runs for a one-book trade, its results are also scored against the parent's other one-book trades
that are Wanted (section 4 says how the parent is found), as Smart Search does for a range of single issues. A
sibling's match is offered and auto-downloaded under the same rules as the trade asked for.

### Library index

The library index reads files with the same rules, so `The Walking Dead 005 (2006).cbr` and `The Walking Dead
Vol. 05 (2006).cbz` both count as having Vol. 5, and a one-book trade's file sets its `trade_volume`. Upgrade mode
and Duplicates work for trades unchanged.

## 3. Naming

The naming template still applies. For a collected series the `{series} {number}` part is replaced:

- Numbered trade run: `<series> Vol. <nn>` → `The Walking Dead Vol. 05 (2006) (digital) (Empire).cbz`.
- One-book trade: `<parent> - <subtitle>`, or with a known `trade_volume`, `<parent> Vol. <nn> - <subtitle>` →
  `The Unbelievable Gwenpool Vol. 05 - Lost In The Plot (2018).cbz`.

Numbers use the template's padding (two digits for volumes). A colon in a name becomes " - ". One-shots and
single issues keep the template unchanged. Files go to the series' own folder as today.

Rename files lists trade files whose names don't match, for you to pick; undoable from Filing history as today.

## 4. Trades beside their series

### Finding the parent

A one-book trade's parent is the catalogue series whose uninverted, normalised name equals the part of the trade's
name before the first ":" (or " - "), same publisher, and whose start year is at most the trade's. Where several
fit, the one with the latest start year not after the trade's wins. A trade with no parent in the catalogue is
still a normal series; it just isn't shown in a strip.

### Trades setting

`series.trades`: `off`, `show` (default for every series), `collect`. On the series page header beside Skip
annuals. A journalled series edit, position 3 only.

- **Off:** no strip, no ComicVine lookup.
- **Show:** a Trades strip on the series page lists, in volume order then year:
  - trades in the catalogue whose parent is this series, with their have/wanted state;
  - trades ComicVine has that the catalogue doesn't, each with Add (adds it as a series, format trade, Wanted)
    and Hide (remembered per series in `hidden_trades`, so a wrong link stays gone).
- **Collect:** as Show, and each ComicVine refresh of the series adds new trades it finds as Wanted series.

### ComicVine lookup

`ComicVine.search_volumes("<parent name>")`, keeping volumes whose name starts with the parent's name (either
order of an inverted name) followed by ":" or " - ", same publisher, start year within the parent's run plus two
years. Cached per series in `series_trades` (volume id, name, year, count, cover) with the time looked up;
refreshed with the series' ComicVine refresh, never on page view. Without a ComicVine key the strip shows only
catalogue trades.

## Testing

- Matcher, from real names:
  - all three Gwenpool releases match Lost In The Plot; `001 The Unbelievable Gwenpool 024.cbr` doesn't;
  - `Vol. 05` is reported as the trade volume;
  - `The Walking Dead 005 (2006)` and `The Walking Dead Vol. 05 (2006)` both match The Walking Dead (2004) #5;
    `The Walking Dead 005 (2004)` (single issue year) doesn't;
  - Dark Nights: The Batman Who Laughs as a one-shot matches a file with no number;
  - issues series: trades still rank below singles; uninversion works for an issue file.
- Format: Mylar import mapping and missing `mylar.db`; ComicVine guess cases; Format edit, source `you`, and undo;
  refresh never overwrites `you`.
- Queries per format, including the Smart Search seed.
- Naming for both trade shapes, with and without `trade_volume`, and a colon in a name.
- Parent finding with an inverted name and with two candidate parents; Trades setting edit and undo; Hide.
- ComicVine trade lookup filter and caching (fake ComicVine).
- Pages: format badge and filter, Vol. labels, Trades strip, Add series format dropdown.

## Review Focus

1. A Mylar `Type` that's wrong (The New Mutants as TPB): the series must still match its single-issue files until
   corrected, so the trade reading must not reject an `issues`-style file of a numbered run with a matching year.
2. A one-book trade whose subtitle is also a common phrase ("Origins", "Deviations"): subtitle-alone files need the
   year check, and the parent's name must be present otherwise.
3. Two series sharing a parent name across eras (Batman 1940 and 2016 trades): parent finding picks by year.
4. A numbered trade run and the single-issue run of the same name (The Walking Dead 2003 issues vs 2004 trades):
   the year rule keeps them apart.
5. ComicVine rate limits: the trade lookup must ride the existing refresh queue and never run per page view.
