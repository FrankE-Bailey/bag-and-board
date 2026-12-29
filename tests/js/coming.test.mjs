import test from "node:test";
import assert from "node:assert/strict";
import {comingGroups, comingWhen, comingNote, comingCover} from "../../static/js/coming.js";

const THIS = "2026-12-28";
const row = (date, more = {}) => ({comic_id: "1", series: "Saga", number: "6", date, kind: "guess", trust: "steady", every: "monthly",
  of: null, late: false, last: {issue_id: "i5", number: "5", date: "2026-12-23"}, ...more});

test("each week by its name, then the late ones", () => {
  const g = comingGroups([row("2026-12-02", {late: true}), row("2026-12-30"), row("2027-01-06"), row("2027-01-13"), row("2027-01-27")], THIS);
  assert.deepEqual(g.map((x) => [x.title, x.items.length]),
    [["This week", 1], ["Next week", 1], ["In 2 weeks", 1], ["In 4 weeks", 1], ["Late, or finished", 1]]);
  assert.equal(g[0].dates, "28 Dec 2026 – 3 Jan 2027");
  assert.equal(g[4].dates, "");
  assert.deepEqual(comingGroups([], THIS), []);
});

test("how sure the day is", () => {
  assert.equal(comingWhen(row("2027-01-27", {kind: "listed"})), "Wed 27 Jan");
  assert.equal(comingWhen(row("2027-01-27")), "around 27 Jan");
  assert.equal(comingWhen(row("2027-01-27", {trust: "loose"})), "around 27 Jan, give or take two weeks");
  assert.equal(comingWhen(row("2027-01-27", {trust: "new"})), "around 27 Jan, give or take two weeks");
  assert.equal(comingWhen(row("2027-01-27", {trust: "rough"})), "maybe around 27 Jan, its dates jump about");
  assert.equal(comingWhen(row("2026-12-02", {late: true})), "was expected around 2 Dec");
});

test("what a guess rests on", () => {
  assert.equal(comingNote(row("2027-01-27")), "comes out monthly · #5 was 23 Dec");
  assert.equal(comingNote(row("2027-01-27", {of: 6})), "6 of 6 · comes out monthly · #5 was 23 Dec");
  assert.equal(comingNote(row("2027-01-27", {trust: "new"})), "new, so taken for monthly · #5 was 23 Dec");
  assert.equal(comingNote(row("2027-01-27", {kind: "listed"})), "date announced · #5 was 23 Dec");
  assert.equal(comingNote(row("2027-01-27", {kind: "listed", last: null})), "date announced");
});

test("the picture is the last issue's, and says so", () => {
  assert.deepEqual(comingCover(row("2027-01-27", {comic_id: "a/b"})), {url: "/api/cover/issue/a%2Fb/i5?annual=0&size=small", tag: "#5's cover"});
  assert.deepEqual(comingCover(row("2027-01-27", {last: null})), {url: "/api/cover/series/1", tag: ""});
});
