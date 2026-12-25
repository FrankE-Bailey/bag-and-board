import test from "node:test";
import assert from "node:assert/strict";
import {describeBatch, undoLines} from "../../static/js/filing.js";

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

test("filing history names import batches by their title", async () => {
  const {describeBatch} = await import("../../static/js/filing.js");
  assert.match(describeBatch({kind: "import", title: "Imported Concrete (1987)", entries: [{}]}), /^Imported Concrete/);
});

test("how long fetching ComicVine's details will take, in words", async () => {
  const {estimateText} = await import("../../static/js/filing.js");
  assert.equal(estimateText(0), "nothing to do");
  assert.equal(estimateText(0.6), "about 40 min");
  assert.equal(estimateText(0.01), "about 1 min");
  assert.equal(estimateText(6.2), "about 6 h");
  assert.equal(estimateText(70), "about 3 days");
});

test("filing history says what each entry did", async () => {
  const {opLabel} = await import("../../static/js/filing.js");
  assert.equal(opLabel("move"), "moved");
  assert.equal(opLabel("recycle"), "to the Recycle Bin");
  assert.equal(opLabel("odd"), "odd");
});

test("entryText for copies and imports", async () => {
  const {entryText, opLabel} = await import("../../static/js/filing.js");
  assert.equal(entryText({op: "copy", src: "D:\\a.cbz", dst: "Q:\\b.cbz"}), "D:\\a.cbz  →  Q:\\b.cbz");
  assert.equal(entryText({op: "import", src: JSON.stringify({comic_id: "7", folder: "Q:\\Saga"})}), "Q:\\Saga (ComicVine 7)");
  assert.equal(entryText({op: "recycle", src: "D:\\a.cbz"}), "D:\\a.cbz");
  assert.equal(opLabel("import"), "added series");
});
