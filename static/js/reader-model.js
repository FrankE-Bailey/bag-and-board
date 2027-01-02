// Pure: the reader's page stepping. Page numbers count from 0; `pages` past the last is the end panel. In a
// spread the cover stands alone, then pages go in pairs (1–2, 3–4, ...). A double page (wide: their numbers) stands
// alone too, and the pages before it pair up to meet it, as in print: an odd one out comes first, not beside it.
import {itemLabel} from "./lists-model.js";
export const FITS = ["screen", "width", "height"];

export function visible(n, pages, spread, wide = []) {
  if (!spread || n === 0 || wide.includes(n)) return [n];
  let from = n, to = n;  // the run of ordinary pages n is in
  while (from > 1 && !wide.includes(from - 1)) from--;
  while (to < pages && !wide.includes(to)) to++;
  if (to < pages && (to - from) % 2) {  // it ends at a double page
    if (n === from) return [n];
    from++;
  }
  const start = n - (n - from) % 2;
  return start + 1 < to ? [start, start + 1] : [start];
}

export function step(n, pages, spread, dir, wide = []) {
  if (dir > 0) return n >= pages ? pages : visible(n, pages, spread, wide).pop() + 1;
  if (n >= pages) return visible(pages - 1, pages, spread, wide)[0];
  const before = visible(n, pages, spread, wide)[0] - 1;
  return before < 0 ? 0 : visible(before, pages, spread, wide)[0];
}

// whether two pages go side by side: when that's picked, and the screen is wider than tall. On a tablet turned
// upright a pair would be tiny, or run off the side, so there it's one page at a time.
export const pairs = (two, width, height) => two && width > height;

export function progressText(n, pages, spread, wide = []) {
  if (n >= pages) return "The end";
  const v = visible(n, pages, spread, wide);
  return (v.length > 1 ? (v[0] + 1) + "–" + (v[1] + 1) : String(v[0] + 1)) + " / " + pages;
}

export function nextFit(fit) {
  const i = FITS.indexOf(fit);
  return FITS[(i + 1) % FITS.length] || FITS[0];
}

// how many seconds the reader's bar stays up after the mouse moves or a page is tapped; 0: only a click in the middle shows it
const BAR_TIMES = [0.5, 1, 2, 3, 0];
export const barTime = (saved) => (saved && BAR_TIMES.includes(Number(saved)) ? Number(saved) : 1);
export const nextBarTime = (s) => BAR_TIMES[(BAR_TIMES.indexOf(s) + 1) % BAR_TIMES.length];
export const barName = (s) => "Bar: " + (s ? (s === 0.5 ? "½" : s) + " s" : "on click");

// which way a series is read: pages to the right, pages to the left (manga), or one long strip going down
export const WAYS = {ltr: "Left to right", rtl: "Right to left (manga)", scroll: "Scroll down (webtoon)"};
export const wayOf = (w) => (Object.hasOwn(WAYS, w || "") ? w : "ltr");
// what the right (1) or left (-1) side of the screen does: 1 for the next page, -1 for the one before
export const onward = (way, side) => (way === "rtl" ? -side : side);

const MOST = 5;
export function zoomBy(z, factor) {
  const to = Math.min(MOST, z * factor);
  return to < 1.08 ? 1 : to;
}

// of pages one below the other, the one at the top of the screen; tops: where each starts
export function pageAt(tops, y) {
  let i = tops.length - 1;
  while (i > 0 && tops[i] > y) i--;
  return i;
}

// the reader's own brightness, in per cent
export const bright = (saved) => (Number(saved) ? Math.max(30, Math.min(100, Number(saved))) : 100);

// a finished touch: 1 for the next page (finger moved left), -1 for the previous, 0 for neither
export function swipe(dx, dy) {
  if (Math.abs(dx) < 50 || Math.abs(dy) > Math.abs(dx)) return 0;
  return dx < 0 ? 1 : -1;
}

// whether a swipe that way (1: towards the right edge) moves about a page wider than the screen, instead of turning it
export function pansFirst(dir, left, width, seen) {
  return dir > 0 ? left + seen < width - 1 : left > 1;
}

export const readKey = (i) => i.issue_id + ":" + (i.annual ? 1 : 0);
const midway = (st) => !!st && st.page > 0 && st.page < st.pages - 1;

// what the Read button says, given where the reader left the issue
export function readLabel(st) {
  if (midway(st)) return "Continue p. " + (st.page + 1);
  return st && st.finished ? "Read again" : "Read";
}

const issues = (n) => n + (n === 1 ? " issue" : " issues");

// what resetting a whole series' reading asks first, and says after; n: issues with something to forget
export function resetAsk(name, n) {
  return "Reset reading for " + name + "? " + issues(n) + (n === 1 ? " loses its" : " lose their") +
    " Read mark and the page you were on. The comics themselves aren't touched. This can't be undone.";
}
export const resetSaid = (n) => (n ? "Reading reset for " + issues(n) + "." : "Nothing to reset.");

// the issue "Continue reading" opens: the one last read midway, else the first one you have and haven't read
export function continueIssue(issues, reading) {
  const had = issues.filter((i) => i.best && i.best.key);
  const going = had.filter((i) => midway(reading[readKey(i)]))
    .sort((a, b) => (reading[readKey(b)].updated || 0) - (reading[readKey(a)].updated || 0));
  if (going.length) return going[0];
  return had.find((i) => !(reading[readKey(i)] && reading[readKey(i)].finished)) || null;
}

// a reading list as the reader keeps it: its order when it was opened, since one that fills itself drops what you've read
export const listToRead = (id, name, items) => ({id: String(id), name, items: items.map((i) => ({issue: i.issue_id, key: i.key || null, label: itemLabel(i)}))});

// the next issue with a file after this one, when list is the one being read; else null
export function nextOnList(list, id, issue) {
  if (!list || list.id !== String(id)) return null;
  const at = list.items.findIndex((i) => i.issue === issue);
  const next = at < 0 ? null : list.items.slice(at + 1).find((i) => i.key);
  return next ? {key: next.key, issue: next.issue, label: next.label, name: list.name} : null;
}
