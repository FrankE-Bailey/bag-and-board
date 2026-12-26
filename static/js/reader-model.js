// Pure: the reader's page stepping. Page numbers count from 0; `pages` past the last is the end panel. In a
// spread the cover stands alone, then pages go in pairs (1–2, 3–4, ...).
export const FITS = ["screen", "width", "height"];

export function visible(n, pages, spread) {
  if (!spread || n === 0) return [n];
  const start = n % 2 ? n : n - 1;
  return start + 1 < pages ? [start, start + 1] : [start];
}

export function step(n, pages, spread, dir) {
  if (dir > 0) {
    if (n >= pages) return pages;
    if (!spread || n === 0) return n + 1;
    return Math.min(pages, visible(n, pages, spread)[0] + 2);
  }
  if (n >= pages) return pages - 1;
  if (!spread) return Math.max(0, n - 1);
  const start = visible(n, pages, spread)[0];
  return start <= 1 ? 0 : start - 2;
}

export function progressText(n, pages, spread) {
  if (n >= pages) return "The end";
  const v = visible(n, pages, spread);
  return (v.length > 1 ? (v[0] + 1) + "–" + (v[1] + 1) : String(v[0] + 1)) + " / " + pages;
}

export function nextFit(fit) {
  const i = FITS.indexOf(fit);
  return FITS[(i + 1) % FITS.length] || FITS[0];
}

// a finished touch: 1 for the next page (finger moved left), -1 for the previous, 0 for neither
export function swipe(dx, dy) {
  if (Math.abs(dx) < 50 || Math.abs(dy) > Math.abs(dx)) return 0;
  return dx < 0 ? 1 : -1;
}

export const readKey = (i) => i.issue_id + ":" + (i.annual ? 1 : 0);
const midway = (st) => !!st && st.page > 0 && st.page < st.pages - 1;

// what the Read button says, given where the reader left the issue
export function readLabel(st) {
  if (midway(st)) return "Continue p. " + (st.page + 1);
  return st && st.finished ? "Read again" : "Read";
}

// the issue "Continue reading" opens: the one last read midway, else the first one you have and haven't read
export function continueIssue(issues, reading) {
  const had = issues.filter((i) => i.best && i.best.key);
  const going = had.filter((i) => midway(reading[readKey(i)]))
    .sort((a, b) => (reading[readKey(b)].updated || 0) - (reading[readKey(a)].updated || 0));
  if (going.length) return going[0];
  return had.find((i) => !(reading[readKey(i)] && reading[readKey(i)].finished)) || null;
}
