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

// the picker's suggestions for what was typed, names that start with it first
export function findFranchises(list, q, skip) {
  const want = fold(q).trim();
  if (!want) return [];
  const starts = (f) => (fold(f.name).startsWith(want) || sortName(f).startsWith(want) ? 0 : 1);
  return list.filter((f) => !skip.has(f.id) && fold(f.name).includes(want))
    .sort((a, b) => starts(a) - starts(b) || byName(a, b)).slice(0, 12);
}

// a remembered menu choice, unless no series is in that franchise any more
export function keepChoice(id, list) {
  return id === "none" || (list || []).some((f) => f.id === id) ? id : "";
}
