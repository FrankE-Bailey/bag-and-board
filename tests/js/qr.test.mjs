import test from "node:test";
import assert from "node:assert/strict";
import {qr} from "../../static/js/qr.js";

const FINDER = ["1111111", "1000001", "1011101", "1011101", "1011101", "1000001", "1111111"];
const at = (m, x, y) => m.slice(y, y + 7).map((r) => r.slice(x, x + 7).map(Number).join(""));

test("a QR code's size grows with its text, and its three corners are there", () => {
  for (const [n, size] of [[10, 21], [26, 25], [42, 29], [60, 33], [84, 37], [106, 41], [122, 45], [152, 49], [180, 53]]) {
    const m = qr("a".repeat(n));
    assert.equal(m.length, size, String(n));
    assert.ok(m.every((r) => r.length === size));
    assert.deepEqual([at(m, 0, 0), at(m, size - 7, 0), at(m, 0, size - 7)], [FINDER, FINDER, FINDER]);
    assert.equal(m[size - 8][8], true);  // the module that's always dark
  }
});

test("too long is refused", () => assert.throws(() => qr("a".repeat(181)), /too long/i));
