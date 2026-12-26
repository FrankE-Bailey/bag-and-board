import test from "node:test";
import assert from "node:assert/strict";
import {itemLabel, countsText, summaryText, wantResult} from "../../static/js/lists-model.js";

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
});

test("what Want missing did, in words", () => {
  assert.equal(wantResult({wanted: 3, added: ["Beta"], no_details: 1, failed: []}),
               "Wanted 3 issues; added Beta; 1 issue has no details yet (Get details first)");
  assert.equal(wantResult({wanted: 0, added: [], no_details: 0, failed: ["Gamma: busy"]}),
               "Nothing new to want; couldn't add Gamma: busy");
});
