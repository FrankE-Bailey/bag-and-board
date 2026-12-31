import test from "node:test";
import assert from "node:assert/strict";
import {keyText, pick, tally} from "../../static/js/keys-model.js";

test("what makes an issue a key", () => {
  assert.equal(keyText(["Mystique"]), "First appearance: Mystique");
  assert.equal(keyText(["Dream", "Beast (introduction in furry form)"]), "First appearances: Dream, Beast (introduction in furry form)");
  assert.equal(keyText(["A", "B", "C", "D", "E", "F"], 4), "First appearances: A, B, C, D and 2 more");
  assert.equal(keyText(["A", "B", "C", "D", "E"], 4), "First appearances: A, B, C, D and 1 more");
});

const K = [{series: "Saga", number: "1", date: "2012-03-01", have: true}, {series: "Chew", number: "2", date: "2009-07-01", have: false}, {series: "Chew", number: "1", date: null, have: true}];

test("the ones you have, the ones you don't, or all, in the order asked for", () => {
  assert.deepEqual(pick(K, "have", "known").map((k) => k.series + k.number), ["Saga1", "Chew1"]);
  assert.deepEqual(pick(K, "missing", "known").map((k) => k.series + k.number), ["Chew2"]);
  assert.deepEqual(pick(K, "all", "series").map((k) => k.series + k.number), ["Chew1", "Chew2", "Saga1"]);
  assert.deepEqual(pick(K, "all", "old").map((k) => k.series + k.number), ["Chew2", "Saga1", "Chew1"]);
  assert.equal(tally(K), "2 of 3 in your library");
});
