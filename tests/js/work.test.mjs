import test from "node:test";
import assert from "node:assert/strict";
import {groupByFolder, groupBySeries, folderOf, baseName, isVariantFolder, collectSummary} from "../../static/js/work.js";

test("folders and names from Windows and / paths", () => {
  assert.equal(folderOf("q:\\Comics\\Other\\x 001.cbz"), "q:\\Comics\\Other");
  assert.equal(baseName("q:\\Comics\\Other\\x 001.cbz"), "x 001.cbz");
  assert.equal(folderOf("/a/b/c.cbz"), "/a/b");
  assert.equal(folderOf("loose.cbz"), "");
});

test("groupByFolder", () => {
  assert.deepEqual(groupByFolder([]), []);
  const files = [
    {path: "q:\\L\\Zeta\\b.cbz", reason: "r1"}, {path: "q:\\L\\Élan\\x.cbz", reason: "r2"},
    {path: "q:\\L\\Zeta\\a.cbz", reason: "r1"}, {path: "q:\\L\\alpha\\c.cbz", reason: "r3"},
  ];
  const g = groupByFolder(files);
  assert.deepEqual(g.map((x) => x.folder), ["q:\\L\\alpha", "q:\\L\\Élan", "q:\\L\\Zeta"]);  // case and accents ignored
  assert.deepEqual(g[2].files.map((f) => baseName(f.path)), ["a.cbz", "b.cbz"]);
  assert.equal(g[1].name, "Élan");
  assert.deepEqual(g[2].reasons, ["r1"]);
});

test("groupBySeries", () => {
  assert.deepEqual(groupBySeries([]), []);
  const rows = [
    {comic_id: "2", series: "Batman", number: "10", annual: false},
    {comic_id: "1", series: "Ábaco", number: "2", annual: false},
    {comic_id: "2", series: "Batman", number: "1", annual: true},
    {comic_id: "2", series: "Batman", number: "2", annual: false},
    {comic_id: "3", series: null, number: "1", annual: false},
  ];
  const g = groupBySeries(rows);
  assert.deepEqual(g.map((x) => x.comic_id), ["1", "2", "3"]);  // no name sorts last
  assert.deepEqual(g[1].items.map((r) => (r.annual ? "A" : "") + r.number), ["2", "10", "A1"]);  // issues by number, then annuals
  assert.equal(g[0].series, "Ábaco");
});

test("variant folders", () => {
  for (const n of ["Variants", "Variant Covers", "variant"]) assert.equal(isVariantFolder(n), true);
  for (const n of ["V2024", "Covers", ""]) assert.equal(isVariantFolder(n), false);
});

test("collect summary", () => {
  assert.equal(collectSummary({matched: [1, 2], unmatched: [1]}), "2 to collect · 1 left where it is");
  assert.equal(collectSummary({matched: [1], unmatched: [1, 2, 3]}), "1 to collect · 3 left where they are");
  assert.equal(collectSummary({matched: [], unmatched: []}), "Nothing to collect");
});
