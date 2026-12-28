import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import {creditLabel, tagRows, roleText, newViewState, setOpen, TABS, ROLE_CHIPS, roleMatches, rolesNote, truncatedNote, bySeries, missingBySeries, stubRequests, pressText, MORE_TEXT, statusLines}
  from "../../static/js/explore.js";

test("tabs and chips", () => {
  assert.deepEqual(TABS.map((t) => t[0]), ["creators", "characters", "teams", "arcs", "franchises", "firsts"]);
  assert.deepEqual(TABS.map((t) => t[2]), ["person", "character", "team", "arc", null, null]);
  assert.deepEqual(ROLE_CHIPS.map((c) => c[0]),
    ["any", "writer", "artist", "penciler", "inker", "colorist", "letterer", "cover", "editor"]);
});

test("role chips", () => {
  assert.equal(roleMatches(["penciler"], "artist"), true);
  assert.equal(roleMatches(["inker"], "artist"), true);
  assert.equal(roleMatches(["artist"], "artist"), true);
  assert.equal(roleMatches(["inker"], "penciler"), false);
  assert.equal(roleMatches(["cover"], "artist"), false);
  assert.equal(roleMatches(["writer", "cover"], "cover"), true);
  assert.equal(roleMatches(null, "writer"), false);
  assert.equal(roleMatches(null, "any"), true);
  assert.equal(roleMatches([], "any"), true);
});

test("notes", () => {
  const r = (roles) => ({roles});
  assert.equal(rolesNote({have: Array(40).fill(r(null)), wanted: Array(8).fill(r(null)), skipped: [r(["writer"])], missing: []}),
               "48 issues without roles yet — about 20 min");
  assert.equal(rolesNote({have: [], wanted: [], skipped: [], missing: []}), "");
  assert.equal(rolesNote({have: [r([])], wanted: [], skipped: [], missing: []}), "");
  assert.equal(truncatedNote({listed: 200, issue_count: 300}, true), "ComicVine listed 200 of 300 issues");
  assert.equal(truncatedNote({listed: 300, issue_count: 300}, false), "");
  assert.equal(truncatedNote({listed: 0, issue_count: 300}, false), "");  // never fetched: the server says not truncated
  assert.equal(truncatedNote({listed: 0, issue_count: 300}), "");
  assert.equal(truncatedNote({listed: 200, issue_count: 300}, undefined), "");
});

test("grouping", () => {
  const rows = [{comic_id: "2", series: "Swamp Thing", year: 1972, number: "1"},
                {comic_id: "1", series: "batman", year: 1940, number: "2"},
                {comic_id: "1", series: "batman", year: 1940, number: "1"}];
  const g = bySeries(rows);
  assert.deepEqual(g.map((x) => x.series), ["batman", "Swamp Thing"]);
  assert.deepEqual(g[0].rows.map((x) => x.number), ["2", "1"]);  // the server's order inside a series is kept
  assert.equal(g[0].comic_id, "1");
  assert.equal(g[0].year, 1940);
  assert.deepEqual(bySeries([]), []);

  const stub = (vid, name, n) => ({volume_id: vid, volume_name: name, number: n, int_number: +n, cover_date: null, name: null});
  const m = missingBySeries([
    {issue_id: "10", stub: stub("9", "Zatanna", "1")}, {issue_id: "11", stub: null},
    {issue_id: "12", stub: stub("5", "Alpha Flight", "2")}, {issue_id: "13", stub: stub("5", "Alpha Flight", "1")},
    {issue_id: "14", stub: {volume_id: null, volume_name: null, number: null, int_number: null, cover_date: null, name: null}}]);
  assert.deepEqual(m.series.map((s) => s.name), ["Alpha Flight", "Zatanna"]);
  assert.deepEqual(m.series[0].rows.map((r) => r.issue_id), ["12", "13"]);
  assert.equal(m.series[0].volume_id, "5");
  assert.equal(m.unknown, 2);     // no stub, and a stub with nothing in it: both "no details"
  assert.equal(m.unfetched, 1);   // only the first needs a request
});

test("tag bar rows", () => {
  const rows = tagRows({
    people: [{entity_id: "1", name: "Gerard Way", count: 6, roles: ["writer"]},
             {entity_id: "2", name: "", count: 3, roles: ["artist", "cover", "inker"]},
             {entity_id: "3", name: "Dave Stewart", count: 6, roles: []}],
    characters: [], teams: [{entity_id: "7", name: "Umbrella Academy", count: 6}],
    arcs: [{entity_id: "9", name: "Dallas", count: 6}],
    firsts: [{kind: "character", entity_id: "5", name: "Hazel", issue_id: "i1", number: "1", annual: false},
             {kind: "team", entity_id: "8", name: "", issue_id: "i2", number: "1", annual: true}]});
  assert.deepEqual(rows.map((r) => r.title), ["Creators", "Teams", "Story arcs", "First appearances"]);
  assert.deepEqual(rows[0].items.map((t) => t.text), ["Gerard Way · writer (6)", "ComicVine 2 · artist, cover (3)", "Dave Stewart (6)"]);
  assert.deepEqual(rows[0].items[0], {kind: "person", id: "1", text: "Gerard Way · writer (6)", title: "In 6 issues of this series"});
  assert.deepEqual(rows[2].items[0].kind, "arc");
  assert.deepEqual(rows[3].items.map((t) => [t.kind, t.text]), [["character", "Hazel · #1"], ["team", "ComicVine 8 · Annual #1"]]);
  assert.equal(rows[3].items[0].title, "Character, first appeared in #1");
  assert.deepEqual(tagRows(null), []);
  assert.deepEqual(tagRows({people: [], characters: [], teams: [], arcs: [], firsts: []}), []);
});

