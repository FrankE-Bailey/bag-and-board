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

// the button word for a plan's action
export function actionLabel(plan) {
  if (plan.action === "rematch") return "Re-match";
  if (plan.action === "link") return "Link folder";
  if (plan.action === "add") return "Add & link";
  const n = (plan.pairs || []).filter((p) => p.issue_id).length;
  return "Match " + n + (n === 1 ? " file" : " files");
}

export const progressText = (total, resolved, filesLeft) =>
  resolved + " of " + total + " folders resolved · " + filesLeft.toLocaleString("en-US") + " files left";

// a new list with that folder's plan moved last
export const skipToEnd = (plans, folder) => [...plans.filter((p) => p.folder !== folder), ...plans.filter((p) => p.folder === folder)];

// the first `limit` pairs, problems (unpaired or conflicting) first, then by file name; `more` counts the hidden
export function previewRows(pairs, limit = 8) {
  const bad = (p) => !!(p.reason || p.conflict);
  const sorted = [...pairs].sort((a, b) => (bad(b) - bad(a)) || byText(baseName(a.path), baseName(b.path)));
  return {rows: sorted.slice(0, limit), more: Math.max(0, sorted.length - limit)};
}

// what a key press means on the Unmatched page; null while typing, with a shortcut modifier, or for a held Enter
export function keyAction(e) {
  const t = e.target;
  if (e.ctrlKey || e.metaKey || e.altKey) return null;
  if (t && (["INPUT", "SELECT", "TEXTAREA"].includes(t.tagName) || t.isContentEditable)) return null;
  if (e.key === "Enter" && e.repeat) return null;  // a held Enter applies one card, not a run of them
  return {j: "next", k: "prev", Enter: "apply", s: "skip", "/": "search"}[e.key] || null;
}

// how many of a card's files an apply matched: its unmatched files (less those matched by hand) less those left
export const filesMatched = (count, handled, left) => Math.max(0, count - handled - left);

// "#1–#157" over the files' parsed numbers, lowest to highest; "#5" for one; "" when none has a number
export function numberRange(pairs) {
  const ns = pairs.map((p) => p.number).filter((n) => n != null && !Number.isNaN(parseFloat(n)))
    .sort((a, b) => parseFloat(a) - parseFloat(b));
  if (!ns.length) return "";
  const lo = ns[0], hi = ns[ns.length - 1];
  return parseFloat(lo) === parseFloat(hi) ? "#" + lo : "#" + lo + "–#" + hi;
}

// the folder's year and its suggested series' start year, when both are known and differ; else null
export function yearClash(plan) {
  const s = plan.suggestion, a = parseInt(plan.year, 10), b = s ? parseInt(s.year, 10) : NaN;
  return Number.isNaN(a) || Number.isNaN(b) || a === b ? null : {folder: a, series: b};
}

// the start year a ComicVine volume would need for this folder, when the folder names one and the volume differs
export function volumeYearClash(plan, v) {
  const a = parseInt(plan.year, 10), b = v ? parseInt(v.start_year, 10) : NaN;
  return Number.isNaN(a) || Number.isNaN(b) || a === b ? null : {folder: a, volume: b};
}

// the drop folder's line at the top of the Import page; null when there's no drop folder
export function dropSummary(d) {
  if (!d || !d.folder) return null;
  if (!d.ready) return "The drop folder " + d.folder + " isn't there. Check it in Settings › Library.";
  const n = d.waiting.length;
  if (!n) return "Nothing waiting in " + d.folder + ". Comics put there are filed by themselves.";
  return n === 1 ? "1 file in " + d.folder + " couldn't be filed by itself. Match it by hand, or fix its name."
    : n + " files in " + d.folder + " couldn't be filed by themselves. Match them by hand, or fix their names.";
}

// the drop folder's files by what they need, empty groups left out; a kind it doesn't know needs you
export function dropGroups(files) {
  const of = (f) => f.kind === "duplicate" || f.kind === "damaged" ? f.kind : "you";
  return [
    {id: "you", title: "Needs you", hint: "Match them by hand, or fix their names. Those with no match are tried again when the catalogue changes."},
    {id: "duplicate", title: "Duplicates", hint: "Not better than the copy you have. Tried again if that copy changes or goes."},
    {id: "damaged", title: "Damaged", hint: "The file itself is broken. Tried again when you replace it."},
  ].map((g) => ({...g, files: files.filter((f) => of(f) === g.id)})).filter((g) => g.files.length);
}

// "no series called X" (or "... started by 2012"): X, the series to offer to add; else null
export function missingSeries(reason) {
  const m = /^no series called (.+?)(?: started by \d{4})?$/.exec(String(reason || ""));
  return m ? m[1] : null;
}
