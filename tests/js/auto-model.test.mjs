import test from "node:test";
import assert from "node:assert/strict";
import {when, autoLine, previewLines} from "../../static/js/auto-model.js";

const at = (y, m, d, h, mi) => new Date(y, m - 1, d, h, mi).getTime();
const now = at(2026, 12, 26, 10, 0);

test("when", () => {
  assert.equal(when(at(2026, 12, 26, 14, 0) / 1000, now), "today 14:00");
  assert.equal(when(at(2026, 12, 27, 2, 5) / 1000, now), "tomorrow 02:05");
  assert.equal(when(at(2026, 12, 29, 9, 0) / 1000, now), "Dec 29 09:00");
});

test("autoLine", () => {
  const st = {on: true, busy: false, next_at: at(2026, 12, 26, 14, 0) / 1000,
              last: {at: at(2026, 12, 26, 8, 0) / 1000, searched: 23, series: 4, queued: 5}};
  assert.equal(autoLine(st, now), "Automatic search: next run today 14:00 · last run today 08:00 searched 23 issues in 4 series, queued 5");
  assert.equal(autoLine({...st, last: null, busy: true}, now), "Automatic search: searching now");
  assert.equal(autoLine({...st, last: null, on: false}, now), "Automatic search is off (Settings → Searching)");
  assert.equal(autoLine({...st, last: {...st.last, searched: 1, series: 1}}, now).endsWith("searched 1 issue in 1 series, queued 5"), true);
  assert.equal(autoLine({...st, last: null, next_at: now / 1000 - 5}, now), "Automatic search: next run in a minute");
  assert.equal(autoLine(null, now), "");
});

test("previewLines", () => {
  assert.deepEqual(previewLines({preview: [{series: "Series A", numbers: ["2", "Annual 1"]}]}), ["Series A: #2, #Annual 1"]);
  assert.deepEqual(previewLines({}), []);
});

test("digital copies of scans", () => {
  const st = {on: true, busy: true, last: {at: now / 1000, searched: 2, series: 1, queued: 1, upgrades: 3, upgraded: 2}};
  assert.ok(autoLine(st, now).endsWith("queued 1; looked for digital copies of 3 scans, queued 2"));
  assert.deepEqual(previewLines({preview: [], upgrades: [{series: "B", numbers: ["1"]}]}), ["Digital copies of scans, B: #1"]);
});
