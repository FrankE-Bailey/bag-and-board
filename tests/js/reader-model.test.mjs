import test from "node:test";
import assert from "node:assert/strict";
import {visible, step, progressText, nextFit, swipe, FITS, readLabel, continueIssue} from "../../static/js/reader-model.js";

test("one page at a time", () => {
  assert.deepEqual(visible(0, 10, false), [0]);
  assert.equal(step(0, 10, false, 1), 1);
  assert.equal(step(9, 10, false, 1), 10);  // past the last: the end panel
  assert.equal(step(10, 10, false, -1), 9);
  assert.equal(step(0, 10, false, -1), 0);
});

test("spreads keep the cover alone, then pairs", () => {
  assert.deepEqual(visible(0, 10, true), [0]);
  assert.deepEqual(visible(1, 10, true), [1, 2]);
  assert.deepEqual(visible(2, 10, true), [1, 2]);
  assert.deepEqual(visible(9, 10, true), [9]);
  assert.equal(step(0, 10, true, 1), 1);
  assert.equal(step(2, 10, true, 1), 3);
  assert.equal(step(9, 10, true, 1), 10);
  assert.equal(step(3, 10, true, -1), 1);
  assert.equal(step(1, 10, true, -1), 0);
  assert.equal(step(10, 10, true, -1), 9);
});

test("progress words", () => {
  assert.equal(progressText(0, 24, false), "1 / 24");
  assert.equal(progressText(1, 24, true), "2–3 / 24");
  assert.equal(progressText(24, 24, false), "The end");
});

test("fit cycles and swipes", () => {
  assert.deepEqual(FITS, ["screen", "width", "height"]);
  assert.equal(nextFit("screen"), "width");
  assert.equal(nextFit("height"), "screen");
  assert.equal(nextFit("bogus"), "screen");
  assert.equal(swipe(-80, 10), 1);   // finger moved left: next page
  assert.equal(swipe(90, -20), -1);
  assert.equal(swipe(30, 5), 0);     // too short
  assert.equal(swipe(-80, 120), 0);  // mostly up or down: scrolling
});

test("the Read button's words", () => {
  assert.equal(readLabel(undefined), "Read");
  assert.equal(readLabel({page: 0, pages: 20, finished: false}), "Read");
  assert.equal(readLabel({page: 4, pages: 20, finished: false}), "Continue p. 5");
  assert.equal(readLabel({page: 19, pages: 20, finished: true}), "Read again");
  assert.equal(readLabel({page: 6, pages: 20, finished: true}), "Continue p. 7");  // reading it again
});

test("Continue reading: the issue you're in the middle of, else the first one not read", () => {
  const had = (id) => ({issue_id: id, annual: false, best: {key: "k" + id}});
  const issues = [had("1"), had("2"), had("3"), {issue_id: "4", annual: false, best: null}];
  assert.equal(continueIssue(issues, {}).issue_id, "1");
  assert.equal(continueIssue(issues, {"1:0": {page: 19, pages: 20, finished: true, updated: 5}}).issue_id, "2");
  assert.equal(continueIssue(issues, {"1:0": {page: 19, pages: 20, finished: true, updated: 5},
                                      "3:0": {page: 3, pages: 20, finished: false, updated: 9},
                                      "2:0": {page: 2, pages: 20, finished: false, updated: 7}}).issue_id, "3");
  const all = Object.fromEntries(["1", "2", "3"].map((id) => [id + ":0", {page: 19, pages: 20, finished: true}]));
  assert.equal(continueIssue(issues, all), null);
});
