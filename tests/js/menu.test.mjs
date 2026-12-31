import test from "node:test";
import assert from "node:assert/strict";
import {MENU, placeOf, counts, seenNow, fresh, target, healthPills} from "../../static/js/menu.js";
import {VIEWS} from "../../static/js/route.js";

test("eight buttons, and every page has its place", () => {
  assert.deepEqual(MENU.map((m) => m.text), ["Dashboard", "Library", "Reading", "Releases", "Explore", "Wanted", "Upkeep", "Settings"]);
  for (const v of [...VIEWS, "variants-of"].filter((v) => v !== "read")) assert.ok(placeOf(v).item, v);
  const at = (v) => { const p = placeOf(v); return p.item && [p.item.text, p.tab && p.tab.text]; };
  assert.deepEqual(["library", "series", "variants-of", "extra-covers", "connecting", "variants"].map(at),
    [["Library", "Series"], ["Library", "Series"], ["Library", "Series"], ["Library", "Variants"], ["Library", "Variants"], ["Library", "Variants"]]);
  assert.deepEqual(["all", "find-variants", "auto-log", "better-copies", "diary", "home"].map(at),
    [["Wanted", "Wanted"], ["Wanted", "Wanted"], ["Wanted", "Download log"], ["Upkeep", "Damaged"], ["Reading", "Diary"], ["Dashboard", null]]);
  assert.equal(at("read"), null);
});

test("what waits on each tab; a report that didn't load leaves its count out", () => {
  const got = counts({library: {unmatched: 399, duplicates: 3}, waiting: {bundles: 0, variants: 10, damaged: 109}, dead: {issues: [1, 2]}, drop: {waiting: ["a"]}});
  assert.deepEqual(got, {unmatched: 400, duplicates: 3, damaged: 109, bundles: 0, variants: 10, "dead-ends": 2});
  assert.deepEqual(counts({library: null, waiting: null, dead: null, drop: null}), {});
  assert.deepEqual(counts({library: {unmatched: 5, duplicates: 0}, drop: null}), {unmatched: 5, duplicates: 0});
});

test("the red number is what came since each Upkeep page was last opened", () => {
  let seen = seenNow({}, {unmatched: 399, damaged: 109, "dead-ends": 4}, "home");
  assert.deepEqual(seen, {unmatched: 399, damaged: 109});  // the first time, nothing is new; only Upkeep's pages count
  assert.deepEqual(fresh(seen, {unmatched: 399, damaged: 109}), {});
  assert.deepEqual(fresh(seen, {unmatched: 401, damaged: 110, "dead-ends": 9}), {unmatched: 2, damaged: 1});
  seen = seenNow(seen, {unmatched: 401, damaged: 110}, "unmatched");  // Import is open
  assert.deepEqual(fresh(seen, {unmatched: 401, damaged: 110}), {damaged: 1});
  seen = seenNow(seen, {unmatched: 350, damaged: 110}, "home");  // some were sorted out: the next one is new again
  assert.deepEqual(fresh(seen, {unmatched: 351, damaged: 110}), {unmatched: 1, damaged: 1});
  assert.deepEqual(seenNow(seen, {}, "home"), seen);  // nothing loaded: nothing forgotten
});

test("Upkeep opens on what's new, or its first page", () => {
  const up = MENU.find((m) => m.text === "Upkeep");
  assert.equal(target(up, {}), "unmatched");
  assert.equal(target(up, {damaged: 1, bundles: 4}), "damaged");
  assert.equal(target(MENU[0], {}), "home");
});

test("the connections in one word, or the ones with a problem", () => {
  const ok = {catalogue: "ok", airdcpp: "ok", sources: {dc: "ok", easynews: "ok", usenet: "off", soulseek: "ok"}};
  assert.deepEqual(healthPills(ok), [{cls: "ok", text: "All connected", title: "Catalogue, AirDC++, Easynews, Soulseek"}]);
  assert.deepEqual(healthPills({...ok, sources: {...ok.sources, easynews: "login_failed", soulseek: "connecting"}}).map((p) => [p.cls, p.text]),
    [["bad", "Easynews: login failed"], ["", "Soulseek: connecting"]]);
  assert.deepEqual(healthPills({catalogue: "server not reachable", airdcpp: "?"}).map((p) => p.text), ["Bag & Board isn't answering"]);
  assert.deepEqual(healthPills({catalogue: "locked", airdcpp: "ok", sources: {dc: "ok"}}).map((p) => p.text), ["Catalogue: error"]);
  assert.deepEqual(healthPills({catalogue: "ok", airdcpp: "unreachable", sources: {dc: "off", easynews: "off"}}).map((p) => p.text), ["No sources on"]);
});
