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
