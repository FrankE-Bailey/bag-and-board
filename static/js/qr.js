// Pure: a text as a QR code (ISO/IEC 18004): rows of modules, true for dark. Bytes only, error correction level M,
// sizes 1 to 9, which hold 180 bytes: plenty for an address.

// for each size: error-correction bytes a block, then the blocks' data bytes; and where its alignment squares are
const SIZES = [
  [10, [16]], [16, [28]], [26, [44]], [18, [32, 32]], [24, [43, 43]], [16, [27, 27, 27, 27]], [18, [31, 31, 31, 31]],
  [22, [38, 38, 39, 39]], [22, [36, 36, 36, 37, 37]]];
const ALIGN = [[], [6, 18], [6, 22], [6, 26], [6, 30], [6, 34], [6, 22, 38], [6, 24, 42], [6, 26, 46]];
const MASKS = [(x, y) => (x + y) % 2 === 0, (x, y) => y % 2 === 0, (x) => x % 3 === 0, (x, y) => (x + y) % 3 === 0,
  (x, y) => (Math.floor(x / 3) + Math.floor(y / 2)) % 2 === 0, (x, y) => (x * y) % 2 + (x * y) % 3 === 0,
  (x, y) => ((x * y) % 2 + (x * y) % 3) % 2 === 0, (x, y) => ((x + y) % 2 + (x * y) % 3) % 2 === 0];
const sum = (a) => a.reduce((s, n) => s + n, 0);

// the field the error correction is worked out in: 256 elements, x^8+x^4+x^3+x^2+1
const EXP = [], LOG = [];
for (let i = 0, v = 1; i < 255; i++) { EXP[i] = v; LOG[v] = i; v = v * 2 ^ (v > 127 ? 0x11d : 0); }
const times = (a, b) => (a && b ? EXP[(LOG[a] + LOG[b]) % 255] : 0);

function correction(data, n) {
  let gen = [1];
  for (let i = 0; i < n; i++) {
    const next = [...gen, 0];
    gen.forEach((g, j) => { next[j + 1] ^= times(g, EXP[i]); });
    gen = next;
  }
  const rest = [...data, ...Array(n).fill(0)];
  for (let i = 0; i < data.length; i++) {
    const f = rest[i];
    if (f) gen.forEach((g, j) => { rest[i + j] ^= times(g, f); });
  }
  return rest.slice(data.length);
}

function codewords(bytes, [ecc, blocks]) {
  const room = sum(blocks), bits = [];
  const put = (v, n) => { for (let i = n - 1; i >= 0; i--) bits.push(v >> i & 1); };
  put(4, 4); put(bytes.length, 8);
  for (const b of bytes) put(b, 8);
  put(0, Math.min(4, room * 8 - bits.length));
  while (bits.length % 8) bits.push(0);
  const data = [];
  for (let i = 0; i < bits.length; i += 8) data.push(parseInt(bits.slice(i, i + 8).join(""), 2));
  for (let i = 0; data.length < room; i++) data.push(i % 2 ? 0x11 : 0xec);
  let at = 0;
  const parts = blocks.map((n) => data.slice(at, at += n)), checks = parts.map((p) => correction(p, ecc));
  const out = [];
  for (let i = 0; i < Math.max(...blocks); i++) for (const p of parts) if (i < p.length) out.push(p[i]);
  for (let i = 0; i < ecc; i++) for (const c of checks) out.push(c[i]);
  return out;
}

// a number followed by its remainder, as the format and size are written
function guarded(v, n, poly) {
  let r = v << n;
  const top = 31 - Math.clz32(poly);
  for (let i = 31 - Math.clz32(r || 1); i >= top; i--) if (r >> i & 1) r ^= poly << (i - top);
  return v << n | r;
}

