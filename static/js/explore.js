// Pure helpers for the Explore page: no DOM. The numbers are the server's; this only groups and formats them.
import {estimateText} from "./filing.js";

export const TABS = [["creators", "Creators", "person"], ["characters", "Characters", "character"],
                     ["teams", "Teams", "team"], ["arcs", "Arcs", "arc"],
                     ["franchises", "Franchises", null], ["firsts", "First appearances", null]];
export const ROLE_CHIPS = [["any", "Any"], ["writer", "Writer"], ["artist", "Artist"], ["penciler", "Penciler"],
                           ["inker", "Inker"], ["colorist", "Colorist"], ["letterer", "Letterer"], ["cover", "Cover"],
                           ["editor", "Editor"]];
const BUCKETS = [["issue", "issues"], ["volume", "series"], ["person", "creators"], ["character", "characters"],
                 ["team", "teams"], ["story_arc", "arcs"], ["search", "searches"], ["other", "other"]];
const ROLES_PER_HOUR = 160;  // issue details ComicVine lets us fetch in an hour, as the server's estimate assumes
const STUBS_PER_REQUEST = 100;  // the server's STUB_BATCH
const STUB_PRESS = 10;  // the server's STUB_PRESS: requests one press of Show sends at most

// artist is the chip for the art in general: artist, penciler or inker. The others match exactly.
export function roleMatches(roles, chip) {
  if (chip === "any") return true;
  if (!Array.isArray(roles)) return false;
  if (chip === "artist") return roles.some((r) => r === "artist" || r === "penciler" || r === "inker");
  return roles.includes(chip);
}

export function rolesNote(groups) {
  let n = 0;
  for (const k of ["have", "wanted", "skipped"]) for (const r of (groups && groups[k]) || []) if (r.roles == null) n++;
  return n ? `${n} issue${n === 1 ? "" : "s"} without roles yet — ${estimateText(n / ROLES_PER_HOUR)}` : "";
}

// the server decides whether the list was cut short (it has to have been fetched); this only words it
export function truncatedNote(entity, truncated) {
  const e = entity || {};
  return truncated === true && e.issue_count > 0 ? `ComicVine listed ${e.listed} of ${e.issue_count} issues` : "";
}

// a ComicVine search result's count: ComicVine gives none for creators, teams and arcs, which is unknown, not 0
export function countText(n) {
  return typeof n === "number" && n > 0 ? `${n} issue${n === 1 ? "" : "s"}` : "issue count unknown";
}

// what an issue's badge says about its roles: null means its details haven't arrived yet
export function roleText(roles) {
  if (roles == null) return "role unknown";
  return roles.join(", ");
}

// the view state an entity page keeps while it rebuilds (after a fetch, a chip click): which groups are open, the chip
export function newViewState() { return {chip: "any", showMissing: false, open: {have: true, wanted: true, skipped: false}}; }
export function setOpen(state, group, open) { if (group in state.open) state.open[group] = !!open; return state; }

const byName = (a, b) => {
  const x = (a || "").toLowerCase(), y = (b || "").toLowerCase();
  return x < y ? -1 : x > y ? 1 : 0;
};

// rows in the server's order, grouped by series (a series' rows keep their order); series by name
export function bySeries(rows) {
  const by = new Map();
  for (const r of rows || []) {
    if (!by.has(r.comic_id)) by.set(r.comic_id, {comic_id: r.comic_id, series: r.series, year: r.year, rows: []});
    by.get(r.comic_id).rows.push(r);
  }
  return [...by.values()].sort((a, b) => byName(a.series, b.series) || (a.comic_id < b.comic_id ? -1 : 1));
}

const hasStub = (s) => !!s && (s.volume_id != null || s.volume_name != null);

// ids outside the catalogue, by their series. unknown: ids with no usable record; unfetched: those never asked for
export function missingBySeries(missing) {
  const by = new Map();
  let unknown = 0, unfetched = 0;
  for (const m of missing || []) {
    if (!hasStub(m.stub)) { unknown++; if (!m.stub) unfetched++; continue; }
    const key = m.stub.volume_id != null ? "v" + m.stub.volume_id : "n" + m.stub.volume_name;
    if (!by.has(key)) by.set(key, {volume_id: m.stub.volume_id, name: m.stub.volume_name, rows: []});
    by.get(key).rows.push(m);
  }
  const series = [...by.values()].sort((a, b) => byName(a.name, b.name));
  return {series, unknown, unfetched};
}

