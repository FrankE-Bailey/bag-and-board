import test from "node:test";
import assert from "node:assert/strict";
import {bookName, ranges, held, fill, collectsLine} from "../../static/js/collected-model.js";

const I = (n, status = "Wanted") => ({issue_id: "i" + n, number: String(n), status, annual: false});
const B = (id, nums, o = {}) => ({id, name: "Saga", number: String(id), title: "", pages: 160, year: 2012, have: null, issues: nums.map((n) => "i" + n), ...o});

test("what a book is called", () => {
  assert.equal(bookName({name: "Lucifer", number: "8", title: "The Wolf Beneath the Tree"}), "Lucifer Vol. 8: The Wolf Beneath the Tree");
  assert.equal(bookName({name: "Superman: 3-2-1 Action!", number: "", title: ""}), "Superman: 3-2-1 Action!");
  assert.equal(bookName({name: "Batman: Year One", number: "1", title: "Batman: Year One"}), "Batman: Year One Vol. 1");
});

test("numbers in a line", () => {
  assert.equal(ranges(["1", "2", "3", "7", "9", "10"]), "#1–3, #7, #9–10");
  assert.equal(ranges(["1", "1.5", "2", "½"]), "#1, #1.5, #2, #½");
  assert.equal(ranges([]), "");
});

test("a missing issue that's inside a book on the shelf", () => {
  const have = {comic_id: "T", issue_id: "t1", key: "k", name: "Green Arrow", number: "1", format: "trade"};
  const issues = [I(1, "Have (digital)"), I(2), {...I(3), annual: true}];
  assert.deepEqual([...held([B(1, [1, 2, 3], {have, name: "Green Arrow"}), B(2, [2])], issues)], [["i2", {...have, text: "Green Arrow Vol. 1"}]]);
  assert.equal([...held([B(1, [2], {have: {...have, format: "issues", name: "The Walking Dead", number: "63"}})], issues)][0][1].text, "The Walking Dead #63");
});

test("the fewest books that fill the gaps", () => {
  const issues = [I(1, "Have (scan)"), I(2), I(3), I(4), I(5, "Not out yet"), I(6)];
  const got = fill([B(1, [1, 2]), B(2, [2, 3, 4], {year: 2014}), B(3, [4]), B(4, [1]), B(5, [6], {pages: 52}), B(6, [2, 3, 4], {pages: 900})], issues);
  assert.deepEqual(got.books.map((b) => [b.id, b.fills]), [[2, ["2", "3", "4"]]]);  // the thinner of two that hold the same
  assert.deepEqual(got.others.map((b) => b.id), [6, 1, 3]);
  assert.deepEqual([got.missing, got.filled], [4, 3]);  // a magazine that reprints one isn't a book
});

test("what's in a book here already isn't a gap", () => {
  const have = {comic_id: "T", issue_id: "t1", key: "k", name: "Saga", number: "1", format: "trade"};
  const got = fill([B(1, [2, 3], {have}), B(2, [2, 3, 4])], [I(2), I(3), I(4)]);
  assert.deepEqual([got.missing, got.books.map((b) => b.fills)], [1, [["4"]]]);
  assert.deepEqual(fill([], [I(1)]), {missing: 1, filled: 0, books: [], others: []});
});

test("a new edition stands for the older one of the same book", () => {
  const got = fill([B(1, [2], {number: "1", year: 2011}), B(9, [2], {number: "1", year: 2017})], [I(2)]);
  assert.deepEqual([got.books.map((b) => b.id), got.others], [[9], []]);
});

test("what a trade collects", () => {
  assert.equal(collectsLine({name: "Saga", year: "2012", numbers: ["1", "2", "3"], have: 3}), "#1–3 · you have them all");
  assert.equal(collectsLine({name: "Saga", year: "2012", numbers: ["1", "2", "3"], have: 0}), "#1–3 · you have none");
  assert.equal(collectsLine({name: "Saga", year: "2012", numbers: ["1", "2", "3"], have: 1}), "#1–3 · you have 1 of 3");
});
