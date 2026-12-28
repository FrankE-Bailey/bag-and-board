import test from "node:test";
import assert from "node:assert/strict";
import {coversLine, lookingLine, picks, savedLine} from "../../static/js/extra-covers.js";
import {parse, href} from "../../static/js/route.js";

test("extra covers wording", () => {
  assert.equal(coversLine({covers: 3}), "says it has 3 covers");
  assert.equal(coversLine({covers: 0}), "says it has more than one cover");
  assert.equal(coversLine({covers: null, inside: 1}), "one page is named as another cover");
  assert.equal(coversLine({covers: null, inside: 3}), "3 pages are named as another cover");
  assert.equal(coversLine({covers: null, inside: 0}), "");
  assert.equal(lookingLine({checked: 1200, total: 25000}), "Still looking inside your comics: 1,200 of 25,000 so far. More may turn up here.");
  assert.equal(lookingLine({checked: 5, total: 5}) + lookingLine(null), "");
  assert.equal(savedLine({saved: 1, skipped: []}), "Saved 1 cover.");
  assert.equal(savedLine({saved: 2, skipped: ["Kubert Variant is already there as x.cbz"]}), "Saved 2 covers. Kubert Variant is already there as x.cbz.");
  assert.equal(savedLine({saved: 0, skipped: []}), "Nothing saved.");
});

test("ticked pages go in page order", () => {
  assert.deepEqual(picks(new Map([[4, " Lee "], [1, ""], [2, undefined]])), [{n: 1, name: ""}, {n: 2, name: ""}, {n: 4, name: "Lee"}]);
});

test("the page has its own address", () => {
  assert.deepEqual(parse(href("extra-covers")), {view: "extra-covers", params: {}});
  assert.deepEqual(parse(href("extra-covers", {key: "q:\\x & y\\a #1 (50%).cbz"})), {view: "extra-covers", params: {key: "q:\\x & y\\a #1 (50%).cbz"}});
});
