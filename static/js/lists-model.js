// Pure: words for reading lists and story arcs. No DOM.
import {rulesText} from "./mine-model.js";
export const GROUP_NAMES = {have: "Have", wanted: "Wanted", skipped: "Skipped", missing: "Not in catalogue"};
const plural = (n, w) => n + " " + w + (n === 1 ? "" : "s");

export function itemLabel(i) {
  if (i.series == null && i.number == null) return "No details yet";
  return (i.series || "?") + " #" + (i.number == null ? "?" : i.number);
}

// an issue's cover as a thumbnail; null for one the catalogue doesn't have
export const coverUrl = (i) => (i.comic_id ? "/api/cover/issue/" + encodeURIComponent(i.comic_id) + "/" + encodeURIComponent(i.issue_id) +
  "?annual=" + (i.annual ? 1 : 0) + "&size=thumb" : null);

export function countsText(items) {
  const c = {};
  for (const i of items) c[i.group] = (c[i.group] || 0) + 1;
  const parts = Object.keys(GROUP_NAMES).filter((g) => c[g]).map((g) => GROUP_NAMES[g] + " " + c[g]);
  return parts.length ? parts.join(" · ") : "Empty";
}

// whether a list follows a story arc or a franchise, so it isn't edited by hand
export const followed = (l) => !!(l.arc_id || l.franchise_id || l.smart);

const ROLES = {prologue: "Prologue", core: "Core", "tie-in": "Tie-in", epilogue: "Epilogue"};
export const roleText = (r) => ROLES[r] || "";
// the roles a list's issues have, in reading order's words
export const rolesIn = (items) => Object.keys(ROLES).filter((r) => items.some((i) => i.role === r));

// what bringing a reading order in did
export function broughtText(r) {
  const here = r.count === 1 ? (r.here ? "it's in your catalogue" : "it isn't in your catalogue yet")
    : r.here ? r.here + (r.here === 1 ? " is" : " are") + " in your catalogue" : "none are in your catalogue yet";
  return plural(r.count, "issue") + "; " + here + "." + (r.repeats ? " " + plural(r.repeats, "repeat") + (r.repeats === 1 ? " was" : " were") + " left out." : "");
}

// one of Metron's lists, in a line
export const foundText = (l) => [l.kind, l.from && "from " + l.from, l.rating && "rated " + Math.round(l.rating * 10) / 10 + " of 5"].filter(Boolean).join(" · ");

export function orderText(l) {
  if (l.smart) return rulesText(l.smart);
  if (l.source) return "the reading order from " + l.source.by;
  if (l.arc_id) return "ComicVine's reading order, refreshed monthly";
  return l.franchise_id ? "every issue by cover date, new ones added by themselves" : "your order";
}

// ComicVine writes an unknown date as 0000-00-00
export const dateText = (d) => (d && !d.startsWith("0000") ? d : "");

export function yearsText(items) {
  const years = items.map((i) => dateText(i.cover_date).slice(0, 4)).filter(Boolean).sort();
  const first = years[0], last = years[years.length - 1];
  return !first ? "" : first === last ? first : first + "–" + last;
}

// a list's issues by series, in its order; null when it jumps between them or has only one of each, so headings wouldn't help
export function seriesRuns(items) {
  const key = (i) => i.comic_id || i.volume_id || "name:" + i.series;
  const runs = [], seen = new Set();
  let last = null;
  for (const i of items) {
    const k = key(i);
    if (k === last) { runs[runs.length - 1].push(i); continue; }
    if (seen.has(k)) return null;
    seen.add(k);
    runs.push([i]);
    last = k;
  }
  return runs.length < items.length ? runs : null;
}

export function summaryText(l) {
  return (l.arc_id ? "Story arc · " : l.franchise_id ? "Franchise · " : l.smart ? "Fills itself · " : "") + plural(l.count, "issue") + " · " + l.have + " in the library";
}

export function wantResult(r) {
  const out = [r.wanted ? "Wanted " + plural(r.wanted, "issue") : "Nothing new to want"];
  if (r.added.length) out.push("added " + r.added.join(", "));
  if (r.no_details) out.push(plural(r.no_details, "issue") + " " + (r.no_details === 1 ? "has" : "have") + " no details yet (Get details first)");
  if (r.failed.length) out.push("couldn't add " + r.failed.join("; "));
  return out.join("; ");
}

// what's on the lists filled by hand, as comic_id -> the ids of its issues on one that are here (have) and of all (any)
export function listedBy(lists) {
  const on = new Map();
  for (const i of lists.flat()) {
    if (!i.comic_id) continue;
    if (!on.has(i.comic_id)) on.set(i.comic_id, {have: new Set(), any: new Set()});
    on.get(i.comic_id).any.add(i.issue_id);
    if (i.group === "have") on.get(i.comic_id).have.add(i.issue_id);
  }
  return on;
}
// how much of a series (have: issues here) is on a list: {on, state: none, some or all, says}
export function listState(on, comicId, have) {
  const n = on.has(comicId) ? on.get(comicId).have.size : 0;
  if (!n) return {on: 0, state: "none", says: "Not on a reading list"};
  if (n >= have) return {on: n, state: "all", says: have > 1 ? "All " + have + " of your issues are on a reading list" : "On a reading list"};
  return {on: n, state: "some", says: n + " of your " + have + " issues " + (n === 1 ? "is" : "are") + " on a reading list"};
}