// how hard a pattern would be to read: runs, blocks, shapes like the corners, and too much of one colour
function penalty(m) {
  const n = m.length;
  let p = 0, dark = 0;
  for (const rows of [m, m.map((_, i) => m.map((r) => r[i]))]) {
    for (const r of rows) {
      const s = r.map(Number).join("");
      for (const run of s.match(/0{5,}|1{5,}/g) || []) p += run.length - 2;
      for (let i = 0; i + 11 <= n; i++) { const t = s.slice(i, i + 11); if (t === "10111010000" || t === "00001011101") p += 40; }
    }
  }
  for (let y = 0; y < n; y++) for (let x = 0; x < n; x++) {
    dark += m[y][x];
    if (x && y && m[y][x] === m[y][x - 1] && m[y][x] === m[y - 1][x] && m[y][x] === m[y - 1][x - 1]) p += 3;
  }
  return p + Math.floor(Math.abs(dark * 20 - n * n * 10) / (n * n)) * 10;
}

export function qr(text) {
  const bytes = [...new TextEncoder().encode(text)];
  const v = SIZES.findIndex(([, blocks]) => bytes.length + 2 <= sum(blocks));
  if (v < 0) throw new Error("That's too long for a QR code");
  const n = 21 + v * 4;
  const m = Array.from({length: n}, () => Array(n).fill(false)), fixed = Array.from({length: n}, () => Array(n).fill(false));
  const set = (x, y, on) => { if (x >= 0 && y >= 0 && x < n && y < n) { m[y][x] = !!on; fixed[y][x] = true; } };
  for (let i = 0; i < n; i++) { set(i, 6, i % 2 === 0); set(6, i, i % 2 === 0); }
  for (const [cx, cy] of [[3, 3], [n - 4, 3], [3, n - 4]]) {
    for (let dy = -4; dy <= 4; dy++) for (let dx = -4; dx <= 4; dx++) {
      const d = Math.max(Math.abs(dx), Math.abs(dy));
      set(cx + dx, cy + dy, d !== 2 && d !== 4);
    }
  }
  for (const cy of ALIGN[v]) for (const cx of ALIGN[v]) {
    if (fixed[cy][cx] && cx !== 6 && cy !== 6 || cx === 6 && (cy === 6 || cy === n - 7) || cy === 6 && cx === n - 7) continue;
    for (let dy = -2; dy <= 2; dy++) for (let dx = -2; dx <= 2; dx++) set(cx + dx, cy + dy, Math.max(Math.abs(dx), Math.abs(dy)) !== 1);
  }
  const format = (mask) => {
    const f = guarded(mask, 10, 0x537) ^ 0x5412;  // level M is 00
    const bit = (i) => f >> i & 1;
    for (let i = 0; i < 8; i++) { set(n - 1 - i, 8, bit(i)); set(8, i < 6 ? i : i + 1, bit(i)); }
    for (let i = 8; i < 15; i++) { set(8, n - 15 + i, bit(i)); set(i === 8 ? 7 : 14 - i, 8, bit(i)); }
    set(8, n - 8, true);
  };
  format(0);
  if (v >= 6) {
    const s = guarded(v + 1, 12, 0x1f25);
    for (let i = 0; i < 18; i++) { const a = n - 11 + i % 3, b = Math.floor(i / 3); set(a, b, s >> i & 1); set(b, a, s >> i & 1); }
  }
  const words = codewords(bytes, SIZES[v]);
  let k = 0;
  for (let right = n - 1; right > 0; right -= 2) {  // up and down in pairs of columns, from the right
    if (right === 6) right = 5;
    const up = (right + 1 & 2) === 0;
    for (let i = 0; i < n; i++) for (const x of [right, right - 1]) {
      const y = up ? n - 1 - i : i;
      if (!fixed[y][x]) { m[y][x] = !!(words[k >> 3] >> (7 - (k & 7)) & 1); k++; }
    }
  }
  let best = null, least = Infinity;
  for (let mask = 0; mask < 8; mask++) {
    format(mask);
    const t = m.map((r, y) => r.map((d, x) => (fixed[y][x] ? d : d !== MASKS[mask](x, y))));
    const p = penalty(t);
    if (p < least) { least = p; best = t; }
  }
  return best;
}
