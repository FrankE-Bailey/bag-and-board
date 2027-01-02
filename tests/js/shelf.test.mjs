import test from "node:test";
import assert from "node:assert/strict";
import {filterSeries, sortSeries, countLine, SORTS, dirFor, fold, toGo, toGoText} from "../../static/js/shelf.js";

const rows = [
  {comic_id: "1", name: "Batman", year: "1940", publisher: "DC Comics", total: 744, have: 545, digital: 224, wanted: 172, scans: 310, ongoing: false},
  {comic_id: "2", name: "Élektra", year: "1996", publisher: "Marvel", total: 19, have: 19, digital: 19, wanted: 0, scans: 0, ongoing: false},
  {comic_id: "3", name: "Absolute Wonder Woman", year: "2024", publisher: "DC Comics", total: 27, have: 26, digital: 26, wanted: 1, scans: 0, ongoing: true},
  {comic_id: "4", name: "Kid Colt Outlaw", year: "1949", publisher: null, total: 229, have: 7, digital: 0, wanted: 222, scans: 7, ongoing: false},
];
const ids = (r) => r.map((x) => x.comic_id);
const ANY = {q: "", publisher: "", run: "any", wanted: false, scans: false};

test("each filter", () => {
  assert.deepEqual(ids(filterSeries(rows, ANY)), ["1", "2", "3", "4"]);
  assert.deepEqual(ids(filterSeries(rows, {...ANY, q: "bat"})), ["1"]);
  assert.deepEqual(ids(filterSeries(rows, {...ANY, q: "dc com"})), ["1", "3"]);  // publisher too
  assert.deepEqual(ids(filterSeries(rows, {...ANY, publisher: "Marvel"})), ["2"]);
  assert.deepEqual(ids(filterSeries(rows, {...ANY, run: "ongoing"})), ["3"]);
  assert.deepEqual(ids(filterSeries(rows, {...ANY, run: "ended"})), ["1", "2", "4"]);
  assert.deepEqual(ids(filterSeries(rows, {...ANY, wanted: true})), ["1", "3", "4"]);
  assert.deepEqual(ids(filterSeries(rows, {...ANY, scans: true})), ["1", "4"]);
  assert.deepEqual(ids(filterSeries(rows, {...ANY, missing: true})), ["1", "3", "4"]);  // out already and not had
});

test("has missing counts what isn't wanted too, and not a series with nothing out", () => {
  const r = [{comic_id: "a", name: "A", total: 5, have: 4, wanted: 0}, {comic_id: "b", name: "B", total: 0, have: 0, wanted: 0}];
  assert.deepEqual(ids(filterSeries(r, {missing: true})), ["a"]);
  assert.deepEqual(ids(filterSeries(r, {missing: true, wanted: true})), []);
});

test("by how much of it is read", () => {
  const r = [["new", 5, 0, 0], ["open", 5, 0, 1], ["part", 5, 2, 3], ["done", 5, 5, 5], ["none", 0, 0, 0]].map(([comic_id, have, read, begun]) => ({comic_id, name: comic_id, total: 5, have, read, begun}));
  const by = (reading) => ids(filterSeries(r, {reading}));
  assert.deepEqual([by("any"), by(undefined)].map((x) => x.length), [5, 5]);
  assert.deepEqual(by("unread"), ["new"]);
  assert.deepEqual(by("started"), ["open", "part"]);
  assert.deepEqual(by("read"), ["done"]);
  assert.deepEqual(ids(sortSeries(r, "unread", -1)), ["new", "open", "part", "done", "none"]);
});

test("filters combine", () => {
  assert.deepEqual(ids(filterSeries(rows, {...ANY, publisher: "DC Comics", wanted: true, run: "ended"})), ["1"]);
  assert.deepEqual(ids(filterSeries(rows, {...ANY, q: "colt", scans: true, wanted: true})), ["4"]);
  assert.deepEqual(ids(filterSeries(rows, {...ANY, q: "zzz"})), []);
  assert.deepEqual(ids(filterSeries(rows, {})), ["1", "2", "3", "4"]);  // missing keys mean no filter
});

test("search ignores case and accents", () => {
  assert.deepEqual(ids(filterSeries(rows, {...ANY, q: "ELEKTRA"})), ["2"]);
  assert.deepEqual(ids(filterSeries(rows, {...ANY, q: "élek"})), ["2"]);
  assert.equal(fold("Ça Ñu"), "ca nu");
});

test("every sort key", () => {
  const by = (k, d = 1) => ids(sortSeries(rows, k, d));
  assert.deepEqual(by("name"), ["3", "1", "2", "4"]);  // Élektra sorts as Elektra
  assert.deepEqual(by("name", -1), ["4", "2", "1", "3"]);
  assert.deepEqual(by("year"), ["1", "4", "2", "3"]);
  assert.deepEqual(by("publisher"), ["3", "1", "2", "4"]);  // no publisher sorts last, then by name
  assert.deepEqual(by("total", -1), ["1", "4", "3", "2"]);
  assert.deepEqual(by("have", -1), ["2", "3", "1", "4"]);  // share of the series had: 100%, 96%, 73%, 3%
  assert.deepEqual(by("wanted", -1), ["4", "1", "3", "2"]);
  assert.deepEqual(by("scans", -1), ["1", "4", "3", "2"]);  // ties by name
  assert.deepEqual(by("digital", -1), ["3", "2", "1", "4"]);  // 100% twice (by name), 41%, 0%
  assert.deepEqual(new Set(SORTS), new Set(["name", "year", "publisher", "total", "have", "wanted", "scans", "digital", "unread", "togo", "added"]));
  assert.deepEqual(ids(rows), ["1", "2", "3", "4"]);  // sorting doesn't change its input
});

