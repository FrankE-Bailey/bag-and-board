import test from "node:test";
import assert from "node:assert/strict";
import {coversLine, picks, savedLine} from "../../static/js/extra-covers.js";
import {parse, href} from "../../static/js/route.js";

test("extra covers wording", () => {
  assert.equal(coversLine({covers: 3}), "says it has 3 covers");
  assert.equal(coversLine({covers: 0}), "says it has more than one cover");
  assert.equal(savedLine({saved: 1, skipped: []}), "Saved 1 cover.");
  assert.equal(savedLine({saved: 2, skipped: ["Kubert Variant is already there as x.cbz"]}), "Saved 2 covers. Kubert Variant is already there as x.cbz.");
  assert.equal(savedLine({saved: 0, skipped: []}), "Nothing saved.");
});

test("ticked pages go in page order", () => {
  assert.deepEqual(picks(new Map([[4, " Lee "], [1, ""], [2, undefined]])), [{n: 1, name: ""}, {n: 2, name: ""}, {n: 4, name: "Lee"}]);
});

test("the page has its own address", () => {
  assert.deepEqual(parse(href("extra-covers")), {view: "extra-covers", params: {}});
});
