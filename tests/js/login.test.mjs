import test from "node:test";
import assert from "node:assert/strict";

// the login page stands alone, so a small stand-in for the browser is enough
const parts = {}, heard = {}, sent = [];
let answer = () => ({ok: true, status: 200, json: async () => ({ready: true})}), reloads = 0;
globalThis.document = {getElementById: (id) => parts[id] ??= {hidden: true, textContent: "", addEventListener() {}, focus() {}, select() {}}};
globalThis.location = {hash: "", reload: () => { reloads++; }};
globalThis.history = {replaceState: () => { location.hash = "#/"; }};
globalThis.addEventListener = (name, fn) => { heard[name] = fn; };
globalThis.fetch = async (path, o) => { sent.push(o && o.body ? JSON.parse(o.body) : null); return answer(o); };
const settle = () => new Promise((r) => setTimeout(r, 10));

test("a QR code scanned while the login page is open already logs in", async () => {
  await import("../../static/js/login.js");
  await settle();
  assert.deepEqual([sent, parts.form.hidden, reloads], [[null], false, 0]);
  assert.ok(heard.hashchange, "nothing listens for a new address");
  location.hash = "#pair=abc";  // only this part of the address changes, so the browser doesn't load the page again
  heard.hashchange();
  await settle();
  assert.deepEqual([sent[1], reloads, location.hash], [{code: "abc"}, 1, "#/"]);
});

test("one that has run out says so, and the next one still works", async () => {
  answer = (o) => o && o.body ? {ok: false, status: 401, json: async () => ({error: "That QR code has run out."})} : {ok: true, json: async () => ({ready: true})};
  location.hash = "#pair=old"; heard.hashchange(); await settle();
  assert.deepEqual([parts.says.textContent, parts.form.hidden, reloads], ["That QR code has run out.", false, 1]);
  answer = () => ({ok: true, json: async () => ({})});
  location.hash = "#pair=new"; heard.hashchange(); await settle();
  assert.equal(reloads, 2);
});

test("any other change of address is left alone", async () => {
  const n = sent.length;
  location.hash = "#/library"; heard.hashchange(); await settle();
  assert.equal(sent.length, n);
});
