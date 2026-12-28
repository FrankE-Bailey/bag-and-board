import test from "node:test";
import assert from "node:assert/strict";
import {checkLine, wrongLine, noSearch} from "../../static/js/damaged-model.js";

test("how far the check is", () => {
  const s = {running: false, checked: 0, total: 27281, bytes_left: 1.1e12, now: null};
  assert.match(checkLine(s), /^Not started/);
  assert.equal(checkLine({...s, checked: 1200}), "Paused: 1,200 of 27,281 comics checked.");
  assert.equal(checkLine({...s, running: true, checked: 1200, now: "X 001.cbz"}), "1,200 of 27,281 comics checked, about 15 hours left · now X 001.cbz.");
  assert.match(checkLine({...s, running: true, checked: 27000, bytes_left: 1e9}), /under an hour left/);
  assert.match(checkLine({...s, running: true, checked: 27281}), /^All 27,281 comics are checked\. New and changed/);
  assert.match(checkLine({...s, total: 0}), /no comics/);
  assert.match(checkLine({...s, running: true, checked: 27279, untested: 2}), /^All 27,281 comics are checked, but 2 couldn't be read\. New/);
});

test("what's wrong, and why there may be no search", () => {
  assert.equal(wrongLine("page 2 of 4 is bad"), "Page 2 of 4 is bad.");
  const f = {findable: false, issue_id: "1", number: "1", variant: null, spare: false};
  assert.equal(noSearch({...f, findable: true}), "");
  assert.match(noSearch({...f, issue_id: null}), /isn't matched/);
  assert.match(noSearch({...f, variant: "B"}), /variant cover/);
  assert.match(noSearch({...f, spare: true}), /another copy/);
});
