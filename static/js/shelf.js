// Pure: the library home's filters, sorts and count line. No DOM.
import {collected} from "./trades.js";

export const SORTS = ["name", "year", "publisher", "total", "have", "wanted", "scans", "digital", "unread", "togo", "added"];

// the direction to start in when the sort changes: date added newest first, and back upwards after it
export const dirFor = (key, was, dir) => (key === "added" ? -1 : was === "added" ? 1 : dir);

// lower case with accents dropped, so "elek" finds "Élektra"
export function fold(s) {
  return String(s || "").normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase();
}

export function filterSeries(rows, f = {}) {
  const q = fold(f.q).trim();
  return rows.filter((r) =>
    (!q || fold(r.name).includes(q) || fold(r.publisher).includes(q) || (r.franchises || []).some((x) => fold(x.name).includes(q))) &&
    franchiseFits(r.franchises || [], f.franchise) &&
    (!f.publisher || r.publisher === f.publisher) &&
    (!f.run || f.run === "any" || (f.run === "ongoing") === !!r.ongoing) &&
    (!f.wanted || r.wanted > 0) &&
    (!f.missing || r.total > r.have) &&  // out already and not had, wanted or not: the series page's Missing only
    (!f.scans || r.scans > 0) &&
    readFits(r, f.reading) &&
    formatFits(r.format || "issues", f.format));
}

// the Reading filter, on the issues here: unread (none opened), started (some read or opened, not all read) or read (all of them)
function readFits(r, want) {
  if (!want || want === "any") return true;
  if (!r.have) return false;
  const all = r.read >= r.have;
  return want === "read" ? all : want === "unread" ? !r.begun : r.begun > 0 && !all;
}

// the Franchise filter: "" for all, "none" for series in no franchise, or one's id
function franchiseFits(mine, want) {
  if (!want) return true;
  return want === "none" ? !mine.length : mine.some((x) => x.id === want);
}

// the Format filter: all, issues, collected (trades, graphic novels, hardcovers) or oneshot
function formatFits(fmt, want) {
  if (!want || want === "all") return true;
  return want === "collected" ? collected(fmt) : fmt === want;
}

// how many of a begun run aren't here yet; 0 when it's complete or none of it is here
export const toGo = (r) => (r.have ? Math.max(0, r.total - r.have) : 0);
export const toGoText = (r) => (toGo(r) && toGo(r) <= 5 ? toGo(r) + " to go" : "");

const share = (n, d) => (d ? n / d : 0);
const KEYS = {
  name: (r) => fold(r.name), year: (r) => Number(r.year) || 0, publisher: (r) => fold(r.publisher),
  total: (r) => r.total, have: (r) => share(r.have, r.total), wanted: (r) => r.wanted, scans: (r) => r.scans,
  digital: (r) => share(r.digital, r.have), unread: (r) => Math.max(0, r.have - (r.read || 0)),
  added: (r) => r.added || 0,
};

// dir 1 ascending, -1 descending; ties always by name, A to Z; a missing publisher sorts last either way
export function sortSeries(rows, key, dir = 1) {
  const k = KEYS[key] || KEYS.name;
  return [...rows].sort((a, b) => {
    if (key === "publisher" && !a.publisher !== !b.publisher) return a.publisher ? -1 : 1;
    if (key === "togo") {  // complete ones last either way; of equals, the longest run first
      if (!toGo(a) !== !toGo(b)) return toGo(a) ? -1 : 1;
      const d = toGo(a) - toGo(b) || (toGo(a) ? b.total - a.total : 0);
      return d * dir || fold(a.name).localeCompare(fold(b.name));
    }
    if (key === "added" && !a.added !== !b.added) return a.added ? -1 : 1;  // nothing here yet: last either way
    const x = k(a), y = k(b);
    const c = typeof x === "number" ? x - y : x.localeCompare(y);
    return c * dir || fold(a.name).localeCompare(fold(b.name));
  });
}

// "412/850 · 61% digital": the percentage is rounded down, so it never says 100% while a copy is a scan
export function countLine(r) {
  const head = r.have + "/" + r.total;
  return r.have ? head + " · " + Math.floor((100 * r.digital) / r.have) + "% digital" : head;
}

// Where the counts on the home page and a gallery come from, as one line; "" when the index is settled.
export function indexNote(lib) {
  if (!lib) return "";
  const from = lib.indexed ? "counts are from the last pass" : "counts come from the catalogue";
  if (lib.state === "error") return "Library index failed: " + (lib.error || "unknown error") + " — " + from;
  if (lib.indexed) return lib.state === "running" ? "· library index running: counts update when it finishes" : "";
  if (lib.state === "running") return "Library index: first pass running — counts come from the catalogue until it finishes";
  return "Library index: not run yet — counts come from the catalogue";
}
