import test from "node:test";
import assert from "node:assert/strict";
import {FORMATS, WANTS, wantSays, collected, badge, issueLabel, tradesSummary} from "../../static/js/trades.js";

test("formats and their labels", () => {
  assert.deepEqual(Object.keys(FORMATS), ["issues", "trade", "oneshot", "gn", "hc"]);
  assert.equal(FORMATS.gn, "Graphic novel");
  assert.ok(collected("trade") && collected("gn") && collected("hc"));
  assert.ok(!collected("issues") && !collected("oneshot") && !collected(undefined));
});

test("badges", () => {
  assert.deepEqual(["issues", "trade", "oneshot", "gn", "hc", undefined].map(badge), ["", "TPB", "One-shot", "GN", "HC", ""]);
});

test("issue labels", () => {
  assert.equal(issueLabel("trade", 32, "5", null), "Vol. 5");
  assert.equal(issueLabel("hc", 3, "2", null), "Vol. 2");
  assert.equal(issueLabel("trade", 1, "1", 5), "Vol. 5");
  assert.equal(issueLabel("trade", 1, "1", null), "The book");
  assert.equal(issueLabel("issues", 700, "402", null), "#402");
  assert.equal(issueLabel("oneshot", 1, "1", null), "#1");
  assert.equal(issueLabel(undefined, 0, "1/2", null), "#1/2");
});

test("trades strip summary", () => {
  assert.equal(tradesSummary({in_catalogue: [], on_comicvine: [], hidden: 0}), "No trades found yet");
  assert.equal(tradesSummary({in_catalogue: [{}], on_comicvine: [{}, {}], hidden: 1}),
               "1 in the catalogue · 2 more on ComicVine · 1 hidden");
});

test("what to want of a series being added", () => {
  assert.deepEqual(Object.keys(WANTS), ["all", "new", "none"]);
  assert.equal(wantSays("all"), "Every issue is wanted. Automatic search, when it's on, downloads the ones it finds.");
  assert.equal(wantSays("new"), "Issues out from today on are wanted. The older ones are skipped until you want them.");
  assert.equal(wantSays("none"), "Nothing is wanted, and the series is paused: no searching until you resume it.");
  assert.equal(wantSays("odd"), wantSays("all"));
});
