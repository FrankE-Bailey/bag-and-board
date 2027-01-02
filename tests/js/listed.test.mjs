import test from "node:test";
import assert from "node:assert/strict";
import {listedBy, listState} from "../../static/js/lists-model.js";

const on = listedBy([
  [{issue_id: "1", comic_id: "A", group: "have"}, {issue_id: "2", comic_id: "A", group: "wanted"}],
  [{issue_id: "1", comic_id: "A", group: "have"}, {issue_id: "9", comic_id: null, group: "missing"}, {issue_id: "5", comic_id: "B", group: "have"}]]);

test("each issue counts once, however many lists it's on", () => {
  assert.equal(listState(on, "A", 3).on, 1);
  assert.equal(listState(on, "A", 3).state, "some");
});
test("all of them on a list, none, and a series with nothing listed", () => {
  assert.equal(listState(on, "B", 1).state, "all");
  assert.equal(listState(on, "C", 4).state, "none");
  assert.equal(listState(new Map(), "A", 4).state, "none");
});
test("it says so in words as well as in colour", () => {
  assert.equal(listState(on, "A", 3).says, "1 of your 3 issues is on a reading list");
  assert.equal(listState(on, "B", 1).says, "On a reading list");
  assert.equal(listState(on, "C", 4).says, "Not on a reading list");
});
