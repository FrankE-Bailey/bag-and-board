import test from "node:test";
import assert from "node:assert/strict";
import {POSITIONS, describeBatch, undoLines} from "../../static/js/filing.js";

test("POSITIONS follow the spec's switchover table", () => {
  assert.deepEqual(POSITIONS.map((p) => p.n), [1, 2, 3]);
  assert.deepEqual(POSITIONS.map((p) => p.title), ["Mylar files (start here)", "App files", "Mylar off"]);
  assert.equal(POSITIONS[0].who, "Mylar, via forceProcess and today's 10-minute fallback");
  assert.equal(POSITIONS[1].mylar, "Running, and told to recheck so it stays in step");
  assert.equal(POSITIONS[2].mylar, "Not contacted");
});

test("describeBatch", () => {
  const e = (n) => Array.from({length: n}, () => ({op: "move", src: "a", dst: "b"}));
  assert.equal(describeBatch({kind: "file", title: "Filed Batman #402", entries: e(3), undone_at: null}),
               "Filed Batman #402 · 3 changes");
  assert.equal(describeBatch({kind: "rename", title: "Renamed files", entries: e(1), undone_at: null}),
               "Renamed files · 1 change");
  assert.equal(describeBatch({kind: "duplicate", title: "Kept x.cbz", entries: e(2), undone_at: 5}),
               "Kept x.cbz · 2 changes · undone");
  assert.equal(describeBatch({kind: "variant", title: "Moved y.cbz to Variants", entries: [], undone_at: null}),
               "Moved y.cbz to Variants · nothing changed");
});

test("undoLines", () => {
  assert.deepEqual(undoLines([]), ["Undone."]);
  assert.deepEqual(undoLines(["Restore q:\\a.cbr from the Recycle Bin", "q:\\b.cbz has changed since; left as it is"]),
                   ["Undone, except:", "Restore q:\\a.cbr from the Recycle Bin", "q:\\b.cbz has changed since; left as it is"]);
});

test("queue wording never names Mylar once it's switched off", async () => {
  const {handOff, switchoverDone} = await import("../../static/js/filing.js");
  assert.equal(handOff(true), "filing…");
  assert.equal(handOff(false), "handing to Mylar…");
  assert.equal(switchoverDone(3, true), "Bag & Board runs on its own: it searches, downloads, files and adds series itself.");
  assert.equal(switchoverDone(3, false), null);  // positions 1 and 2 still open: show the table
  assert.equal(switchoverDone(2, true), null);
  assert.doesNotMatch(switchoverDone(3, true), /Mylar/);
});

test("filing history names convert, tag and import batches by their title", async () => {
  const {describeBatch} = await import("../../static/js/filing.js");
  assert.match(describeBatch({kind: "convert", title: "Converted 2 files in X", entries: [{}, {}]}), /^Converted 2 files in X · 2 changes/);
  assert.match(describeBatch({kind: "import", title: "Imported Concrete (1987)", entries: [{}]}), /^Imported Concrete/);
});

test("how long tagging the library will take, in words", async () => {
  const {estimateText} = await import("../../static/js/filing.js");
  assert.equal(estimateText(0), "nothing to do");
  assert.equal(estimateText(0.6), "about 40 min");
  assert.equal(estimateText(0.01), "about 1 min");
  assert.equal(estimateText(6.2), "about 6 h");
  assert.equal(estimateText(70), "about 3 days");
});

test("filing history says what convert and tag entries did", async () => {
  const {opLabel} = await import("../../static/js/filing.js");
  assert.equal(opLabel("created"), "made");
  assert.equal(opLabel("retag"), "wrote ComicInfo.xml into");
  assert.equal(opLabel("move"), "moved");
  assert.equal(opLabel("odd"), "odd");
});