test("count line", () => {
  assert.equal(countLine({have: 412, total: 850, digital: 252}), "412/850 · 61% digital");
  assert.equal(countLine({have: 0, total: 12, digital: 0}), "0/12");
  assert.equal(countLine({have: 12, total: 12, digital: 12}), "12/12 · 100% digital");
  assert.equal(countLine({have: 250, total: 250, digital: 249}), "250/250 · 99% digital");  // 99.6% isn't 100%
  assert.equal(countLine({have: 5, total: 9, digital: 0}), "5/9 · 0% digital");
  assert.equal(countLine({have: 0, total: 0, digital: 0}), "0/0");
});

test("indexNote says where the counts come from", async () => {
  const {indexNote} = await import("../../static/js/shelf.js");
  assert.equal(indexNote({state: "idle", indexed: true, error: null}), "");
  assert.equal(indexNote({state: null, indexed: true, error: null}), "");
  assert.match(indexNote({state: "running", indexed: true, error: null}), /running: counts update/);
  assert.equal(indexNote({state: "running", indexed: false, error: null}),
               "Library index: first pass running — counts come from the catalogue until it finishes");
  assert.equal(indexNote({state: null, indexed: false, error: null}),
               "Library index: not run yet — counts come from the catalogue");
  assert.equal(indexNote({state: "error", indexed: false, error: "q: gone"}),
               "Library index failed: q: gone — counts come from the catalogue");
  assert.equal(indexNote({state: "error", indexed: true, error: "q: gone"}),
               "Library index failed: q: gone — counts are from the last pass");
  assert.equal(indexNote(undefined), "");
});

test("format filter", () => {
  const f = [{comic_id: "a", format: "issues"}, {comic_id: "b", format: "trade"}, {comic_id: "c", format: "hc"},
             {comic_id: "d", format: "oneshot"}, {comic_id: "e"}];
  assert.deepEqual(ids(filterSeries(f, {format: "collected"})), ["b", "c"]);
  assert.deepEqual(ids(filterSeries(f, {format: "issues"})), ["a", "e"]);
  assert.deepEqual(ids(filterSeries(f, {format: "oneshot"})), ["d"]);
  assert.deepEqual(ids(filterSeries(f, {format: "all"})), ["a", "b", "c", "d", "e"]);
});

test("the franchise filter, and search by franchise name", () => {
  const trek = {id: "star-trek", name: "Star Trek"}, gl = {id: "green-lantern", name: "Green Lantern"};
  const some = [
    {comic_id: "1", name: "Star Trek/Green Lantern", publisher: "IDW Publishing", franchises: [trek, gl]},
    {comic_id: "2", name: "Year Five", publisher: "IDW Publishing", franchises: [trek]},
    {comic_id: "3", name: "Saga", publisher: "Image", franchises: []},
    {comic_id: "4", name: "Bone", publisher: "Image"},
    {comic_id: "5", name: "Star Trek", publisher: "Marvel", franchises: [trek]},
  ];
  assert.deepEqual(ids(filterSeries(some, {franchise: "star-trek"})), ["1", "2", "5"]);
  assert.deepEqual(ids(filterSeries(some, {franchise: "green-lantern"})), ["1"]);
  assert.deepEqual(ids(filterSeries(some, {franchise: "none"})), ["3", "4"]);
  assert.deepEqual(ids(filterSeries(some, {franchise: ""})), ["1", "2", "3", "4", "5"]);
  assert.deepEqual(ids(filterSeries(some, {q: "star trek"})), ["1", "2", "5"]);
  assert.deepEqual(ids(filterSeries(some, {franchise: "star-trek", publisher: "Marvel"})), ["5"]);
});

test("one to go: nearest complete first, the longest run first of equals; complete and empty ones last", () => {
  const r = (name, have, total) => ({name, have, total});
  const rows = [r("Done", 5, 5), r("Short", 1, 2), r("Long", 99, 100), r("None", 0, 1), r("Two", 8, 10)];
  assert.deepEqual(sortSeries(rows, "togo").map((x) => x.name), ["Long", "Short", "Two", "Done", "None"]);
  assert.deepEqual(rows.map(toGo), [0, 1, 1, 0, 2]);
  assert.deepEqual([toGoText(r("a", 1, 2)), toGoText(r("b", 1, 6)), toGoText(r("c", 5, 5)), toGoText(r("d", 1, 7))], ["1 to go", "5 to go", "", ""]);
});

test("date added: newest first, and series with nothing here last either way", () => {
  const r = [{comic_id: "old", name: "B", added: 10}, {comic_id: "none", name: "A", added: null}, {comic_id: "new", name: "C", added: 20}];
  assert.deepEqual(ids(sortSeries(r, "added", -1)), ["new", "old", "none"]);
  assert.deepEqual(ids(sortSeries(r, "added", 1)), ["old", "new", "none"]);
  assert.ok(SORTS.includes("added"));
});

test("picking date added starts newest first, and leaving it goes back to upwards", () => {
  assert.equal(dirFor("added", "name", 1), -1);
  assert.equal(dirFor("name", "added", -1), 1);
  assert.equal(dirFor("year", "name", -1), -1);  // between the others the order stays as it was
});