export function stubRequests(n) { return n > 0 ? Math.ceil(n / STUBS_PER_REQUEST) : 0; }

// what one press costs for n ids without records: the server stops at STUB_PRESS requests
export function pressText(n) {
  const r = stubRequests(n);
  return r > STUB_PRESS ? "up to " + STUB_PRESS + " requests" : "about " + r + (r === 1 ? " request" : " requests");
}
export const MORE_TEXT = "Show more (up to " + STUB_PRESS + " requests)";

// "Alpha Flight #2 · Wings"; a record with nothing in it is "no details"
export function stubLabel(stub) {
  if (!hasStub(stub) && !(stub && (stub.number != null || stub.name != null))) return "no details";
  const head = [stub.volume_name, stub.number != null ? "#" + stub.number : null].filter(Boolean).join(" ");
  return [head, stub.name].filter(Boolean).join(" · ") || "no details";
}

export function creditLabel(c) { return `${c.name} (${c.count})`; }

// the series page's tag bar: one row per kind with something in it, each tag linking to Explore
const KIND_WORD = {person: "Person", character: "Character", team: "Team", arc: "Story arc"};
export function tagRows(t) {
  if (!t) return [];
  const nm = (x) => x.name || "ComicVine " + x.entity_id;
  const counted = (x, kind) => ({kind, id: x.entity_id, title: `In ${x.count} ${x.count === 1 ? "issue" : "issues"} of this series`});
  const person = (x) => ({...counted(x, "person"),
    text: (x.roles || []).length ? `${nm(x)} · ${x.roles.slice(0, 2).join(", ")} (${x.count})` : creditLabel({name: nm(x), count: x.count})});
  const plain = (kind) => (x) => ({...counted(x, kind), text: creditLabel({name: nm(x), count: x.count})});
  const first = (x) => {
    const where = (x.annual ? "Annual #" : "#") + x.number;
    return {kind: x.kind, id: x.entity_id, text: `${nm(x)} · ${where}`, title: `${KIND_WORD[x.kind] || "Entity"}, first appeared in ${where}`};
  };
  return [["Creators", t.people, person], ["Characters", t.characters, plain("character")], ["Teams", t.teams, plain("team")],
          ["Story arcs", t.arcs, plain("arc")], ["First appearances", t.firsts, first]]
    .filter(([, list]) => (list || []).length)
    .map(([title, list, make]) => ({title, items: list.map(make)}));
}

export function statusLines(s) {
  const out = [];
  if (!s) return out;
  const b = s.budgets;
  if (b) {
    const used = BUCKETS.filter(([k]) => ((b.buckets || {})[k] || {}).used > 0)
      .map(([k, label]) => `${label} ${b.buckets[k].used}/${b.buckets[k].per_hour}`);
    out.push("ComicVine this hour: " + (used.length ? used.join(" · ") : "nothing used yet"));
    if (b.resume) out.push("ComicVine asked us to slow down; resuming at " + b.resume);
  }
  const v = s.volume_pass;
  if (v) {
    const parts = [v.done >= v.total ? `all ${v.total} series` : `${v.done} of ${v.total} series`];
    if (!v.running) parts.push("paused");
    else if (v.due > 0) parts.push(estimateText(v.estimate_hours) + " to go");
    if (v.failed > 0) parts.push(`${v.failed} failed, retried tomorrow`);
    const n = (v.no_volume_id || []).length;
    if (n) parts.push(n === 1 ? "1 series has no ComicVine id" : `${n} series have no ComicVine id`);
    out.push("Series descriptions and credits: " + parts.join(" · "));
  }
  const f = s.firsts;
  if (f) out.push(f.todo > 0 ? `First appearances: ${f.todo} characters, teams and arcs to look up` : "First appearances: all looked up");
  return out;
}
