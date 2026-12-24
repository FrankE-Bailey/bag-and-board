// Pure: grouping for the work pages (Unmatched, Dead ends, Duplicates, Variants). No DOM.
import {fold} from "./shelf.js";

const cut = (p) => Math.max(p.lastIndexOf("\\"), p.lastIndexOf("/"));
export const folderOf = (p) => (cut(p) < 0 ? "" : p.slice(0, cut(p)));
export const baseName = (p) => p.slice(cut(p) + 1);
// the Collect variants preview in a line
export function collectSummary(r) {
  const m = r.matched.length, u = r.unmatched.length;
  if (!m && !u) return "Nothing to collect";
  return m + " to collect · " + u + " left where " + (u === 1 ? "it is" : "they are");
}
// a series folder's subfolder of variant covers, by any of these names (variants.VARIANT_FOLDERS)
export const isVariantFolder = (name) => ["variants", "variant covers", "variant"].includes(String(name || "").trim().toLowerCase());

const byText = (a, b) => fold(a).localeCompare(fold(b));
const num = (n) => { const x = parseFloat(n); return Number.isNaN(x) ? Infinity : x; };

// [{folder, name, files, reasons}], folders A to Z (case and accents ignored), files by name
export function groupByFolder(files) {
  const m = new Map();
  for (const f of files) {
    const k = folderOf(f.path);
    if (!m.has(k)) m.set(k, []);
    m.get(k).push(f);
  }
  return [...m].sort(([a], [b]) => byText(a, b)).map(([folder, fs]) => ({
    folder, name: baseName(folder), files: fs.sort((a, b) => byText(baseName(a.path), baseName(b.path))),
    reasons: [...new Set(fs.map((f) => f.reason).filter(Boolean))],
  }));
}

// [{comic_id, series, items}], series A to Z (no name last), items by number with annuals after issues
export function groupBySeries(rows) {
  const m = new Map();
  for (const r of rows) {
    if (!m.has(r.comic_id)) m.set(r.comic_id, {comic_id: r.comic_id, series: r.series, items: []});
    m.get(r.comic_id).items.push(r);
  }
  const groups = [...m.values()];
  for (const g of groups) {
    g.items.sort((a, b) => (!!a.annual - !!b.annual) || num(a.number) - num(b.number) || byText(String(a.number), String(b.number)));
  }
  return groups.sort((a, b) => (!a.series - !b.series) || byText(a.series, b.series));
}