test("first appearances status line", () => {
  assert.deepEqual(statusLines({firsts: {todo: 4426}}), ["First appearances: 4426 characters, teams and arcs to look up"]);
  assert.deepEqual(statusLines({firsts: {todo: 0}}), ["First appearances: all looked up"]);
});

test("credit labels", () => {
  assert.equal(creditLabel({name: "Alan Moore", count: 12}), "Alan Moore (12)");
});

test("role text", () => {
  assert.equal(roleText(null), "role unknown");
  assert.equal(roleText(["writer", "cover"]), "writer, cover");
  assert.equal(roleText([]), "");
});

test("view state survives a rebuild", () => {
  const s = newViewState();
  assert.deepEqual(s, {chip: "any", showMissing: false, open: {have: true, wanted: true, skipped: false}});
  setOpen(s, "skipped", true); setOpen(s, "have", false); setOpen(s, "bogus", true);
  assert.deepEqual(s.open, {have: false, wanted: true, skipped: true});
});

test("stub requests", () => {
  assert.equal(stubRequests(1000), 10);
  assert.equal(stubRequests(1), 1);
  assert.equal(stubRequests(0), 0);
  assert.equal(stubRequests(101), 2);
});

test("one press asks for at most 10 requests", () => {
  assert.equal(pressText(1), "about 1 request");
  assert.equal(pressText(1000), "about 10 requests");
  assert.equal(pressText(1001), "up to 10 requests");   // the server stops at 10; Show more carries on
  assert.equal(pressText(25456), "up to 10 requests");
  assert.equal(MORE_TEXT, "Show more (up to 10 requests)");
});

test("status lines", () => {
  const b = (u) => ({used: u, left: 180 - u, per_hour: 180});
  assert.deepEqual(statusLines({budgets: {buckets: {issue: b(12), volume: b(95), search: b(0)}, resume: null},
                                volume_pass: {running: true, done: 412, total: 1300, due: 888, failed: 3, no_volume_id: [{}, {}], estimate_hours: 8.9}}),
    ["ComicVine this hour: issues 12/180 · series 95/180",
     "Series descriptions and credits: 412 of 1300 series · about 9 h to go · 3 failed, retried tomorrow · 2 series have no ComicVine id"]);
  assert.deepEqual(statusLines({budgets: {buckets: {issue: b(0)}, resume: "14:05"}, volume_pass: {running: false, done: 1300, total: 1300, due: 0, failed: 0, no_volume_id: []}}),
    ["ComicVine this hour: nothing used yet", "ComicVine asked us to slow down; resuming at 14:05", "Series descriptions and credits: all 1300 series · paused"]);
  assert.deepEqual(statusLines({budgets: null, volume_pass: null}), []);
  assert.deepEqual(statusLines(null), []);
});

test("a stub of nulls reads as no details, never null", async () => {
  const {stubLabel} = await import("../../static/js/explore.js");
  const nothing = {volume_id: null, volume_name: null, number: null, int_number: null, cover_date: null, name: null};
  assert.equal(stubLabel(nothing), "no details");
  assert.equal(stubLabel(null), "no details");
  assert.equal(stubLabel({volume_name: "Alpha Flight", number: "2", name: "Wings"}), "Alpha Flight #2 · Wings");
  assert.ok(!/null|undefined/.test(stubLabel({volume_name: "X", number: null})));
});

test("no innerHTML anywhere in the pages", () => {
  const hits = [];
  const walk = (d) => {
    for (const f of fs.readdirSync(d, {withFileTypes: true})) {
      const p = path.join(d, f.name);
      if (f.isDirectory()) walk(p);
      else if (f.name.endsWith(".js") && fs.readFileSync(p, "utf8").includes("innerHTML")) hits.push(p);
    }
  };
  walk(new URL("../../static/js", import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, "$1"));
  assert.deepEqual(hits, []);
});

test("an unknown ComicVine count is never shown as 0 issues", async () => {
  const {countText, truncatedNote} = await import("../../static/js/explore.js");
  assert.equal(countText(1), "1 issue");
  assert.equal(countText(25456), "25456 issues");
  for (const n of [null, undefined, 0]) assert.equal(countText(n), "issue count unknown");
  assert.equal(truncatedNote({listed: 200, issue_count: null}, true), "");
  assert.equal(truncatedNote({listed: 200, issue_count: 0}, true), "");
});

test("the ComicVine search names the tab's kind, so the Arcs tab uses the arc search", () => {
  const src = fs.readFileSync(new URL("../../static/js/views/explore.js", import.meta.url), "utf8");
  assert.match(src, /api\("\/api\/explore\/search-cv", \{q: box\.value\.trim\(\), kind: k\}\)/);
  assert.ok(!src.includes('plural(x.issue_count || 0'));
});
