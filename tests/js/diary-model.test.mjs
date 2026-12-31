import test from "node:test";
import assert from "node:assert/strict";
import {byDay, tiles, issueName, readLine, bars} from "../../static/js/diary-model.js";

const at = (d, h = 12) => new Date(2026, 4, d, h).getTime() / 1000;
const R = (o) => ({id: 1, comic_id: "1", series: "Saga", series_year: "2012", number: "3", annual: false, started: at(2), finished: at(2, 13), pages: 24, by: "reader", here: true, time: 1, ...o});

test("reads are grouped by the day they were finished", () => {
  const got = byDay([R({id: 3, finished: at(4)}), R({id: 2, finished: at(2, 20)}), R({id: 1})]);
  assert.deepEqual(got.map((g) => [g.title, g.reads.map((r) => r.id)]), [["Monday 4 May 2026", [3]], ["Saturday 2 May 2026", [2, 1]]]);
});

test("an issue's name", () => {
  assert.equal(issueName(R()), "Saga #3");
  assert.equal(issueName(R({annual: true, number: "1"})), "Saga Annual #1");
  assert.equal(issueName(R({series: null, number: null})), "A series removed since");
});

test("what a line adds", () => {
  assert.equal(readLine(R()), "24 pages");
  assert.equal(readLine(R({time: 3})), "24 pages · read 3 times now");
  assert.equal(readLine(R({time: 2, started: at(1)})), "24 pages · started 1 May · read twice now");
  assert.equal(readLine(R({by: "hand", pages: null, started: null})), "marked read by hand");
});

test("the year in numbers", () => {
  assert.deepEqual(tiles({reads: 1, pages: 1200, series: 1, again: 0, hand: 2}).map((t) => [t.label, t.value]),
    [["Comics read", "1"], ["Pages", "1,200"], ["Series", "1"], ["Read again", "0"]]);
});

test("a bar for each month, against the busiest", () => {
  const b = bars([4, 0, 1, 0, 0, 0, 0, 0, 0, 0, 0, 2]);
  assert.deepEqual([b.length, b[0], b[1], b[11]], [12, {name: "Jan", n: 4, high: 100, says: "January: 4 comics"},
    {name: "Feb", n: 0, high: 0, says: "February: 0 comics"}, {name: "Dec", n: 2, high: 50, says: "December: 2 comics"}]);
  assert.equal(bars(Array(12).fill(0))[0].high, 0);
});
