// Pure: joining connecting covers edge to edge. No DOM. An image is {w, h, data}, as a canvas's ImageData gives it.

const SIDE = 600, FLOOR = 390;      // samples along a cover's sides, and along its top and bottom
const DEEP = 3, SLIP = 4;           // how many px of an edge may be trimmed away, and how far two may slip along it
const MAX_DIFF = 14, MIN_LIKE = 0.8;  // a join: colours this close (of 255) and a pattern this alike (1 is the same)
const PLAIN = 6, FAR = 25;          // too little detail to judge; average colours too far apart to bother

// strips[d] is the line d px in from the edge: r, g, b for each sample
function strips(img, n, at) {
  const out = [];
  for (let d = 0; d < DEEP; d++) {
    const s = new Float32Array(n * 3);
    for (let i = 0; i < n; i++) {
      const [x, y] = at(Math.min(1, (i + 0.5) / n), d), k = (y * img.w + x) * 4;
      s[i * 3] = img.data[k]; s[i * 3 + 1] = img.data[k + 1]; s[i * 3 + 2] = img.data[k + 2];
    }
    out.push(s);
  }
  const means = out.map((s) => { const m = [0, 0, 0]; for (let i = 0; i < n * 3; i++) m[i % 3] += s[i] / n; return m; });
  return {n, lines: out, means, plain: out.every((s) => spread(s, 0, n) < PLAIN)};
}

function spread(s, from, to) {
  let a = 0, b = 0;
  const n = to - from;
  for (let i = from; i < to; i++) { const v = (s[i * 3] + s[i * 3 + 1] + s[i * 3 + 2]) / 3; a += v; b += v * v; }
  return Math.sqrt(Math.max(0, b / n - (a / n) ** 2));
}

export function edges(img) {
  const {w, h} = img, px = (t, size) => Math.min(size - 1, Math.floor(t * size));
  return {
    left: strips(img, SIDE, (t, d) => [d, px(t, h)]), right: strips(img, SIDE, (t, d) => [w - 1 - d, px(t, h)]),
    top: strips(img, FLOOR, (t, d) => [px(t, w), d]), bottom: strips(img, FLOOR, (t, d) => [px(t, w), h - 1 - d]),
  };
}

function difference(a, b, n, slip, stop) {
  const from = Math.max(0, slip), to = n + Math.min(0, slip), most = stop * (to - from) * 3;
  let sum = 0;
  for (let i = from * 3, j = (from - slip) * 3; i < to * 3; i++, j++) {
    sum += Math.abs(a[i] - b[j]);
    if (sum > most) return Infinity;
  }
  return sum / ((to - from) * 3);
}

function likeness(a, b, n, slip) {
  const from = Math.max(0, slip), to = n + Math.min(0, slip), m = to - from;
  let sa = 0, sb = 0, aa = 0, bb = 0, ab = 0;
  for (let i = from; i < to; i++) {
    const k = i * 3, l = (i - slip) * 3, x = (a[k] + a[k + 1] + a[k + 2]) / 3, y = (b[l] + b[l + 1] + b[l + 2]) / 3;
    sa += x; sb += y; aa += x * x; bb += y * y; ab += x * y;
  }
  const va = Math.sqrt(Math.max(0, aa / m - (sa / m) ** 2)), vb = Math.sqrt(Math.max(0, bb / m - (sb / m) ** 2));
  return va < PLAIN || vb < PLAIN ? 0 : (ab / m - sa * sb / (m * m)) / (va * vb);
}

// How well two edges meet, at the best trim and slip: {diff, like}, or null when either is too plain to tell.
export function seam(a, b) {
  if (a.plain || b.plain) return null;
  let best = {diff: Infinity, like: 0}, at = null;
  a.lines.forEach((x, i) => b.lines.forEach((y, j) => {  // each line by itself: the outermost may be a thin border
    if (a.means[i].some((v, c) => Math.abs(v - b.means[j][c]) > FAR)) return;
    for (let s = -SLIP; s <= SLIP; s++) {
      const diff = difference(x, y, a.n, s, Math.min(best.diff, 4 * MAX_DIFF));
      if (diff < best.diff) { best = {diff, like: 0}; at = [x, y, s]; }
    }
  }));
  if (at) best.like = likeness(at[0], at[1], a.n, at[2]);
  return best;
}
const joins = (s) => !!s && s.diff <= MAX_DIFF && s.like >= MIN_LIKE;

// Whether two covers are one: another release, or one with a logo over an edge. The same sides look alike.
function same(a, b) {
  let alike = 0, unlike = 0;
  for (const side of ["left", "right", "top", "bottom"]) {
    const s = seam(a.edges[side], b.edges[side]);
    if (joins(s)) alike++;
    else if (s) unlike++;
  }
  return alike > 1 && unlike < 2;
}

// a cover's place in a row, from its name: "b" 2, "3" 3, "left" 1
const NAMED = {left: 1, middle: 2, right: 3};
function ordinal(place) {
  if (!place) return null;
  if (NAMED[place]) return NAMED[place];
  return /^\d+$/.test(place) ? Number(place) : place.length === 1 ? place.charCodeAt(0) - 96 : null;
}

