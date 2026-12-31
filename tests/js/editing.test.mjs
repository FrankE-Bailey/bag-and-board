import test from "node:test";
import assert from "node:assert/strict";
import {issueKey, pickRange, describeEdit} from "../../static/js/editing.js";

test("issueKey tells an issue from the annual with the same id", () => {
  assert.equal(issueKey({issue_id: "123", annual: false}), "123|0");
  assert.equal(issueKey({issue_id: "123", annual: true}), "123|1");
});

test("pickRange: a click toggles one, a shift-click takes the range from the last click", () => {
  const order = ["a", "b", "c", "d", "e"];
  let p = pickRange(order, new Set(), null, "b", false);
  assert.deepEqual([...p], ["b"]);
  p = pickRange(order, p, "b", "b", false);
  assert.deepEqual([...p], []);
  p = pickRange(order, new Set(["b"]), "b", "d", true);
  assert.deepEqual([...p].sort(), ["b", "c", "d"]);
  p = pickRange(order, new Set(["d"]), "d", "a", true);  // backwards
  assert.deepEqual([...p].sort(), ["a", "b", "c", "d"]);
  p = pickRange(order, new Set(), null, "c", true);  // shift with nothing clicked yet: just that one
  assert.deepEqual([...p], ["c"]);
});

test("describeEdit says what a history entry changed", () => {
  assert.equal(describeEdit({kind: "issue", label: "Batman #12", field: "status", old: "Skipped", new: "Wanted"}),
               "Batman #12: Skipped → Wanted");
  assert.equal(describeEdit({kind: "series", label: "Batman", field: "name", old: "Batman", new: "Batman (1940)"}),
               "name: Batman → Batman (1940)");
  assert.equal(describeEdit({kind: "series", label: "X", field: "year", old: null, new: "1940"}), "start year: none → 1940");
  assert.equal(describeEdit({kind: "series", label: "X", field: "status", old: "Active", new: "Paused"}), "paused");
  assert.equal(describeEdit({kind: "series", label: "X", field: "status", old: "Paused", new: "Active"}), "resumed");
  assert.equal(describeEdit({kind: "series", label: "X", field: "skip_annuals", old: 0, new: 1}), "skipping annuals");
  assert.equal(describeEdit({kind: "series", label: "X", field: "language", old: null, new: "French"}), "language: same as Settings → French");
});

test("describeEdit for franchises", () => {
  assert.equal(describeEdit({kind: "franchise", name: "Batman", old: null, new: "added"}), "added to Batman");
  assert.equal(describeEdit({kind: "franchise", name: "Star Trek", old: "auto", new: "removed"}), "taken out of Star Trek");
  assert.equal(describeEdit({kind: "franchise_new", name: "Moomin"}), "new franchise: Moomin");
});

test("describeEdit for a franchise itself", () => {
  const c = (field, old, value, more) => describeEdit({kind: "franchise_edit", name: "Star Trek", field, old, new: value, ...more});
  assert.equal(c("given_name", null, "Trek", {new_name: "Trek"}), "renamed to Trek");
  assert.equal(c("given_name", "Trek", null, {new_name: "Star Trek"}), "renamed to Star Trek");
  assert.equal(c("switched", null, 0), "switched off");
  assert.equal(c("words", "[]", '["Moomin", "Snufkin"]'), "title words: none → Moomin, Snufkin");
});
