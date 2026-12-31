import test from "node:test";
import assert from "node:assert/strict";
import {FIELDS, fieldValue, rawValue, badges, SHOWS, showing, visible, isHad, searchable} from "../../static/js/fields.js";
import {day} from "../../static/js/format.js";

const best = {path: "q:\\B\\Batman 402.cbz", kind: "scan", height: 1450, pages: 24, grp: "Empire", tags: ["digital", "Zone-Empire"], size: 31457280};
const had = {issue_id: "1", number: "402", annual: false, year: 1986, cover_date: "1986-12-01", source: "mylar",
             status: "Have scan", best, files: [best], variants: 0};
const want = {issue_id: "2", number: "1", annual: true, year: null, cover_date: null, source: "comicvine",
              status: "Wanted", best: null, files: [], variants: 0};

test("the nine fields", () => {
  assert.deepEqual(FIELDS, ["number", "year", "cover_date", "tags", "group", "height", "pages", "source", "size"]);
});

test("fieldValue with a best file", () => {
  const got = Object.fromEntries(FIELDS.map((f) => [f, fieldValue(had, f)]));
  assert.deepEqual(got, {number: "#402", year: "1986", cover_date: "1986-12-01", tags: "digital, Zone-Empire",
                         group: "Empire", height: "1450 px", pages: "24pp", source: "mylar", size: "30.0 MB"});
});

test("fieldValue without one", () => {
  const got = Object.fromEntries(FIELDS.map((f) => [f, fieldValue(want, f)]));
  assert.deepEqual(got, {number: "Annual #1", year: "", cover_date: "", tags: "", group: "", height: "", pages: "", source: "comicvine", size: ""});
  assert.equal(fieldValue(had, "nope"), "");
  assert.equal(fieldValue({...had, best: {...best, height: null, tags: null, grp: null}}, "height"), "");
});

test("rawValue sorts numbers as numbers", () => {
  assert.equal(rawValue(had, "height"), 1450);
  assert.equal(rawValue(had, "size"), 31457280);
  assert.equal(rawValue(had, "pages"), 24);
  assert.equal(rawValue(want, "pages"), -1);
  assert.equal(rawValue(want, "height"), -1);
  assert.equal(rawValue(had, "year"), 1986);
  assert.equal(rawValue(had, "group"), "empire");
});

const names = (i) => badges(i).map((b) => b.text);
test("badges for every status", () => {
  const dead = {...want, annual: false, status: "Dead end", retry_after: 1800000000};
  assert.deepEqual(names({...had, status: "Have digital", best: {...best, kind: "digital", height: 3056}}), ["digital"]);
  assert.deepEqual(names(had), ["scan 1450px"]);
  assert.deepEqual(names({...had, best: {...best, height: null}}), ["scan"]);
  assert.deepEqual(names({...had, status: "Have", best: {...best, kind: "unknown"}}), []);
  assert.deepEqual(names(want), ["wanted"]);
  assert.deepEqual(names({...want, status: "Missing file"}), ["missing file"]);
  assert.deepEqual(names(dead), ["dead end · " + day(1800000000)]);
  assert.deepEqual(names({...want, status: "Not out yet"}), ["not out yet"]);
  for (const s of ["Skipped", "Archived", "Ignored", "Snatched"]) assert.deepEqual(names({...want, status: s}), [s.toLowerCase()]);
  assert.deepEqual(names({...had, variants: 3}), ["scan 1450px", "3 variants"]);
  assert.deepEqual(names({...want, variants: 1}), ["wanted", "1 variant"]);
  assert.equal(badges({...had, variants: 2}).at(-1).variants, true);
  assert.equal(badges(dead)[0].cls, "dead");
});

test("what a series page shows is remembered, the old Show missing tick too", () => {
  assert.equal(showing("wanted", "0"), "wanted");
  assert.equal(showing(null, null), "all");
  assert.equal(showing(null, "1"), "all");
  assert.equal(showing(null, "0"), "have");
  assert.equal(showing("nonsense", null), "all");
});

test("visible, had and searchable", () => {
  const all = [had, want, {...had, issue_id: "3", status: "Have digital"}, {...want, issue_id: "4", status: "Not out yet"}];
  all.push({...want, issue_id: "5", status: "Skipped"}, {...want, issue_id: "6", status: "Dead end"});
  const ids = (show) => visible(all, show).map((i) => i.issue_id);
  assert.deepEqual(ids("all"), ["1", "2", "3", "4", "5", "6"]);
  assert.deepEqual(ids("have"), ["1", "3"]);
  assert.deepEqual(ids("missing"), ["2", "5", "6"]);  // one that isn't out yet isn't missing
  assert.deepEqual(ids("wanted"), ["2", "6"]);
  assert.deepEqual(Object.keys(SHOWS), ["all", "have", "unread", "missing", "wanted"]);
  const reading = {"3:0": {finished: true}, "1:0": {finished: false}};
  assert.deepEqual(visible(all, "unread", reading).map((i) => i.issue_id), ["1"]);  // had, and not finished
  assert.deepEqual(visible(all, "unread").map((i) => i.issue_id), ["1", "3"]);
  assert.equal(isHad({status: "Have"}), true);
  assert.equal(isHad({status: "Missing file"}), false);
  for (const s of ["Wanted", "Missing file", "Dead end"]) assert.equal(searchable({status: s}), true, s);
  for (const s of ["Have", "Skipped", "Not out yet", "Archived"]) assert.equal(searchable({status: s}), false, s);
});

test("number labels follow the series' format", () => {
  assert.equal(fieldValue({number: "5", format: "trade", count: 32}, "number"), "Vol. 5");
  assert.equal(fieldValue({number: "1", format: "trade", count: 1, trade_volume: 5}, "number"), "Vol. 5");
  assert.equal(fieldValue({number: "1", format: "trade", count: 1}, "number"), "The book");
  assert.equal(fieldValue({number: "1", annual: true, format: "issues", count: 32}, "number"), "Annual #1");
  assert.equal(fieldValue({number: "402"}, "number"), "#402");
});
