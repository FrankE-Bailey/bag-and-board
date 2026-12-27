import test from "node:test";
import assert from "node:assert/strict";
import {menuGroups, findFranchises, keepChoice, sameName} from "../../static/js/franchises.js";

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
