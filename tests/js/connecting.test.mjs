import test from "node:test";
import assert from "node:assert/strict";
import {edges, seam, join, layout, piecesLine, connects, tidy, foundLine} from "../../static/js/connecting.js";

/* ---------- pictures to cut up: soft noise under solid shapes, the same every run ---------- */
function rng(seed) { let a = seed; return () => { a = (a * 1664525 + 1013904223) >>> 0; return a / 4294967296; }; }
function picture(w, h, seed) {
  const r = rng(seed), data = new Uint8ClampedArray(w * h * 4);
  const gw = Math.ceil(w / 40) + 2, gh = Math.ceil(h / 40) + 2;
  const grid = Array.from({length: 3}, () => Float32Array.from({length: gw * gh}, () => 30 + r() * 190));
  for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) {
    const gx = x / 40, gy = y / 40, i = Math.floor(gx), j = Math.floor(gy), u = gx - i, v = gy - j;
    for (let c = 0; c < 3; c++) {
      const g = grid[c], k = j * gw + i;
      data[(y * w + x) * 4 + c] = (g[k] * (1 - u) + g[k + 1] * u) * (1 - v) + (g[k + gw] * (1 - u) + g[k + gw + 1] * u) * v;
    }
    data[(y * w + x) * 4 + 3] = 255;
  }
  for (let n = 0; n < w * h / 30000; n++) {
    const x0 = Math.floor(r() * w), y0 = Math.floor(r() * h), rw = 30 + r() * 120, rh = 20 + r() * 90, col = [r() * 255, r() * 255, r() * 255];
    for (let y = y0; y < Math.min(h, y0 + rh); y++) for (let x = x0; x < Math.min(w, x0 + rw); x++) for (let c = 0; c < 3; c++) data[(y * w + x) * 4 + c] = col[c];
  }
  return {w, h, data};
}
function cut(img, x, y, w, h) {
  const data = new Uint8ClampedArray(w * h * 4);
  for (let j = 0; j < h; j++) {
    const yy = Math.max(0, Math.min(img.h - 1, y + j));
    data.set(img.data.subarray((yy * img.w + x) * 4, (yy * img.w + x + w) * 4), j * w * 4);
  }
  return {w, h, data};
}
const flat = (w, h, v) => ({w, h, data: new Uint8ClampedArray(w * h * 4).fill(v)});
const cover = (id, img, place = null) => ({id, edges: edges(img), place});
const W = 390, H = 600;
const row = (seed, n) => { const p = picture(W * n, H, seed); return Array.from({length: n}, (_, i) => cut(p, W * i, 0, W, H)); };
const places = (pic) => pic.map((p) => p.id + "@" + p.col + "," + p.row).join(" ");

test("a shuffled row of four joins in order", () => {
  const [a, b, c, d] = row(1, 4);
  const got = join([cover("c", c), cover("a", a), cover("d", d), cover("b", b)]);
  assert.deepEqual(got.pictures.map(places), ["a@0,0 b@1,0 c@2,0 d@3,0"]);
  assert.deepEqual(got.loose, []);
});

test("a 2 by 3 grid joins, side to side and top to bottom", () => {
  const p = picture(W * 3, H * 2, 2), all = [];
  for (let r = 0; r < 2; r++) for (let c = 0; c < 3; c++) all.push(cover("" + r + c, cut(p, W * c, H * r, W, H)));
  const got = join([all[4], all[0], all[5], all[2], all[1], all[3]]);
  assert.deepEqual(got.pictures.map(places), ["00@0,0 01@1,0 02@2,0 10@0,1 11@1,1 12@2,1"]);
});

test("top to bottom alone joins", () => {
  const p = picture(W, H * 2, 3);
  assert.deepEqual(join([cover("low", cut(p, 0, H, W, H)), cover("top", cut(p, 0, 0, W, H))]).pictures.map(places), ["top@0,0 low@0,1"]);
});

test("a slip of 3 px and a trimmed edge still join", () => {
  const p = picture(W * 2 + 10, H + 10, 4);
  const got = join([cover("b", cut(p, W + 2, 6, W, H)), cover("a", cut(p, 0, 3, W, H))]);
  assert.deepEqual(got.pictures.map(places), ["a@0,0 b@1,0"]);
});

