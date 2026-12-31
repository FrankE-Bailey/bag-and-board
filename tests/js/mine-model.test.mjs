import test from "node:test";
import assert from "node:assert/strict";
import {starsText, nextStars, splitTags, RULES, freshRule, filled, rulesText} from "../../static/js/mine-model.js";

test("stars: in words, and a second press takes them off", () => {
  assert.deepEqual([null, 1, 4].map(starsText), ["Not rated", "1 star", "4 stars"]);
  assert.deepEqual([nextStars(null, 3), nextStars(4, 3), nextStars(3, 3)], [3, 3, null]);
});

test("tags are typed with commas between", () => {
  assert.deepEqual(splitTags(" space, , lent to Bob,"), ["space", "lent to Bob"]);
});

test("a rule starts with something sensible, and words must be typed", () => {
  assert.deepEqual(Object.keys(RULES).map(freshRule).filter((r) => r.v === "").map((r) => r.f), ["tag", "series", "publisher", "who"]);
  assert.deepEqual([freshRule("read"), freshRule("stars"), freshRule("key")], [{f: "read", v: "unread"}, {f: "stars", v: 4}, {f: "key", v: true}]);
  assert.deepEqual([[], [{f: "tag", v: " "}], [{f: "stars", v: NaN}], [{f: "key", v: true}, {f: "tag", v: "x"}]].map(filled), [false, false, false, true]);
});

test("a smart list's rules, in words", () => {
  assert.equal(rulesText({rules: [{f: "have", v: "have"}, {f: "read", v: "unread"}, {f: "stars", v: 4}, {f: "key", v: true, no: true}], any: false, order: "series"}),
               "have it, unread, my stars at least 4, not is a key issue; by series");
  assert.equal(rulesText({rules: [{f: "tag", v: "space"}, {f: "who", v: "Moore"}], any: true, order: "date"}), "tagged space, or creator, character, team or arc Moore; oldest first");
});
