import test from "node:test";
import assert from "node:assert/strict";
import {missingPictures} from "../../static/js/cover-pictures.js";

test("the ones tied to a listed cover come first, the rest say they may be one you have", () => {
  const got = missingPictures([{n: 0, name: "Variant Cover", called: null}, {n: 1, name: "Cover B", called: "Cover B Hack"}, {n: 2, name: "", called: null}], true);
  assert.deepEqual(got.map((p) => [p.n, p.title, p.sub]), [[1, "Cover B Hack", "Not in your library"],
    [0, "Variant Cover", "May be one you have"], [2, "Variant cover", "May be one you have"]]);
});

test("with no variants of the issue in the library, none can be one you have", () => {
  assert.equal(missingPictures([{n: 0, name: "Variant Cover", called: null}], false)[0].sub, "Not in your library");
});

test("a guess is said to be one, and a cover you have is told by its picture", () => {
  const list = [{n: 0, name: "Variant Cover", called: null, guess: "Cover B Laura Braga", have: false}, {n: 1, name: "Variant Cover", called: null, guess: "Cover C Joe Q", have: true},
    {n: 2, name: "Variant Cover", called: null}, {n: 3, name: "Variant Cover", called: null}];
  assert.deepEqual(missingPictures(list, true, {2: {name: "Extra Cover 2", how: "same"}, 3: {name: "Artgerm", how: "art"}}).map((p) => [p.n, p.title, p.sub]),
    [[0, "Probably Cover B Laura Braga", "Not in your library"], [1, "Probably Cover C Joe Q", "Looks like one you have by name"],
      [3, "Variant Cover", "The same art as your Artgerm, in another version"]]);
});