// covers: [{id, edges, place}] -> {pictures: [[{id, col, row}]], loose: [id]}, the biggest picture first.
// Of several versions of one cover, the first is used and the others are left loose.
export function join(given) {
  const covers = [], extra = [];
  for (const c of given) (covers.some((o) => same(o, c)) ? extra : covers).push(c);
  const WAYS = [["right", "left", 1, 0], ["bottom", "top", 0, 1]], found = [];
  for (let i = 0; i < covers.length; i++) for (let j = i + 1; j < covers.length; j++) for (const [out, into, dx, dy] of WAYS) {
    const ab = seam(covers[i].edges[out], covers[j].edges[into]), ba = seam(covers[j].edges[out], covers[i].edges[into]);
    if (joins(ab) === joins(ba)) continue;  // neither; or both ways round: two versions of one cover, not neighbours
    found.push(joins(ab) ? {a: i, b: j, dx, dy, diff: ab.diff} : {a: j, b: i, dx, dy, diff: ba.diff});
  }
  found.sort((x, y) => x.diff - y.diff);
  // each cover starts as a group by itself; a seam brings two groups together where no place is taken twice
  const group = covers.map((_, i) => ({at: new Map([[i, [0, 0]]])}));
  const merge = (a, b, dx, dy) => {
    const A = group[a], B = group[b];
    if (A === B) return false;
    const [ax, ay] = A.at.get(a), [bx, by] = B.at.get(b), mx = ax + dx - bx, my = ay + dy - by;
    const taken = new Set([...A.at.values()].map(String));
    for (const [x, y] of B.at.values()) if (taken.has(String([x + mx, y + my]))) return false;
    for (const [k, [x, y]] of B.at) { A.at.set(k, [x + mx, y + my]); group[k] = A; }
    return true;
  };
  for (const s of found) merge(s.a, s.b, s.dx, s.dy);
  // names ("Part B", "Left") place a cover whose edge is too plain to judge, when only one cover has that name
  const order = new Map();
  covers.forEach((c, i) => { const n = ordinal(c.place); if (n != null) order.set(n, order.has(n) ? -1 : i); });
  for (const [n, a] of [...order].sort((x, y) => x[0] - y[0])) {
    const b = order.get(n + 1);
    if (a >= 0 && b >= 0 && (covers[a].edges.right.plain || covers[b].edges.left.plain)) merge(a, b, 1, 0);
  }
  const pictures = [], loose = [];
  for (const g of new Set(group)) {
    if (g.at.size === 1) { loose.push(...g.at.keys()); continue; }
    const xy = [...g.at.values()], x0 = Math.min(...xy.map((p) => p[0])), y0 = Math.min(...xy.map((p) => p[1]));
    pictures.push([...g.at].map(([k, [x, y]]) => ({id: covers[k].id, col: x - x0, row: y - y0}))
      .sort((p, q) => p.row - q.row || p.col - q.col));
  }
  pictures.sort((p, q) => q.length - p.length);
  const left = new Set([...loose.map((k) => covers[k].id), ...extra.map((c) => c.id)]);
  return {pictures, loose: given.map((c) => c.id).filter((id) => left.has(id))};
}

// at: id -> [col, row], moved so that the first column and row are `first`
export function tidy(at, first) {
  const xs = [...at.values()].map((p) => p[0]), ys = [...at.values()].map((p) => p[1]);
  const dx = first - Math.min(...xs), dy = first - Math.min(...ys);
  return new Map([...at].map(([id, [x, y]]) => [id, [x + dx, y + dy]]));
}

// Where each cover goes in the joined picture, in px: rows as tall as the shortest cover, each column one width, all of
// it scaled down to fit maxPixels. sizes: id -> {w, h}. A place with no cover is left empty.
export function layout(picture, sizes, maxPixels) {
  const cols = Math.max(...picture.map((p) => p.col)) + 1, rows = Math.max(...picture.map((p) => p.row)) + 1;
  const known = picture.filter((p) => sizes[p.id]);
  if (!known.length) return {w: 0, h: 0, boxes: []};
  const h0 = Math.min(...known.map((p) => sizes[p.id].h)), shape = (p) => sizes[p.id].w / sizes[p.id].h;
  const usual = known.map(shape).sort((a, b) => a - b)[known.length >> 1];
  const shapes = Array.from({length: cols}, (_, c) => { const p = known.find((k) => k.col === c); return p ? shape(p) : usual; });
  const across = shapes.reduce((a, b) => a + b, 0);
  let h = Math.floor(Math.min(h0, Math.sqrt(maxPixels / (across * rows))));
  let widths;
  for (;; h--) {  // rounding a column up can go just past the limit
    widths = shapes.map((s) => Math.round(s * h));
    if (h <= 1 || widths.reduce((a, b) => a + b, 0) * h * rows <= maxPixels) break;
  }
  const x = widths.map((_, c) => widths.slice(0, c).reduce((a, b) => a + b, 0));
  return {w: x[cols - 1] + widths[cols - 1], h: h * rows,
    boxes: known.map((p) => ({id: p.id, x: x[p.col], y: p.row * h, w: widths[p.col], h}))};
}

// Whether a variant's name says it joins up with others: the same words as connecting.py's
const WORDS = /\b(?:inter)?connect(?:ing|ed)\b|\binterlocking\b|\bpuzzle\s+(?:piece|variant)\b|\btriptych\b/i;
export const connects = (text) => WORDS.test(text || "");

// what a finished search for the missing pieces says; found and others: how many
export function foundLine(found, others, stopped) {
  const some = (n) => n + (n === 1 ? " piece" : " pieces");
  if (stopped && !found && !others) return "Search stopped.";
  if (!found && !others) return "No other pieces found this time. People come and go on the hubs, so it's worth trying again another day.";
  return (found ? "Found " + some(found) + " you don't have." : "Nothing to add to the series you have.")
    + (others ? " " + some(others) + (others === 1 ? " is" : " are") + " for issues that aren't in your library." : "");
}

export function piecesLine(have, parts) {
  return parts && have <= parts ? have + " of " + parts + " pieces" : have + " piece" + (have === 1 ? "" : "s");
}
