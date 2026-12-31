import test from "node:test";
import assert from "node:assert/strict";
import {roleText, broughtText, foundText, rolesIn, itemLabel, countsText, summaryText, wantResult, followed, dateText, orderText} from "../../static/js/lists-model.js";

test("an item's label", () => {
  assert.equal(itemLabel({series: "Saga", number: "3"}), "Saga #3");
  assert.equal(itemLabel({series: null, number: null}), "No details yet");
  assert.equal(itemLabel({series: "Saga", number: null}), "Saga #?");
});

test("counts by group, in order, leaving out empty groups", () => {
  assert.equal(countsText([{group: "missing"}, {group: "have"}, {group: "have"}, {group: "wanted"}]),
               "Have 2 · Wanted 1 · Not in catalogue 1");
  assert.equal(countsText([]), "Empty");
});

test("a list's one-line summary", () => {
  assert.equal(summaryText({count: 5, have: 2, arc_id: null}), "5 issues · 2 in the library");
  assert.equal(summaryText({count: 1, have: 1, arc_id: "55"}), "Story arc · 1 issue · 1 in the library");
  assert.equal(summaryText({count: 0, have: 0, franchise_id: "batman"}), "Franchise · 0 issues · 0 in the library");
});

test("lists that follow something else aren't edited by hand", () => {
  assert.deepEqual([{arc_id: "55"}, {franchise_id: "batman"}, {arc_id: null, franchise_id: null}].map(followed), [true, true, false]);
});

test("a list's order, in words", () => {
  assert.equal(orderText({arc_id: "55"}), "ComicVine's reading order, refreshed monthly");
  assert.equal(orderText({franchise_id: "batman"}), "every issue by cover date, new ones added by themselves");
  assert.equal(orderText({}), "your order");
});

test("a cover date, unless there isn't a real one", () => {
  assert.deepEqual(["2012-03-01", "0000-00-00", "", null].map(dateText), ["2012-03-01", "", "", ""]);
});

test("what Want missing did, in words", () => {
  assert.equal(wantResult({wanted: 3, added: ["Beta"], no_details: 1, failed: []}),
               "Wanted 3 issues; added Beta; 1 issue has no details yet (Get details first)");
  assert.equal(wantResult({wanted: 0, added: [], no_details: 0, failed: ["Gamma: busy"]}),
               "Nothing new to want; couldn't add Gamma: busy");
});

test("a reading order from elsewhere: its roles, where it's from, and what came of bringing it in", () => {
  assert.deepEqual(["core", "tie-in", "prologue", "epilogue", null, "x"].map(roleText), ["Core", "Tie-in", "Prologue", "Epilogue", "", ""]);
  assert.equal(orderText({source: {by: "Metron"}}), "the reading order from Metron");
  assert.equal(broughtText({count: 40, here: 12, repeats: 0}), "40 issues; 12 are in your catalogue.");
  assert.equal(broughtText({count: 1, here: 1, repeats: 2}), "1 issue; it's in your catalogue. 2 repeats were left out.");
  assert.equal(broughtText({count: 3, here: 0, repeats: 1}), "3 issues; none are in your catalogue yet. 1 repeat was left out.");
});

test("one of Metron's lists, in a line", () => {
  assert.equal(foundText({kind: "Event", from: "Comic Book Herald", rating: 4.5}), "Event · from Comic Book Herald · rated 4.5 of 5");
  assert.equal(foundText({kind: "", from: null, rating: null}), "");
});

test("the roles a list uses, in reading order", () => {
  const items = [{role: "core"}, {role: "tie-in"}, {role: null}];
  assert.deepEqual(rolesIn(items), ["core", "tie-in"]);
});
