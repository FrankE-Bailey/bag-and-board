import test from "node:test";
import assert from "node:assert/strict";
import {rest, wanted} from "../../static/js/cards.js";

test("the space left for the cards still to come keeps the scrollbar honest", () => {
  // 7 across, 70 drawn in 10 rows over 3600 px: the other 700 take 100 rows of 360
  assert.equal(rest({left: 700, across: 7, drawn: 70, tall: 3600}), 36000);
  assert.equal(rest({left: 1, across: 7, drawn: 70, tall: 3600}), 360);
  assert.equal(rest({left: 0, across: 7, drawn: 70, tall: 3600}), 0);
});
test("before anything can be measured it guesses", () => {
  assert.ok(rest({left: 100, across: 0, drawn: 0, tall: 0}) > 0);
});
test("a jump down the page is made up in one go, in whole rows", () => {
  assert.equal(wanted({far: 36000, across: 7, drawn: 70, tall: 3600}), 700);
  assert.equal(wanted({far: 10, across: 7, drawn: 70, tall: 3600}), 60);
  assert.equal(wanted({far: 2000, across: 1, drawn: 0, tall: 0}), 60);
});
