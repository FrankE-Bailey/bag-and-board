import test from "node:test";
import assert from "node:assert/strict";
import {menuGroups, findFranchises, keepChoice, sameName, explorerGroups, groupByFranchise, franchiseSummary, byYear, parseWords} from "../../static/js/franchises.js";

const f = (id, name, kind = "franchise") => ({id, name, kind, count: 1});
const list = [f("x-men", "X-Men", "hero"), f("star-wars", "Star Wars"), f("the-flash", "The Flash", "hero"),
              f("elric", "Élric"), f("star-trek", "Star Trek"), f("all-star", "All Star", "hero")];
const ids = (l) => l.map((x) => x.id);

test("menuGroups: franchises, then hero families, each by name", () => {
  const g = menuGroups(list);
  assert.deepEqual(g.map((x) => x.label), ["Franchises", "Hero families"]);
  assert.deepEqual(ids(g[0].items), ["elric", "star-trek", "star-wars"]);
  assert.deepEqual(ids(g[1].items), ["all-star", "the-flash", "x-men"]);
  assert.deepEqual(menuGroups([list[0]]).map((x) => x.label), ["Hero families"]);
  assert.deepEqual(menuGroups([]), []);
  assert.deepEqual(menuGroups(undefined), []);
});

test("findFranchises: names that start with the text first, those in skip left out", () => {
  assert.deepEqual(ids(findFranchises(list, "trek", new Set())), ["star-trek"]);
  assert.deepEqual(ids(findFranchises(list, " STAR ", new Set())), ["star-trek", "star-wars", "all-star"]);
  assert.deepEqual(ids(findFranchises(list, "star", new Set(["star-trek"]))), ["star-wars", "all-star"]);
  assert.deepEqual(ids(findFranchises(list, "elr", new Set())), ["elric"]);
  assert.deepEqual(findFranchises(list, "", new Set()), []);
  assert.equal(findFranchises(Array.from({length: 30}, (_, i) => f("s" + i, "Star " + i)), "star", new Set()).length, 12);
});

test("other spellings find the same franchise", () => {
  const more = [f("spider-man", "Spider-Man", "hero"), f("gi-joe", "G.I. Joe"), f("locke-key", "Locke & Key"), ...list];
  const first = (q) => ids(findFranchises(more, q, new Set()))[0];
  assert.deepEqual(["spiderman", "x men", "gi joe", "star-trek", "locke and key", "flash", "the flash"].map(first),
                   ["spider-man", "x-men", "gi-joe", "star-trek", "locke-key", "the-flash", "the-flash"]);
  assert.equal(sameName("Spiderman"), sameName("Spider-Man"));
  assert.equal(sameName("The Batman"), sameName("Batman"));
  assert.notEqual(sameName("ドラゴン Z"), sameName("ワンピース Z"));
  assert.equal(findFranchises(more, "!!", new Set()).length, 0);
});

test("keepChoice drops a franchise that no longer has any series", () => {
  assert.equal(keepChoice("", list), "");
  assert.equal(keepChoice("none", list), "none");
  assert.equal(keepChoice("star-trek", list), "star-trek");
  assert.equal(keepChoice("gone", list), "");
  assert.equal(keepChoice(undefined, list), "");
});

test("the Explore list: ones with series or made by hand, ones without, and the ones switched off", () => {
  const f = (id, kind, count, more) => ({id, name: id, kind, count, on: true, hidden: false, own: false, ...more});
  const list = [f("star-trek", "franchise", 7), f("batman", "hero", 4), f("alf", "franchise", 0), f("mine", "franchise", 0, {own: true}),
    f("dracula", "franchise", 0, {on: false}), f("oz", "franchise", 1, {on: false}), f("thor", "hero", 2, {on: false, hidden: true})];
  const {groups, empty, off} = explorerGroups(list);
  assert.deepEqual(groups.map((g) => [g.label, g.items.map((x) => x.id)]),
    [["Franchises", ["mine", "oz", "star-trek"]], ["Hero families", ["batman"]]]);
  assert.deepEqual(empty.map((x) => x.id), ["alf"]);  // still there to be found: switching one on mustn't lose it
  assert.deepEqual(off.map((x) => x.id), ["dracula", "thor"]);
});

test("a franchise's summary", () => {
  const r = (publisher, have, total, wanted) => ({publisher, have, total, wanted});
  assert.deepEqual(franchiseSummary([r("IDW", 2, 5, 1), r("DC", 1, 1, 0), r("IDW", 3, 4, 2), r(null, 0, 1, 0)]),
    {series: 4, publishers: [["IDW", 2], ["DC", 1]], have: 6, total: 11, wanted: 3});
  assert.deepEqual(franchiseSummary([]), {series: 0, publishers: [], have: 0, total: 0, wanted: 0});
});

test("a franchise's series by year, none last", () => {
  const rows = [{name: "C", year: null}, {name: "B", year: "1989"}, {name: "A", year: "1989"}, {name: "D", year: "1967"}];
  assert.deepEqual(byYear(rows).map((r) => r.name), ["D", "A", "B", "C"]);
});

test("title words as typed", () => {
  assert.deepEqual(parseWords(" Moomin, Snufkin\n\nMoomin\n Little  My ,"), ["Moomin", "Snufkin", "Little My"]);
  assert.deepEqual(parseWords("  "), []);
});

test("grouped by franchise", () => {
  const trek = {id: "star-trek", name: "Star Trek", kind: "franchise"}, alien = {id: "alien", name: "Alien", kind: "franchise"},
    lantern = {id: "green-lantern", name: "Green Lantern", kind: "hero"};
  const rows = [{name: "Saga", franchises: []}, {name: "Star Trek/Green Lantern", franchises: [lantern, trek]},
    {name: "Aliens", franchises: [alien]}, {name: "Star Trek", franchises: [trek]}, {name: "Old row"}];
  const shape = (gs) => gs.map((g) => [g.id, g.name, g.kind, g.rows.map((r) => r.name)]);
  assert.deepEqual(shape(groupByFranchise(rows)), [
    ["alien", "Alien", "franchise", ["Aliens"]], ["star-trek", "Star Trek", "franchise", ["Star Trek/Green Lantern", "Star Trek"]],
    ["green-lantern", "Green Lantern", "hero", ["Star Trek/Green Lantern"]], ["none", "No franchise", null, ["Saga", "Old row"]]]);
  assert.deepEqual(groupByFranchise(rows, "star-trek").map((g) => g.id), ["star-trek"]);
  assert.deepEqual(groupByFranchise(rows, "none").map((g) => g.id), ["none"]);
  assert.deepEqual(groupByFranchise([]), []);
});

test("the picker leaves out ones switched off, and finds a renamed one by either name", () => {
  const list = [{id: "a", name: "Trek", shipped_name: "Star Trek"}, {id: "b", name: "Star Wars", hidden: true}];
  assert.deepEqual(findFranchises(list, "star", new Set()).map((f) => f.id), ["a"]);
  assert.deepEqual(findFranchises(list, "trek", new Set()).map((f) => f.id), ["a"]);
});
