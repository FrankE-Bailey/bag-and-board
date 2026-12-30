// Pure helpers for the Releases page: no DOM, so node --test can run them.
import {ago} from "./format.js";
import {pictureUrl} from "./images.js";

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const parts = (s) => s.split("-").map(Number);

// A week's Monday moved by `by` weeks, as YYYY-MM-DD (UTC arithmetic, so clock changes never shift the day)
export function shiftWeek(mon, by) {
  const [y, m, d] = parts(mon);
  return new Date(Date.UTC(y, m - 1, d + 7 * by)).toISOString().slice(0, 10);
}

export function dates(mon, sun) {
  const [y1, m1, d1] = parts(mon), [y2, m2, d2] = parts(sun);
  if (y1 === y2 && m1 === m2) return `${d1}–${d2} ${MONTHS[m2 - 1]} ${y2}`;
  if (y1 === y2) return `${d1} ${MONTHS[m1 - 1]} – ${d2} ${MONTHS[m2 - 1]} ${y2}`;
  return `${d1} ${MONTHS[m1 - 1]} ${y1} – ${d2} ${MONTHS[m2 - 1]} ${y2}`;
}

export function weekLabel(mon, sun, thisWeek) {
  const name = mon === thisWeek ? "This week" : mon === shiftWeek(thisWeek, 1) ? "Next week"
    : mon === shiftWeek(thisWeek, -1) ? "Last week" : "";
  return (name ? name + " · " : "") + dates(mon, sun);
}

export function fetchedNote(fetchedAt, fetching, truncated, now = new Date(), error = null) {
  if (fetching) return "Fetching from ComicVine…";
  if (error) return "Couldn't fetch from ComicVine: " + error + (fetchedAt == null ? "" : " · last checked " + ago(fetchedAt, now));
  if (fetchedAt == null) return "Nothing listed yet";
  return "Checked " + ago(fetchedAt, now) + (truncated ? " · ComicVine's list was cut short at 500 issues" : "");
}

// What TalkHard, the second source, adds to that line: only when it failed
export const earlyNote = (v) => v.early_error ? " · " + v.early_error + ", so some comics may be missing" : "";

// The line under a new issue: its series' year, its day, and whether only TalkHard lists it so far
export const newMeta = (i) => [i.volume.start_year ? "(" + i.volume.start_year + ")" : "", i.store_date,
  i.early ? "not on ComicVine yet" : ""].filter(Boolean).join(" · ");

// A release's picture as {src, title}, or null: ComicVine's, else the one its publisher, distributor or Metron had first
export function releaseCover(i) {
  const src = pictureUrl(i.cover_url);
  if (src) return {src, title: ""};
  const p = i.early_cover;
  return p ? {src: "/api/release-image?url=" + encodeURIComponent(p.image), title: "Cover from " + p.from} : null;
}

// Whose covers stand in on this page until ComicVine has its own
export function coverCredit(v) {
  const from = new Set([...v.yours, ...v.new].flatMap(g => g.items).filter(i => i.early_cover).map(i => i.early_cover.from));
  return from.size ? " · early covers from " + [...from].sort().join(", ") : "";
}

// "Batman #12", "Batman Annual #2"; a new ComicVine issue goes by its volume's name
export function issueLabel(i) {
  const name = i.volume ? i.volume.name : i.series;
  return (name || "?") + " " + (i.annual ? "Annual " : "") + "#" + (i.number || "?");
}

// The page's layout, as stored: "shelf" (covers) unless "list" was picked
export function viewMode(stored) { return stored === "list" ? "list" : "shelf"; }
