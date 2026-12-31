import test from "node:test";
import assert from "node:assert/strict";
import {canSwap, couldHold, getLine, goLine, picked, wantFrom} from "../../static/js/swap-model.js";

const have = {comic_id: "T", issue_id: "t1", key: "k", name: "Saga", number: "1", format: "trade"};
const B = (id, nums, o = {}) => ({id, name: "Saga", number: String(id), title: "", pages: 160, year: 2012, have: null, issues: nums.map((n) => "i" + n), ...o});
const I = (n, had = true) => ({issue_id: "i" + n, number: String(n), status: had ? "Have (digital)" : "Wanted", annual: false});

test("when there's something to offer", () => {
  assert.equal(canSwap({books: [], collects: []}, [I(1)]), "");
  assert.equal(canSwap({books: [B(1, [1])], collects: []}, [I(1)]), "trades");
  assert.equal(canSwap({books: [B(1, [2])], collects: []}, [I(1), I(2, false)]), "");  // nothing held is in one
  assert.equal(canSwap({books: [B(1, [1], {pages: 52})], collects: []}, [I(1)]), "");  // a magazine
  assert.equal(canSwap({books: [], collects: [{comic_id: "A", numbers: ["1"], have: 0}]}, [I(1)]), "issues");
  assert.equal(canSwap({books: [], collects: [{comic_id: "A", numbers: ["1"], have: 0}]}, [I(1, false)]), "");  // no trade here
});

test("books to get for the issues no trade here holds", () => {
  const books = [B(1, [1, 2], {have}), B(2, [2, 3, 4]), B(3, [3]), B(4, [9])];
  assert.deepEqual(couldHold(books, [I(1), I(2), I(3), I(4), I(9, false)]).map((b) => [b.id, b.fills]), [[2, ["3", "4"]]]);
});

test("what goes", () => {
  const f = (k, bytes) => ({key: k, bytes});
  const plan = {way: "trades", books: [{id: 1, problem: null, files: [f("a", 10), f("b", 5)]}, {id: 2, problem: "damaged", files: [f("c", 1)]}, {id: 3, problem: null, files: [f("d", 2)]}]};
  assert.deepEqual(picked(plan, new Set([1, 2])), {keys: ["a", "b"], bytes: 15});
  assert.equal(goLine({keys: ["a", "b"]}), "Send 2 files to the Recycle Bin");
  assert.equal(goLine({keys: ["a"]}), "Send 1 file to the Recycle Bin");
});

test("the missing issues, by series, and the ones whose series isn't here", () => {
  const x = (name, number, comic_id, here = false) => ({name, number, comic_id, issue_id: comic_id && comic_id + number, annual: number === "2", here});
  assert.deepEqual(wantFrom([x("Saga", "1", "A"), x("Saga", "2", "A"), x("Saga", "3", "A", true), x("Special", "1", null), x("Special", "2", null)]),
    {want: [{comic_id: "A", name: "Saga", issues: [{issue_id: "A1", annual: false}, {issue_id: "A2", annual: true}], numbers: ["1", "2"]}], add: [{name: "Special", numbers: ["1", "2"]}]});
});

test("how a search for what's missing is going", () => {
  const j = (state, ...x) => ({state, issues: x.map(([number, best]) => ({issue: {number}, results: best ? [{best: true}] : []}))});
  assert.equal(getLine("Saga", ["3", "4"], j("queued")), "Saga #3–4: waiting its turn to be searched for");
  assert.equal(getLine("Saga", ["3", "4"], j("running")), "Saga #3–4: searching…");
  assert.equal(getLine("Saga", ["3", "4"], j("done", ["3", true], ["4", true])), "Saga #3–4: found, and sent to the queue");
  assert.equal(getLine("Saga", ["3", "4"], j("done", ["3", true], ["4", false])), "Saga #3: found, and sent to the queue. #4: not found; still Wanted");
  assert.equal(getLine("Saga", ["3"], j("done", ["3", false])), "Saga #3: not found; still Wanted");
  assert.equal(getLine("Saga", ["3"], {state: "error", error: "no source", issues: []}), "Saga #3: no source");
});
