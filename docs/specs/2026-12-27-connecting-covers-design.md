# Connecting covers: design

2026-12-27. **Status: approved by Frank.**

## What Frank asked for

Some variants are named "connecting variant". Spot them for an issue, and join them edge to edge into the complete
picture.

**Success means:** opening one page shows each picture whole, joined by the app; a wrong or missing join takes a drag
to put right, and stays right; no comic file is ever changed.

## What was found (2026-12-27)

- 14 searches of the DC hubs gave 583 different names; 578 contain one of the words below. The app already takes 568 of
  the 583 for variant covers. The other 15 are whole comics sold with a connecting cover, covers already joined, and one
  "Connecting Cover B" without the word "variant". Only files the app takes for variants are used, at first.
- The words: *connecting, connected, interlocking, interconnecting, interconnected, puzzle piece, puzzle variant,
  triptych*.
- Clues in some names: "5-Part"; "Part A" to "Part D"; "Left", "Middle", "Right". "Cover B" is not a clue: it is the
  issue's cover letter, not a place in the picture.
- An artist's name is spelled several ways across one set ("McKone", "Mike McKone", "Mike McKone & Guru-eFX"), and one
  artist can have several unrelated sets years apart. About 33 names give no artist.
- Artists' sets often appear to span series (Jeff Spokes on three Absolute titles; McKone on the Age of ... books).
- 14 names are covers somebody already joined ("Covers Joined", "Poster Join", "Connecting variants join").
- **Trial on Frank's covers:** Fenoglio's Lower Decks #13-18 join as 15-13-14-16 and 17-18, not in issue order. All
  four side seams scored a difference of 0.9 to 7.4 with a likeness of 0.90 or more; the wrong pairs were at 24 or more.
- **Accidents:** 258 other variants, 66,306 pairings: 5 passed the same test. Four of those were versions of one cover.
- **Found while building:** those are one picture, not two. #17-18 sit above #13-14, and both seams run on without a break.
- Not tried yet: covers with white borders, logos over the edge, other artists.

## 1. Which covers, and which belong together

`connecting.py`, pure functions over the library index's variant rows (nothing new is read from disk):

- `clues(label)` gives the artist words, style, number of parts and place (A-Z, or left/middle/right), or None when the
  label has none of the words. Already-joined covers are shown as finished pictures by themselves, never as pieces.
- `sets(rows)` groups covers that share an artist's surname and are dated within two years of each other, in any
  series. With no artist named, only covers of the same series are grouped.
- Style (regular, virgin, sketch, black and white, foil) splits a set. A regular cover never joins a virgin one.

A set is only a list of covers worth comparing. The edges decide what joins, so one set can give several pictures, as
Fenoglio's does.

## 2. Joining

In the browser, `static/js/connecting.js`: pure functions over pixel arrays, tested with Node. The browser can read any
cover format without Pillow, so the app still needs no extra packages.

- Each cover is drawn 600 px tall, and its four edges are kept as strips of 3 px.
- Two edges are compared at every trim of 0-2 px a side and a slip of up to 4 px along the edge.
- They join when the average colour difference is 14 or less (of 255) **and** the pattern along them agrees (0.8 or
  more). An edge with almost no detail, such as plain black or a white border, never joins by itself.
- If two covers match both ways round, they are versions of the same cover, not neighbours. They aren't joined.
- The best seams are taken first. Each edge is used once, and a join that would put two covers in one place is refused.
- A clue such as "Part B" or "Left" settles a tie, and places a cover whose edges are too plain to judge. It never
  overrules a clear match.

Covers left over are listed under the picture as loose pieces.

## 3. The page

`#/connecting`, reached from Variants ("See the pictures"), next to Extra covers.

- One card per set: artist, series and issues, then each joined picture as wide as the page allows, with loose pieces
  below. Sets are worked out as they come into view.
- "4 of 5 pieces" when the names say how many there are.
- Click a picture: the whole of it on the screen with a zoom button, or for a single row, full height, scrolling sideways, with the issue numbers under the pieces. Click a piece: its series page.
- **Arrange:** drag a piece to another place or to the loose pieces, or use the arrow keys. All the set's covers that
  aren't in a saved picture can be added. A cover saved by itself is kept apart: the app won't join it to another. **Save** keeps it. **Let the
  app work it out** forgets the saved arrangement.
- **Save picture:** downloads the joined image as a JPEG, at the smallest piece's height, scaled down if the browser
  can't hold it. Nothing is added to the library.
- On an issue's variants page, a connecting cover gets "Part of a bigger picture", opening its set.

## 4. What is kept

Only arrangements saved by hand; the app's own are worked out afresh, so new covers join by themselves.

`connecting_pictures (id, pieces, at)`: pieces are JSON `{comic_id, issue_id, annual, label, col, row}`. A piece
is known by its issue and label, not its path, so renaming and moving files doesn't lose it. A piece no longer in the
library leaves a gap. Pieces in a saved picture aren't joined again automatically.

Routes: `GET /api/connecting` (sets, covers, saved pictures), `POST /api/connecting/save`, `POST /api/connecting/forget`.

## 5. Errors

- A cover that can't be read shows its name in place of the picture, and the rest still join.
- Nothing found: "No connecting covers yet", with what the app looks for.
- A saved arrangement with two pieces in one place, or a cover not in the library, is refused with a message.

## 6. Tests

- Names: the hub names in a fixture (names only), with artist, style, parts and place for a chosen 40, and the variant
  names already in the tests.
- Joining: pictures made in the test and cut into rows, columns and grids; shuffled; with a slip, a trimmed edge, plain
  edges, two versions of one cover, and an unrelated cover mixed in.
- Routes and the migration. A cover file is never written to.
- By hand, in a dev copy: Frank's six Lower Decks covers must give one picture: 17-18 above 15-13-14-16.

No comic art goes into the public repo.

## Missing pieces (built 2026-12-27)

"Find missing pieces" searches every source that is on for the artist's surname and the word the set's names use
("fenoglio connecting"), so one search finds covers in every series. Each result is put with its issue by series name,
number and year. Covers already held, other styles, joined pictures and whole comics are left out, and the best release
of each cover is offered. They download and file like any variant. Pieces of issues that aren't in the library are listed
with Add series: nothing is added by itself. A connecting cover with nothing to join is on the page too, so its others can
be searched for.

## The first idea for missing pieces

A button that searches for the pieces a set lacks. It waits until joining has proved itself on more sets. Open question
for then: what to do with a piece belonging to a series Frank doesn't have.
