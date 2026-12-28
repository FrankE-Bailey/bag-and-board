import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import {fileURLToPath} from "node:url";

const ROOT = fileURLToPath(new URL("../../static", import.meta.url));
const sprite = fs.readFileSync(path.join(ROOT, "icons.svg"), "utf8");
const drawn = new Set([...sprite.matchAll(/<symbol id="([^"]+)"/g)].map((m) => m[1]));
const files = (dir) => fs.readdirSync(dir, {withFileTypes: true}).flatMap((f) =>
  f.isDirectory() ? files(path.join(dir, f.name)) : f.name.endsWith(".js") ? [path.join(dir, f.name)] : []);
const code = files(path.join(ROOT, "js")).map((f) => [path.basename(f), fs.readFileSync(f, "utf8")]);

class Node {
  constructor(tag) { this.tag = tag; this.nodeName = tag; this.attrs = {}; this.childNodes = []; this.nodeType = 1; }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  addEventListener() {}
  append(...k) { this.childNodes.push(...k.map((x) => typeof x === "string" ? document.createTextNode(x) : x)); }
  replaceChildren(...k) { this.childNodes = []; this.append(...k); }
  set textContent(v) { this.childNodes = v ? [document.createTextNode(v)] : []; }
  get textContent() { return this.childNodes.map((k) => k.textContent).join(""); }
}
globalThis.document = {createElement: (t) => new Node(t), createElementNS: (ns, t) => new Node(t),
  createTextNode: (t) => ({nodeType: 3, nodeName: "#text", textContent: String(t)}), querySelector: () => null};
const {el, relabel} = await import("../../static/js/core.js");
const icons = await import("../../static/js/icons.js");
const nameOf = (e) => e.childNodes.filter((k) => k.nodeName === "svg").map((s) => s.childNodes[0].attrs.href.split("#")[1]);

test("every icon the pages name is drawn", () => {
  const missing = [];
  let seen = 0;
  const check = (file, name) => { seen++; if (!drawn.has(name)) missing.push(file + ": " + name); };
  for (const [file, text] of code) {
    // icon: "x", icon: a ? "x" : "y", icon("x") and relabel(b, "words", a ? "x" : "y")
    for (const m of text.matchAll(/\bicon: ((?:[^,{}()"]|"[^"]*"|\([^()]*\))+)[,}]/g))
      for (const s of m[1].replace(/[=!]== "[^"]*"/g, "").matchAll(/"([^"]+)"/g)) check(file, s[1]);
    for (const m of text.matchAll(/\bicon\(([^()]*)\)/g))
      for (const s of m[1].split(",")[0].matchAll(/"([^"]+)"/g)) check(file, s[1]);
    for (const m of text.matchAll(/const \w*(?:_ICONS|_PICS) = (\{[^}]*\})/g))
      for (const s of m[1].matchAll(/: "([^"]+)"/g)) check(file, s[1]);
  }
  assert.ok(seen > 150, "found only " + seen);
  assert.deepEqual(missing, []);
});

test("every page in the menu has its own icon", () => {
  const main = code.find(([f]) => f === "main.js")[1];
  const views = [...main.match(/const NAV = \[([\s\S]*?)\];/)[1].matchAll(/\["([^"]+)", "/g)].map((m) => m[1]);
  assert.ok(views.length > 10);
  const names = views.map((v) => icons.VIEW_ICONS[v]);
  assert.ok(names.every((n) => drawn.has(n)), names.join());
  assert.equal(new Set(names).size, names.length);
});

test("the borrowed drawings keep their licence", () => {
  assert.match(sprite, /Copyright \(c\) 2023 Phosphor Icons/);
  assert.match(sprite, /Permission is hereby granted, free of charge/);
});

test("an icon goes before the words, and the words can change without losing it", () => {
  const b = el("button", {icon: "search", text: "Search"});
  assert.deepEqual(nameOf(b), ["search"]);
  assert.equal(b.childNodes[0].nodeName, "svg");
  assert.equal(b.childNodes[0].attrs["aria-hidden"], "true");
  assert.equal(b.textContent, "Search");
  relabel(b, "Searching…");
  assert.equal(b.textContent, "Searching…");
  assert.deepEqual(nameOf(b), ["search"]);
  relabel(b, "Stop", "stop");
  assert.deepEqual(nameOf(b), ["stop"]);
  assert.deepEqual(nameOf(el("button", {icon: null, text: "Plain"})), []);
  assert.equal(el("button", {icon: "close"}).childNodes[0].attrs.class, "ic alone");
  const late = el("button", {icon: "fit"});  // words that come later get their gap
  relabel(late, "Fit width");
  assert.equal(late.childNodes[0].attrs.class, "ic");
  const plain = el("button", {text: "Plain"});
  relabel(plain, "Still plain");
  assert.deepEqual(nameOf(plain), []);
});

test("every way an issue can stand has an icon", () => {
  for (const status of ["Have", "Have digital", "Have scan", "Wanted", "Skipped", "Missing file", "Dead end", "Not out yet", "anything"]) {
    const [name, cls] = icons.stateIcon({status});
    assert.ok(drawn.has(name), status);
    assert.match(cls, /^state ink-/);
  }
});

test("no typed symbols stand in for icons", () => {
  const hits = code.flatMap(([f, text]) => text.split("\n").filter((l) => /[★✓✗↑↓×‹▸↗]/.test(l) && !/^\s*\/\//.test(l)).map((l) => f + ": " + l.trim()));
  assert.deepEqual(hits, []);
});
