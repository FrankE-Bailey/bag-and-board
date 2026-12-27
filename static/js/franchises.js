// Pure: franchises (Star Trek) and hero families (Batman) as the pages list them. No DOM.
import {fold} from "./shelf.js";

export const KINDS = [["franchise", "Franchise", "Franchises"], ["hero", "Hero family", "Hero families"]];

const sortName = (f) => fold(f.name).replace(/^the /, "");
const byName = (a, b) => sortName(a).localeCompare(sortName(b));

// the Library menu's headings, each with its entries by name; one with none is left out
export function menuGroups(list) {
  return KINDS.map(([kind, , label]) => ({label, items: (list || []).filter((f) => f.kind === kind).sort(byName)}))
    .filter((g) => g.items.length);
}

// what two spellings of one name share (Spiderman and Spider-Man, Flash and The Flash), as franchises.same_name does;
// a name in another script is compared as it is
export function sameName(name) {
  const s = fold(name).trim();
  if (/[^\x00-\x7f]/.test(s.replace(/[^\p{L}]/gu, ""))) return s;
  return s.replace(/&/g, " and ").replace(/['’`´.]/g, "").replace(/[^a-z0-9]+/g, " ").trim().replace(/^the /, "").replace(/ /g, "");
}

// whether a name typed for a franchise means this one: by the name it has or the one it came with
export function goesBy(f, name) {
  return [f.name, f.shipped_name || f.name].some((n) => sameName(n) === sameName(name));
}

// the picker's suggestions for what was typed, names that start with it first; one switched off isn't offered
export function findFranchises(list, q, skip) {
  const want = sameName(q);
  if (!want) return [];
  const starts = (f) => (sameName(f.name).startsWith(want) ? 0 : 1);
  return list.filter((f) => !skip.has(f.id) && !f.hidden && [f.name, f.shipped_name || ""].some((n) => sameName(n).includes(want)))
    .sort((a, b) => starts(a) - starts(b) || byName(a, b)).slice(0, 12);
}

// a remembered menu choice, unless no series is in that franchise any more
export function keepChoice(id, list) {
  return id === "none" || (list || []).some((f) => f.id === id) ? id : "";
}

// Explore's list: the menu's headings with the ones that have series or were made by hand; the other ones that are on,
// with no series; and the ones switched off
export function explorerGroups(list) {
  const shown = (f) => !f.hidden && (f.count > 0 || (f.own && f.on));
  return {groups: menuGroups(list.filter(shown)), empty: list.filter((f) => f.on && !shown(f)).sort(byName),
          off: list.filter((f) => !f.on && !shown(f)).sort(byName)};
}

// the Library grouped: each franchise by name, each hero family, then the series in neither; a series in several is under
// each. only: the Franchise menu's choice, which leaves just that group
export function groupByFranchise(rows, only) {
  const groups = new Map(), rest = {id: "none", name: "No franchise", kind: null, rows: []};
  for (const r of rows) {
    if (!(r.franchises || []).length) rest.rows.push(r);
    for (const f of r.franchises || []) {
      if (!groups.has(f.id)) groups.set(f.id, {...f, rows: []});
      groups.get(f.id).rows.push(r);
    }
  }
  const all = KINDS.flatMap(([kind]) => [...groups.values()].filter((g) => g.kind === kind).sort(byName));
  return [...all, ...(rest.rows.length ? [rest] : [])].filter((g) => !only || g.id === only);
}

export function franchiseSummary(rows) {
  const publishers = new Map(), sum = (k) => rows.reduce((n, r) => n + (r[k] || 0), 0);
  for (const r of rows) if (r.publisher) publishers.set(r.publisher, (publishers.get(r.publisher) || 0) + 1);
  return {series: rows.length, publishers: [...publishers].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0])),
          have: sum("have"), total: sum("total"), wanted: sum("wanted")};
}

// earliest first, a series without a year last
export function byYear(rows) {
  const year = (r) => Number(r.year) || Infinity;
  return [...rows].sort((a, b) => (year(a) === year(b) ? 0 : year(a) - year(b)) || fold(a.name).localeCompare(fold(b.name)));
}

// title words as typed, one per line or between commas
export function parseWords(text) {
  return [...new Set(text.split(/[\n,]/).map((w) => w.trim().replace(/\s+/g, " ")).filter(Boolean))];
}
