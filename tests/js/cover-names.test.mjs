import test from "node:test";
import assert from "node:assert/strict";
import {coverNamesLine} from "../../static/js/cover-names.js";

test("coverNamesLine", () => {
  const s = {path: "X:\\\\g.db", there: true, running: false, error: null, names: 12345, matched: 1200, looked: 1400};
  assert.equal(coverNamesLine(s), "12,345 cover names for 1,200 of 1,400 series.");
  assert.equal(coverNamesLine({...s, running: true, done: 3, total: 1400}), "Reading: 3 of 1,400 series so far.");
  assert.ok(coverNamesLine({...s, there: false}).includes("isn't at that path"));
  assert.ok(coverNamesLine({...s, names: 0}).includes("in the background"));
  assert.equal(coverNamesLine({...s, error: "no"}), "no");
  assert.equal(coverNamesLine({path: "", names: 0}), "");
});
