import test from "node:test";
import assert from "node:assert/strict";
import {parse, href, VIEWS} from "../../static/js/route.js";

test("every route round-trips", () => {
  const cases = [
    ["home", {}], ["library", {}], ["library", {add: "Saga"}], ["series", {id: "796"}], ["wanted", {}], ["all", {}], ["upgrade", {}], ["dead-ends", {}],
    ["unmatched", {}], ["duplicates", {}], ["variants", {}], ["extra-covers", {}], ["connecting", {}], ["bundles", {}], ["damaged", {}], ["better-copies", {series: "796", issues: "a2"}], ["connecting", {comic: "796", issue: "a2"}], ["rename", {}], ["rename", {comic_id: "796"}],
    ["history", {}], ["auto-log", {}], ["wanted", {series: "796", look: "1"}], ["settings", {}],
    ["releases", {}], ["releases", {week: "2026-12-21"}],
    ["explore", {}], ["explore", {tab: "arcs"}], ["explore", {kind: "person", id: "1234"}], ["explore", {kind: "franchise", id: "star-trek"}],
    ["wanted", {series: "796", issues: "1,2"}], ["series", {id: "a b/c"}], ["find-variants", {series: "796", issues: "9"}],
    ["lists", {}], ["lists", {id: "3"}], ["pile", {}], ["keys", {}], ["diary", {}], ["diary", {year: "2026"}], ["read", {key: "a/b c"}], ["read", {key: "k3", issue: "a4"}],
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

test("explore addresses", () => {
  assert.deepEqual(parse("#/explore?kind=person&id=1234"), {view: "explore", params: {kind: "person", id: "1234"}});
  assert.equal(href("explore", {tab: "creators"}), "#/explore?tab=creators");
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

test("variant view route", () => {
  assert.deepEqual(parse("#/series/A/variants?issue=a2&annual=0"), {view: "variants-of", params: {id: "A", issue: "a2", annual: "0"}});
  assert.equal(href("variants-of", {id: "A", issue: "a2", annual: "0"}), "#/series/A/variants?issue=a2&annual=0");
  assert.deepEqual(parse(href("variants-of", {id: "A b", issue: "x/1", annual: "1"})),
                   {view: "variants-of", params: {id: "A b", issue: "x/1", annual: "1"}});
});

test("settings groups have their own addresses", () => {
  assert.equal(href("settings", {group: "connections"}), "#/settings/connections");
  assert.deepEqual(parse("#/settings/backups"), {view: "settings", params: {group: "backups"}});
  assert.deepEqual(parse(href("settings", {group: "library"})), {view: "settings", params: {group: "library"}});
  assert.equal(href("settings"), "#/settings");
});

test("the library can open Add series with a name", () => {
  assert.deepEqual(parse("#/library?add=Warhammer%2040%2C000%20-%20Sisters"), {view: "library", params: {add: "Warhammer 40,000 - Sisters"}});
  assert.deepEqual(parse("#/?add=Saga"), {view: "library", params: {add: "Saga"}});  // older links still open it
  assert.deepEqual(parse(href("library", {add: "Saga & Co"})), {view: "library", params: {add: "Saga & Co"}});
  assert.deepEqual(parse("#/"), {view: "home", params: {}});  // the dashboard
});
