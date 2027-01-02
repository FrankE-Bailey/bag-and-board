import test from "node:test";
import assert from "node:assert/strict";

class Node {
  constructor(t) { this.nodeName = t; this.nodeType = 1; this.kids = []; this.attrs = {}; this.on = {}; this.style = {}; this.up = null; this.offsetWidth = 200; this.offsetHeight = 100; this.scrollTop = 0; this.scrollLeft = 0; this.clientWidth = 1000; this.clientHeight = 800; }
  setAttribute(k, v) { this.attrs[k] = v; }
  hasAttribute(k) { return k in this.attrs; }
  addEventListener(k, f) { this.on[k] = f; }
  removeEventListener() {}
  append(...k) { for (const x of k) { const n = x.nodeType ? x : doc.createTextNode(String(x)); n.up = this; this.kids.push(n); } }
  replaceChildren(...k) { this.kids = []; this.append(...k); }
  remove() { if (this.up) this.up.kids = this.up.kids.filter((x) => x !== this); this.up = null; }
  contains(x) { for (let n = x; n; n = n.up) if (n === this) return true; return false; }
  closest(t) { for (let n = this; n; n = n.up) if (n.nodeName === t) return n; return null; }
  get isConnected() { return doc.body.contains(this); }
  getBoundingClientRect() { return this.rect || {left: 0, top: 0, right: 0, bottom: 0}; }
  set textContent(v) { this.kids = v ? [doc.createTextNode(v)] : []; }
  get textContent() { return this.kids.map((k) => k.textContent).join(""); }
}
const heard = {};
const doc = globalThis.document = {createElement: (t) => new Node(t), createElementNS: (ns, t) => new Node(t),
  createTextNode: (t) => ({nodeType: 3, textContent: t}), querySelector: () => null,
  addEventListener: (k, f) => { heard[k] = f; }, removeEventListener: (k) => { delete heard[k]; }};
doc.body = new Node("body");
doc.documentElement = {clientWidth: 1000};
globalThis.window = {scrollX: 0, scrollY: 0, innerHeight: 800};
const {addToList} = await import("../../static/js/listpick.js");

let waiting = [], sent = [];
globalThis.fetch = (path, o) => new Promise((ok) => {
  sent.push([path, o && o.body]);
  const answer = path === "/api/lists/names" ? {lists: [{list_id: 7, name: "Later"}]} : path.includes("holding") ? {lists: []} : {added: 1};
  waiting.push(() => ok({ok: true, status: 200, json: async () => answer}));
});
const settle = async () => { for (let n = 0; n < 6; n++) { waiting.splice(0).forEach((f) => f()); await new Promise((r) => setTimeout(r, 2)); } };
const menus = (n) => n.kids.filter((k) => k.attrs && /rl-menu/.test(k.className || ""));
function setup(dialog) {
  doc.body = new Node("body"); waiting = []; sent = [];
  const host = dialog ? new Node("dialog") : doc.body;
  if (dialog) doc.body.append(host);
  const b = new Node("button"); b.rect = {left: 100, top: 180, right: 160, bottom: 200}; host.append(b);
  return [host, b];
}

test("the menu opens in the big cover view, not behind it", async () => {
  const [dialog, b] = setup(true);
  addToList(b, ["i1"]); await settle();
  assert.equal(menus(dialog).length, 1);
  assert.equal(menus(doc.body).length, 0);
});

test("the menu shows at once, and more clicks never stack more of them", async () => {
  const [host, b] = setup(false);
  addToList(b, ["i1"]);
  assert.equal(menus(host).length, 1, "before the server has answered");
  addToList(b, ["i1"]); addToList(b, ["i1"]); await settle();
  assert.equal(menus(host).length, 1);
  assert.match(menus(host)[0].textContent, /Later/);
});

test("a menu that went away with its view doesn't swallow the next click", async () => {
  const [dialog, b] = setup(true);
  addToList(b, ["i1"]); await settle();
  dialog.remove();
  const [host, c] = setup(false);
  addToList(c, ["i2"]); await settle();
  assert.equal(menus(host).length, 1);
});

test("choosing a list adds the issue and says so where the click was", async () => {
  const [dialog, b] = setup(true);
  addToList(b, ["i1"]); await settle();
  const row = menus(dialog)[0].kids.find((k) => /Later/.test(k.textContent));
  row.on.click({stopPropagation() {}}); await settle();
  assert.deepEqual(sent.at(-1), ["/api/lists/7/items", '{"issue_ids":["i1"]}']);
  assert.match(menus(dialog)[0].textContent, /Added to Later/);
});

test("a whole series: its issues are asked for only once a list is picked", async () => {
  const [host, b] = setup(false);
  let asked = 0;
  addToList(b, {title: "Add the 2 issues you have to:", ids: async () => { asked++; return ["i1", "i2"]; }}); await settle();
  assert.equal(asked, 0);
  assert.match(menus(host)[0].textContent, /^Add the 2 issues you have to:/);
  const row = menus(host)[0].kids.find((k) => /Later/.test(k.textContent));
  row.on.click({stopPropagation() {}}); await settle();
  assert.equal(asked, 1);
  assert.deepEqual(sent.at(-1), ["/api/lists/7/items", '{"issue_ids":["i1","i2"]}']);
});
