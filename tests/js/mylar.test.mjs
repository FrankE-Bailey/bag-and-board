import test from "node:test";
import assert from "node:assert/strict";
import {summaryLines} from "../../static/js/mylar.js";

const base = {series: 0, issues: 0, skipped: [], batch: null, notes: [], library: [],
              comicvine: "none", usenet: "none", sab: false, indexers: 0};

test("a full import, said plainly", () => {
  assert.deepEqual(summaryLines({...base, series: 412, issues: 18930, batch: "b", library: ["Q:\\Comics"],
                                 comicvine: "added", usenet: "added", sab: true, indexers: 2}), [
    "Imported 412 series and 18,930 issues.",
    "Library folder added: Q:\\Comics. A library scan has started.",
    "ComicVine key added.",
    "Usenet is on: SABnzbd and 2 indexers added.",
    "Changed your mind? Undo it in Filing history.",
  ]);
});

test("what was already here", () => {
  assert.deepEqual(summaryLines({...base, skipped: ["Saga"], comicvine: "kept", usenet: "kept"}), [
    "No new series: every series in that Mylar is here already.",
    "Already here, left as they were: Saga.",
    "ComicVine key: kept the one you already had.",
    "Usenet: kept your own settings.",
  ]);
  const many = Array.from({length: 13}, (_, i) => "S" + i);
  assert.equal(summaryLines({...base, series: 1, issues: 1, skipped: many})[1],
               "Already here, left as they were: S0, S1, S2, S3, S4, S5, S6, S7, S8, S9 and 3 more.");
});

test("one of each, and notes", () => {
  assert.deepEqual(summaryLines({...base, series: 1, issues: 1, usenet: "added", sab: false, indexers: 1,
                                 notes: ["No config.ini in that folder"]}), [
    "Imported 1 series and 1 issue.",
    "Usenet is on: 1 indexer added.",
    "No config.ini in that folder.",
  ]);
});