test("plain edges never join", () => {
  for (const v of [0, 255]) {
    assert.equal(seam(edges(flat(W, H, v)).right, edges(flat(W, H, v)).left), null);
    const got = join([cover("a", flat(W, H, v)), cover("b", flat(W, H, v))]);
    assert.deepEqual([got.pictures, got.loose], [[], ["a", "b"]]);
  }
});

test("two versions of one cover aren't neighbours", () => {
  const [a] = row(5, 1);
  for (let y = 0; y < H; y++) for (let x = 0; x < 12; x++) for (let c = 0; c < 3; c++) {  // the same border both sides
    const v = 60 + ((y >> 5) * 37 + c * 50) % 160;
    a.data[(y * W + x) * 4 + c] = v; a.data[(y * W + W - 1 - x) * 4 + c] = v;
  }
  const got = join([cover("regular", a), cover("logo", {...a, data: a.data.slice()})]);
  assert.deepEqual([got.pictures, got.loose], [[], ["regular", "logo"]]);
});

test("an unrelated cover stays loose", () => {
  const [a, b] = row(6, 2), [x] = row(7, 1);
  const got = join([cover("x", x), cover("b", b), cover("a", a)]);
  assert.deepEqual([got.pictures.map(places), got.loose], [["a@0,0 b@1,0"], ["x"]]);
});

test("two pictures in one set come out as two, the longer first", () => {
  const [a, b] = row(8, 2), [c, d, e] = row(9, 3);
  const got = join([cover("b", b), cover("d", d), cover("a", a), cover("e", e), cover("c", c)]);
  assert.deepEqual(got.pictures.map(places), ["c@0,0 d@1,0 e@2,0", "a@0,0 b@1,0"]);
});

test("part letters place a cover with plain edges, and never overrule a clear seam", () => {
  const [a, b] = row(10, 2), dark = flat(W, H, 0);
  assert.deepEqual(join([cover("C", dark, "c"), cover("B", b, "b"), cover("A", a, "a")]).pictures.map(places), ["A@0,0 B@1,0 C@2,0"]);
  assert.deepEqual(join([cover("L", dark, "left"), cover("R", dark, "right"), cover("M", dark, "middle")]).pictures.map(places),
    ["L@0,0 M@1,0 R@2,0"]);
  assert.deepEqual(join([cover("A", b, "a"), cover("B", a, "b")]).pictures.map(places), ["B@0,0 A@1,0"]);  // the names are wrong
  const [x] = row(11, 1), [y] = row(12, 1);  // both have detail and it doesn't meet: the letters alone don't join them
  assert.deepEqual(join([cover("A", x, "a"), cover("B", y, "b")]).loose, ["A", "B"]);
  assert.deepEqual(join([cover("1", dark, "a"), cover("2", dark, "a"), cover("3", dark, "b")]).loose, ["1", "2", "3"]);  // two As: which?
});

test("no two covers share a place", () => {
  const [a, b] = row(13, 2);
  const got = join([cover("a", a), cover("b", b), cover("b again", b)]);
  assert.equal(got.pictures.length, 1);
  assert.equal(new Set(got.pictures[0].map((p) => p.col + "," + p.row)).size, got.pictures[0].length);
  assert.deepEqual(got.loose, ["b again"]);
});

const noisy = (img, seed) => {
  const r = rng(seed), data = img.data.slice();
  for (let i = 0; i < data.length; i++) if (i % 4 < 3) data[i] += (r() - .5) * 8;
  return {...img, data};
};
test("another release of a cover, slightly different, doesn't break the picture", () => {
  for (let s = 0; s < 12; s++) {
    const [a, b, c] = row(200 + s, 3), copy = noisy([a, b, c][s % 3], s);
    const got = join([cover("copy", copy), cover("a", noisy(a, 50 + s)), cover("b", noisy(b, 70 + s)), cover("c", noisy(c, 90 + s))]);
    assert.equal(got.pictures.length, 1, "picture " + s);
    assert.equal(got.pictures[0].length, 3, "picture " + s);
    assert.equal(got.loose.length, 1);
  }
});

