import test from "node:test";
import assert from "node:assert/strict";
import {needsYou, readingLine, libraryNumbers} from "../../static/js/dashboard-model.js";

test("needs you lists only what isn't zero", () => {
  assert.deepEqual(needsYou({queue: {items: []}, library: {unmatched: 0, duplicates: 0}, deadEnds: {issues: []}, drop: {waiting: []}}), []);
  assert.deepEqual(needsYou({}), []);  // sections that failed to load are left out
  const got = needsYou({
    queue: {items: [{held: true}, {state: "failed"}, {state: "failed"}, {state: "running"}]},
    library: {unmatched: 612, duplicates: 1},
    deadEnds: {issues: [{}, {}, {}]},
    drop: {waiting: [{}]},
  });
  assert.deepEqual(got.map((c) => [c.text, c.view || null, !!c.bad]), [
    ["1 filing held", null, true],
    ["2 downloads failed", null, true],
    ["612 to import", "unmatched", false],
    ["1 duplicate", "duplicates", false],
    ["3 dead ends", "dead-ends", false],
    ["1 waiting in the drop folder", "unmatched", false],
  ]);
});

test("reading lines", () => {
  assert.equal(readingLine({kind: "progress", progress: 0.456}), "46% read");
  assert.equal(readingLine({kind: "series"}), "Next in the series");
  assert.equal(readingLine({kind: "list", list: "Crisis"}), "Next in Crisis");
});

test("library numbers", () => {
  const now = Date.parse("2026-12-26T20:00:00");
  const tiles = libraryNumbers({
    library: {files: 26376, digital: 13497, scans: 12012, upgradable: 11643, variants: 127},
    catalogue: {series: 1416},
    wanted: {series: [{wanted: 1200}, {wanted: 441}]},
    explore: {details: {fetched: 3911, total: 25593}},
    backups: {newest: {at: "2026-12-26T06:16:00"}},
    now,
  });
  assert.deepEqual(tiles.map((t) => [t.label, t.value, t.view || null]), [
    ["Series", "1,416", "library"],
    ["Comic files", "26,376", null],
    ["Digital", "53%", null],
    ["Wanted", "1,641 issues", "wanted"],
    ["Scans to upgrade", "11,643", "upgrade"],
    ["Variant covers", "127", null],
    ["ComicVine details", "15%", null],
    ["Last backup", "today", null],
  ]);
  const old = libraryNumbers({backups: {newest: {at: "2026-12-23T06:16:00"}}, now});
  assert.deepEqual(old.map((t) => [t.label, t.value]), [["Last backup", "3 days ago"]]);
  assert.deepEqual(libraryNumbers({backups: {newest: null}, now}).map((t) => t.value), ["none yet"]);
});

test("needsYou lists variant covers to collect and possible bundles", () => {
  assert.deepEqual(needsYou({waiting: {variants: 10, bundles: 1}}).map((c) => [c.text, c.view]),
    [["10 variant covers to collect", "variants"], ["1 possible bundle", "bundles"]]);
  assert.deepEqual(needsYou({waiting: {variants: 0, bundles: 0, damaged: 0}}), []);
  assert.deepEqual(needsYou({waiting: {damaged: 2}}).map((c) => [c.text, c.view]), [["2 damaged comics", "damaged"]]);
});

test("needsYou says when a replacement can go ahead", () => {
  assert.deepEqual(needsYou({waiting: {swaps: [{comic_id: "7", name: "Saga", way: "trades"}, {comic_id: "8", name: "Chew", way: "issues"}]}}).map((c) => [c.text, c.view, c.params]),
    [["Saga can be replaced with trades", "series", {id: "7"}], ["Chew can be replaced with single issues", "series", {id: "8"}]]);
});
