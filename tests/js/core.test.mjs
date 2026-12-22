import test from "node:test";
import assert from "node:assert/strict";

// a minimal document: just enough for el(), and any attempt to parse HTML fails the test
class Node {
  constructor(tag) { this.tag = tag; this.attrs = {}; this.kids = []; this.listeners = {}; this.nodeType = 1; this._text = ""; }
  set innerHTML(v) { throw new Error("innerHTML used: " + v); }
  set outerHTML(v) { throw new Error("outerHTML used"); }
  insertAdjacentHTML() { throw new Error("insertAdjacentHTML used"); }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  addEventListener(k, f) { this.listeners[k] = f; }
  append(...k) { this.kids.push(...k); }
  set textContent(v) { this._text = String(v); this.kids = []; }
  get textContent() { return this._text + this.kids.map((k) => k.textContent).join(""); }
}
globalThis.document = {
  createElement: (t) => new Node(t),
  createTextNode: (t) => ({nodeType: 3, textContent: String(t)}),
  querySelector: () => null,
};
const {el} = await import("../../static/js/core.js");

test("el never parses HTML", () => {
  const evil = '<img src=x onerror="alert(1)">';
  const a = el("span", {text: evil});
  assert.equal(a.textContent, evil);
  assert.equal(a.kids.length, 0);
  const b = el("a", {title: evil, href: "#/x", class: "c"}, evil, 5, null, el("b", {text: "kid"}));
  assert.equal(b.attrs.title, evil);
  assert.equal(b.className, "c");
  assert.equal(b.kids.length, 3);
  assert.equal(b.kids[0].nodeType, 3);
  assert.equal(b.kids[0].textContent, evil);
  assert.equal(b.kids[1].textContent, "5");
  assert.equal(b.kids[2].tag, "b");
});

test("el attributes and handlers", () => {
  let clicked = 0;
  const e = el("button", {onclick: () => clicked++, disabled: false, hidden: true, "data-x": 0, title: null});
  e.listeners.click();
  assert.equal(clicked, 1);
  assert.equal("disabled" in e.attrs, false);
  assert.equal(e.attrs.hidden, "");
  assert.equal(e.attrs["data-x"], "0");
  assert.equal("title" in e.attrs, false);
});
