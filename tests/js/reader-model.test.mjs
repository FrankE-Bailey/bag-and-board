import test from "node:test";
import assert from "node:assert/strict";
import {listToRead, nextOnList, visible, step, pansFirst, progressText, nextFit, swipe, FITS, readLabel, continueIssue, resetAsk, resetSaid, pairs, barTime, nextBarTime, barName, WAYS, wayOf, onward, zoomBy, pageAt, bright} from "../../static/js/reader-model.js";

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

test("a double page stands alone, and the pages before it pair up to meet it", () => {
  const shown = (pages, wide) => {
    const out = [];
    for (let n = 0; n < pages; n = step(n, pages, true, 1, wide)) out.push(visible(n, pages, true, wide));
    return out;
  };
  assert.deepEqual(shown(8, [3]), [[0], [1, 2], [3], [4, 5], [6, 7]]);
  assert.deepEqual(shown(8, [4]), [[0], [1], [2, 3], [4], [5, 6], [7]]);  // the odd one out isn't beside the spread
  assert.deepEqual(shown(7, [3, 4]), [[0], [1, 2], [3], [4], [5, 6]]);
  assert.deepEqual(shown(5, [0, 4]), [[0], [1], [2, 3], [4]]);  // a wraparound cover
  assert.deepEqual(shown(4, [1]), [[0], [1], [2, 3]]);
  for (const wide of [[], [3], [4], [3, 4], [1, 6]]) {  // back is the same way as forward, from either page of a pair
    const there = shown(9, wide), back = [];
    for (let n = 9; n > 0;) { n = step(n, 9, true, -1, wide); back.unshift(visible(n, 9, true, wide)); }
    assert.deepEqual(back, there);
    for (const v of there) for (const n of v) assert.deepEqual(visible(n, 9, true, wide), v);
  }
  assert.equal(progressText(3, 8, true, [3]), "4 / 8");
  assert.deepEqual(visible(3, 8, false, [3]), [3]);
});

test("a swipe moves about a page that's wider than the screen before it turns it", () => {
  assert.equal(pansFirst(1, 0, 800, 400), true);     // more of it to the right
  assert.equal(pansFirst(1, 400, 800, 400), false);  // at its right edge: turn
  assert.equal(pansFirst(1, 399.4, 800, 400), false);
  assert.equal(pansFirst(-1, 0, 800, 400), false);
  assert.equal(pansFirst(-1, 200, 800, 400), true);
  assert.equal(pansFirst(1, 0, 400, 400), false);    // it fits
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

test("resetting a series' reading says how many issues and that the files stay", () => {
  assert.equal(resetAsk("Saga", 12), "Reset reading for Saga? 12 issues lose their Read mark and the page you were on. The comics themselves aren't touched. This can't be undone.");
  assert.match(resetAsk("Saga", 1), / 1 issue loses its Read mark /);
  assert.equal(resetSaid(12), "Reading reset for 12 issues.");
  assert.equal(resetSaid(1), "Reading reset for 1 issue.");
  assert.equal(resetSaid(0), "Nothing to reset.");
});

test("how long the bar stays up: a second unless another time was picked", () => {
  assert.equal(barTime(null), 1);
  assert.equal(barTime("2"), 2);
  assert.equal(barTime("0"), 0);
  for (const bad of ["", "x", "99", "-1"]) assert.equal(barTime(bad), 1);
  assert.deepEqual([0.5, 1, 2, 3, 0].map(nextBarTime), [1, 2, 3, 0, 0.5]);
  assert.deepEqual([0.5, 2, 0].map(barName), ["Bar: ½ s", "Bar: 2 s", "Bar: on click"]);
});

test("two pages side by side only while the screen is wider than tall", () => {
  assert.equal(pairs(true, 1180, 820), true);
  assert.equal(pairs(true, 820, 1180), false);  // a tablet turned upright
  assert.equal(pairs(true, 900, 900), false);
  assert.equal(pairs(false, 1180, 820), false);  // one page was picked
});

test("which way a comic is read", () => {
  assert.deepEqual(Object.keys(WAYS), ["ltr", "rtl", "scroll"]);
  assert.deepEqual([wayOf("rtl"), wayOf(null), wayOf("sideways")], ["rtl", "ltr", "ltr"]);
  assert.deepEqual([onward("ltr", 1), onward("ltr", -1), onward("rtl", 1), onward("rtl", -1)], [1, -1, -1, 1]);  // the right side goes back in a manga
});

test("zoom keeps to its limits", () => {
  assert.equal(zoomBy(1, 1.5), 1.5);
  assert.equal(zoomBy(1, 0.5), 1);
  assert.equal(zoomBy(1.1, 0.95), 1);  // as good as none
  assert.equal(zoomBy(4, 3), 5);
});

test("the page you're looking at in a long strip", () => {
  const tops = [0, 100, 250, 400];
  assert.deepEqual([pageAt(tops, -5), pageAt(tops, 0), pageAt(tops, 249), pageAt(tops, 250), pageAt(tops, 9999)], [0, 0, 1, 2, 3]);
});

test("brightness", () => {
  assert.deepEqual([bright(""), bright("60"), bright("5"), bright("junk"), bright(null)], [100, 60, 30, 100, 100]);
});

test("what comes next on the list you're reading", () => {
  const list = listToRead(7, "Mine", [
    {issue_id: "1", series: "Saga", number: "1", key: "k1"}, {issue_id: "2", series: "Saga", number: "2"},
    {issue_id: "3", series: "Beta", number: "5", key: "k3"}]);
  assert.deepEqual(nextOnList(list, "7", "1"), {key: "k3", issue: "3", label: "Beta #5", name: "Mine"});  // one without a file is passed over
  assert.equal(nextOnList(list, "7", "3"), null);
  assert.equal(nextOnList(list, "7", "9"), null);  // not on it
  assert.equal(nextOnList(list, "8", "1"), null);  // another list's
  assert.equal(nextOnList(null, "7", "1"), null);
});
