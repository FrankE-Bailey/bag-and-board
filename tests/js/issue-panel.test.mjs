import test from "node:test";
import assert from "node:assert/strict";
import {fileRows, dateLine, detailsUrl, EXPLORE_KINDS, seriesAbout, moreRows} from "../../static/js/issue-panel.js";

const best = {path: "q:\\B\\Batman 402.cbz", height: 1450, grp: "Empire", tags: ["digital", "Zone-Empire"], size: 31457280};
const had = {issue_id: "1", number: "402", year: 1986, source: "mylar", status: "Have digital", best};

test("file rows: what the library has, blanks left out", () => {
  assert.deepEqual(fileRows(had), [["Status", "Have digital"], ["File", "q:\\B\\Batman 402.cbz"], ["Size", "30.0 MB"],
    ["Page height", "1450 px"], ["Group", "Empire"], ["Tags", "digital, Zone-Empire"], ["Source", "mylar"]]);
  assert.deepEqual(fileRows({issue_id: "2", number: "3", status: "Wanted"}), [["Status", "Wanted"]]);
  assert.deepEqual(fileRows(Object.assign({}, had, {best: Object.assign({}, best, {bundle: true})}))[2],
                   ["In bundle", "a file holding other issues too"]);
});

test("date line", () => {
  assert.equal(dateLine({cover_date: "1996-12-01", store_date: "1996-10-01"}), "Cover date 1996-12-01 · On sale 1996-10-01");
  assert.equal(dateLine({cover_date: "1996-12-01"}), "Cover date 1996-12-01");
  assert.equal(dateLine({}), "");
});

test("details url and explore kinds", () => {
  assert.equal(detailsUrl("40/1"), "/api/issue/40%2F1/details");
  assert.deepEqual([...EXPLORE_KINDS].sort(), ["arc", "character", "person", "team"]);
});

test("series about: blurb, summary, and whether it needs More", () => {
  assert.equal(seriesAbout(null), null);
  assert.equal(seriesAbout({deck: null, summary: []}), null);
  assert.deepEqual(seriesAbout({deck: "Bats.", summary: ["Short."]}), {deck: "Bats.", summary: ["Short."], long: false});
  assert.equal(seriesAbout({deck: "", summary: ["a", "b"]}).long, true);
  assert.equal(seriesAbout({deck: "", summary: ["x".repeat(400)]}).long, true);
  assert.equal(seriesAbout({deck: "Same.", summary: ["Same."]}).summary.length, 0);  // the blurb isn't said twice
});

test("more from Metron: price, the shops' cutoff and what it reprints", () => {
  const f = {price: "3.99", currency: "USD", cutoff: "2026-12-07", reprints: ["Saga (2012) #1", "Saga (2012) #2"]};
  assert.deepEqual(moreRows(f, "2026-12-01"), [["Cover price", "$3.99"], ["Order by", "2026-12-07"], ["Reprints", "Saga (2012) #1, Saga (2012) #2"]]);
  assert.deepEqual(moreRows({...f, currency: "GBP", reprints: []}, "2026-12-31"), [["Cover price", "GBP 3.99"], ["Orders closed", "2026-12-07"]]);
  assert.deepEqual(moreRows(null, "2026-12-31"), []);
});
