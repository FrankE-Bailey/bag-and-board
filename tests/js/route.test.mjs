import test from "node:test";
import assert from "node:assert/strict";
import {parse, href, VIEWS} from "../../static/js/route.js";

test("every route round-trips", () => {
  const cases = [
    ["home", {}], ["series", {id: "796"}], ["wanted", {}], ["all", {}], ["upgrade", {}], ["dead-ends", {}],
    ["unmatched", {}], ["duplicates", {}], ["variants", {}], ["rename", {}], ["rename", {comic_id: "796"}],
    ["history", {}], ["settings", {}], ["convert", {}],
    ["wanted", {series: "796", issues: "1,2"}], ["series", {id: "a b/c"}],
  ];
  for (const [view, params] of cases) {
    const h = href(view, params);
    assert.ok(h.startsWith("#/"), h);
    assert.deepEqual(parse(h), {view, params}, h);
  }
  assert.deepEqual(new Set(cases.map((c) => c[0])), new Set(VIEWS));
});

test("hrefs", () => {
  assert.equal(href("home"), "#/");
  assert.equal(href("series", {id: "796"}), "#/series/796");
  assert.equal(href("wanted", {series: "796", issues: "1,2"}), "#/wanted?series=796&issues=1%2C2");
  assert.equal(href("wanted", {series: null, issues: ""}), "#/wanted");
});

test("unknown routes go home", () => {
  for (const h of ["", "#", "#/", "#/nope", "#/series", "#/series/1/2", "#/wanted/x", "#/%E0%A4%A", "garbage"]) {
    assert.deepEqual(parse(h), {view: "home", params: {}}, h);
  }
});

test("params are decoded", () => {
  assert.deepEqual(parse("#/series/a%20b%2Fc"), {view: "series", params: {id: "a b/c"}});
  assert.deepEqual(parse("#/wanted?series=7&issues=1%2C2"), {view: "wanted", params: {series: "7", issues: "1,2"}});
  assert.deepEqual(parse("/upgrade"), {view: "upgrade", params: {}});
});
