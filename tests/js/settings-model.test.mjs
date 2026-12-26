import test from "node:test";
import assert from "node:assert/strict";
import {GROUPS, groupOf, settingsPatch, lines, folders, sameJson} from "../../static/js/settings-model.js";

test("six groups, Connections first", () => {
  assert.deepEqual(GROUPS.map((g) => g.id), ["connections", "searching", "library", "comicvine", "display", "notifications", "backups"]);
  assert.equal(groupOf("backups").title, "Backups");
  assert.equal(groupOf("nonsense").id, "connections");
  assert.equal(groupOf(undefined).id, "connections");
  const keys = GROUPS.flatMap((g) => g.keys);
  assert.equal(new Set(keys).size, keys.length);  // every setting lives in one group
  for (const k of ["rules", "naming", "import_auto", "dups_auto", "start_dashboard", "variant_sources", "fetch_details", "releases_hidden_publishers", "display", "backup_dir"]) {
    assert.ok(keys.includes(k), k);
  }
});

test("a patch holds only the group's changed settings", () => {
  const saved = {naming: "{series}", import_auto: true, variant_sources: ["a"], rules: [{label: "x", score: 1}]};
  const draft = {naming: "{series} {number}", import_auto: true, variant_sources: ["a"], rules: [{label: "x", score: 2}]};
  assert.deepEqual(settingsPatch(saved, draft, ["naming", "import_auto", "variant_sources"]), {naming: "{series} {number}"});
  assert.deepEqual(settingsPatch(saved, draft, ["rules"]), {rules: [{label: "x", score: 2}]});
  assert.deepEqual(settingsPatch(saved, saved, ["naming", "rules"]), {});
});

test("lists typed as text", () => {
  assert.deepEqual(lines(" Marvel \n\n  DC\n"), ["Marvel", "DC"]);
  assert.deepEqual(lines(""), []);
  assert.deepEqual(folders(["q:\\a", "  ", ""]), ["q:\\a"]);
});

test("sameJson ignores unset values", () => {
  assert.ok(sameJson({a: 1, b: undefined}, {a: 1}));
  assert.ok(!sameJson({a: 1, b: ""}, {a: 1}));
});
