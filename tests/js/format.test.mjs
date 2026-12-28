import test from "node:test";
import assert from "node:assert/strict";
import {size, ago, day} from "../../static/js/format.js";

test("size", () => {
  assert.equal(size(0), "");
  assert.equal(size(null), "");
  assert.equal(size(512), "512 B");
  assert.equal(size(1536), "2 KB");
  assert.equal(size(5e9), "4.7 GB");
  assert.equal(size(30 * 2 ** 20), "30.0 MB");
});

test("ago", () => {
  const now = new Date(2026, 11, 22, 15, 30, 0);
  const t = (ms) => (now.getTime() - ms) / 1000;
  assert.equal(ago(t(2000), now), "2 seconds ago");
  assert.equal(ago(t(1000), now), "1 second ago");
  assert.equal(ago(t(15 * 60000), now), "15 minutes ago");
  assert.equal(ago(t(3 * 3600000), now), "3 hours ago");
  assert.equal(ago(new Date(2026, 11, 21, 14, 5).getTime() / 1000, now), "yesterday 14:05");
  const old = ago(new Date(2026, 10, 2, 9, 7).getTime() / 1000, now);
  assert.match(old, /09:07$/);
  assert.ok(!old.startsWith("yesterday"));
  assert.equal(ago(t(-5000), now), "0 seconds ago");  // a clock a little ahead
});

test("day", () => {
  const e = new Date(2027, 0, 5, 12).getTime() / 1000;
  assert.equal(day(e), new Date(e * 1000).toLocaleDateString(undefined, {day: "numeric", month: "short"}));
});

test("what a search found, in plain words", async () => {
  const {nothingFound, hiddenLine, cancelledLine} = await import("../../static/js/format.js");
  assert.equal(nothingFound(false, 0), "Nothing found");
  assert.equal(nothingFound(false, 3), "Nothing found (3 non-matching hidden)");
  assert.equal(nothingFound(true, 0), "No digital release found");
  assert.equal(nothingFound(true, 27), "No digital release found (27 scans and other results hidden)");
  assert.equal(hiddenLine(false, 2), "2 non-matching hidden");
  assert.equal(hiddenLine(true, 2), "2 scans and other results hidden");
  assert.equal(cancelledLine({stopped: true, progress: {done: 8, total: 21}}), "You stopped this search after 8 of 21 issues.");
  assert.equal(cancelledLine({stopped: true, progress: {done: 1, total: 1}}), "You stopped this search after 1 of 1 issue.");
  assert.equal(cancelledLine({stopped: true, whole: true, progress: {done: 1, total: 2}}), "You stopped this search before it finished.");
  assert.equal(cancelledLine({stopped: false, progress: {}}), "This search was replaced by a newer one.");
});

test("fromIssue drops the series name before the issue number", async () => {
  const {fromIssue} = await import("../../static/js/format.js");
  assert.equal(fromIssue("DC-Marvel Batman-Deadpool 001 (2026) (Blue Blank Variant) (Digital).cbz", "1"),
    "001 (2026) (Blue Blank Variant) (Digital).cbz");
  assert.equal(fromIssue("2000 AD 2000 (2016).cbr", "2000"), "2000 (2016).cbr");
  assert.equal(fromIssue("Spawn Annual 001 (2009).cbz", "1"), "Annual 001 (2009).cbz");
  assert.equal(fromIssue("Hellboy 1.5 (2021).cbz", "1.5"), "1.5 (2021).cbz");
  assert.equal(fromIssue("odd name.cbz", "3"), "odd name.cbz");
  assert.equal(fromIssue("Batman 149.cbr", "149"), "149.cbr");
});

test("a variant search's empty and hidden lines", async () => {
  const {nothingFound, hiddenLine} = await import("../../static/js/format.js");
  assert.equal(nothingFound("variants", 0), "No new variant covers found");
  assert.equal(hiddenLine("variants", 4), "4 copies of the issue, covers you have and non-matching hidden");
  assert.equal(nothingFound(false, 2), "Nothing found (2 non-matching hidden)");
});

test("a variant's file name without the label its card already shows", async () => {
  const {withoutLabel} = await import("../../static/js/format.js");
  assert.equal(withoutLabel("005 (2021) (Cover B Cloonan Variant) (Digital) (MikeNY76-Empire).cbz", "Cover B Cloonan Variant"),
    "005 (2021) (Digital) (MikeNY76-Empire).cbz");
  assert.equal(withoutLabel("001 [cover b cloonan variant] (2021).cbr", "Cover B Cloonan Variant"), "001 (2021).cbr");
  assert.equal(withoutLabel("001 (2021) (Digital).cbz", "Cover B"), "001 (2021) (Digital).cbz");  // not a whole part
  assert.equal(withoutLabel("001 (2021).cbz", ""), "001 (2021).cbz");
  assert.equal(withoutLabel("043 (2024) Ken Lashley Black History Month Variant (Digital).cbz", "Ken Lashley Black History Month Variant"),
    "043 (2024) (Digital).cbz");  // a label left bare
});

test("the covers in a variant's file", async () => {
  const {coversIn} = await import("../../static/js/format.js");
  assert.deepEqual(coversIn("Ross Variant", undefined), [{n: null, title: "Ross Variant", of: ""}]);
  assert.deepEqual(coversIn("Jetpack Variant", [{n: 1, title: "x"}]), [{n: 1, title: "Jetpack Variant", of: ""}]);
  assert.deepEqual(coversIn("2 Variant Covers Only", [{n: 0, title: "RI Variant"}, {n: 1, title: null}]),
    [{n: 0, title: "RI Variant", of: " · cover 1 of 2"}, {n: 1, title: "2 Variant Covers Only", of: " · cover 2 of 2"}]);
});
