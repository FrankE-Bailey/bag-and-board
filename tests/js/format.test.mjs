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