test("a thin line down a cover's edge is trimmed away", () => {
  for (const v of [0, 255]) for (const px of [1, 2]) {
    const [a, b] = row(14, 2);
    for (let y = 0; y < H; y++) for (let x = 0; x < px; x++) for (let c = 0; c < 3; c++) b.data[(y * W + x) * 4 + c] = v;
    assert.deepEqual(join([cover("b", b), cover("a", a)]).pictures.map(places), ["a@0,0 b@1,0"], v + " " + px);
  }
});

test("tidy brings a picture back to the top left", () => {
  assert.deepEqual([...tidy(new Map([["a", [2, 3]], ["b", [4, 1]]]), 1)], [["a", [1, 3]], ["b", [3, 1]]]);
  assert.deepEqual([...tidy(new Map([["a", [2, 3]]]), 0)], [["a", [0, 0]]]);
  assert.deepEqual([...tidy(new Map(), 1)], []);
});

test("40 covers join in under 5 seconds", () => {
  const all = [];
  for (let s = 0; s < 10; s++) row(100 + s, 4).forEach((c, i) => all.push(cover(s + "-" + i, c)));
  const t = Date.now(), got = join(all);
  assert.equal(got.pictures.length, 10);
  assert.ok(Date.now() - t < 5000, (Date.now() - t) + " ms");
});

test("layout: smallest height, no gaps, scaled to fit", () => {
  const pic = [{id: "a", col: 0, row: 0}, {id: "b", col: 1, row: 0}], sizes = {a: {w: 2000, h: 3000}, b: {w: 1100, h: 1500}};
  const l = layout(pic, sizes, 1e9);
  assert.deepEqual([l.w, l.h], [2100, 1500]);
  assert.deepEqual(l.boxes, [{id: "a", x: 0, y: 0, w: 1000, h: 1500}, {id: "b", x: 1000, y: 0, w: 1100, h: 1500}]);
  const s = layout(pic, sizes, 1e6);
  assert.ok(s.w * s.h <= 1e6 && s.w * s.h > 0.97e6);
  assert.equal(s.boxes[1].x, s.boxes[0].w);
  assert.equal(s.boxes[1].x + s.boxes[1].w, s.w);
});

test("layout: a grid's columns line up, and a missing cover leaves its space", () => {
  const pic = [{id: "a", col: 0, row: 0}, {id: "c", col: 2, row: 0}, {id: "d", col: 0, row: 1}];
  const l = layout(pic, {a: {w: 100, h: 150}, c: {w: 100, h: 150}, d: {w: 104, h: 150}}, 1e9);
  assert.deepEqual([l.w, l.h], [300, 300]);
  assert.deepEqual(l.boxes.map((b) => [b.id, b.x, b.y, b.w]), [["a", 0, 0, 100], ["c", 200, 0, 100], ["d", 0, 150, 100]]);
});

test("the words that make a connecting cover", () => {
  for (const t of ["Fenoglio Connecting Variant", "Interlocking Battle Variant", "McKone Puzzle Piece Variant", "Browne Interconnected Variant", "Beals Triptych Variant"]) assert.ok(connects(t), t);
  for (const t of ["Artgerm Variant", "Disconnected Variant", "Puzzle Man Variant", "", null]) assert.ok(!connects(t), t);
});

test("what a search for missing pieces says", () => {
  assert.equal(foundLine(1, 0), "Found 1 piece you don't have.");
  assert.equal(foundLine(3, 1), "Found 3 pieces you don't have. 1 piece is for issues that aren't in your library.");
  assert.equal(foundLine(0, 2), "Nothing to add to the series you have. 2 pieces are for issues that aren't in your library.");
  assert.match(foundLine(0, 0), /^No other pieces found/);
  assert.equal(foundLine(0, 0, true), "Search stopped.");
});

test("pieces line", () => {
  assert.equal(piecesLine(4, 5), "4 of 5 pieces");
  assert.equal(piecesLine(4, null), "4 pieces");
  assert.equal(piecesLine(6, 5), "6 pieces");  // more than it says: two pictures, or a miscount
});
