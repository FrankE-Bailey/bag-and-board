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

// the picker's suggestions for what was typed, names that start with it first
export function findFranchises(list, q, skip) {
  const want = sameName(q);
  if (!want) return [];
  const starts = (f) => (sameName(f.name).startsWith(want) ? 0 : 1);
  return list.filter((f) => !skip.has(f.id) && sameName(f.name).includes(want))
    .sort((a, b) => starts(a) - starts(b) || byName(a, b)).slice(0, 12);
}

// a remembered menu choice, unless no series is in that franchise any more
export function keepChoice(id, list) {
  return id === "none" || (list || []).some((f) => f.id === id) ? id : "";
}
