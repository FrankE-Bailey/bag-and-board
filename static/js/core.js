// DOM helpers shared by every view. Data from the server is only ever set as text or attributes: never as HTML.
import {ago} from "./format.js";
import {href} from "./route.js";
import {icon} from "./icons.js";

// a button to a series' page, shown wherever a filing or an added series is reported; null without an id
export function seriesButton(id, text = "Open series") {
  if (id == null || id === "") return null;
  return el("a", {icon: "library", class: "button small", href: href("series", {id: String(id)}), text, onclick: (e) => e.stopPropagation()});
}

export const $ = (s, root = document) => root.querySelector(s);

// icon: a name from icons.svg, drawn before the text
export function el(tag, attrs, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (k === "icon") continue;
    else if (k === "text") e.textContent = v;
    else if (k === "class") e.className = v;
    else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else if (v !== false && v != null) e.setAttribute(k, v === true ? "" : v);
  }
  if (attrs && attrs.icon) {
    const text = attrs.text == null ? "" : String(attrs.text);
    e.textContent = "";
    e.append(icon(attrs.icon, text || kids.length ? "" : "alone"));
    if (text) e.append(document.createTextNode(text));
  }
  for (const k of kids) if (k != null) e.append(k.nodeType ? k : document.createTextNode(String(k)));
  // text boxes show a clear (×) once they hold something; the CSS keys that off :placeholder-shown
  if (tag === "input" && CLEARABLE.has(e.type) && !e.hasAttribute("placeholder")) e.setAttribute("placeholder", " ");
  return e;
}

// change an element's words and keep its icon (or give it another)
export function relabel(e, text, name) {
  const had = [...e.childNodes].find((n) => n.nodeName === "svg");
  const pic = name ? icon(name) : had;
  if (pic) pic.setAttribute("class", text ? "ic" : "ic alone");
  e.replaceChildren(...(pic ? [pic] : []), text);
}

const CLEARABLE = new Set(["text", "search"]);
// a click on a text box's × empties it and tells its listeners, as if the person had deleted the text
export function clearOnX(doc) {
  const hit = (ev) => {
    const i = ev.target;
    if (!(i instanceof HTMLInputElement) || !CLEARABLE.has(i.type) || !i.value || i.disabled || i.readOnly) return false;
    return ev.clientX > i.getBoundingClientRect().right - 26;
  };
  doc.addEventListener("mousedown", (ev) => {
    if (ev.button !== 0 || !hit(ev)) return;
    ev.preventDefault();
    const i = ev.target;
    i.value = "";
    i.dispatchEvent(new Event("input", {bubbles: true}));
    i.dispatchEvent(new Event("change", {bubbles: true}));
    i.focus();
  });
  doc.addEventListener("mousemove", (ev) => {
    if (ev.target instanceof HTMLInputElement) ev.target.classList.toggle("on-x", hit(ev));
  });
}

export async function api(path, body) {
  const r = await fetch(path, body === undefined ? {} : {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)});
  let data = null;
  try { data = await r.json(); } catch (e) { data = {error: "Bad response from server"}; }
  if (r.status === 401) location.reload();  // this device's key has ended: the login page comes in the app's place
  if (!r.ok) throw Object.assign(new Error((data && data.error) || ("HTTP " + r.status)), {status: r.status});
  return data;
}

export const store = {
  get(k, d) { try { return localStorage.getItem(k) || d; } catch (e) { return d; } },
  set(k, v) { try { localStorage.setItem(k, v); } catch (e) {} },
};

// what the shell knows that views need: AirDC++'s health, and events ("health", "restart", "filed", "queue")
export const app = {airdcOk: false, run: null, bus: new EventTarget()};
// a page with unsaved changes sets guard: () => a question to ask before leaving it, or null when there's nothing to lose
export const leave = {guard: null};
export function emit(name, detail) { app.bus.dispatchEvent(new CustomEvent(name, {detail})); }
export function on(name, fn) {
  const h = (e) => fn(e.detail);
  app.bus.addEventListener(name, h);
  return () => app.bus.removeEventListener(name, h);
}

// a time that keeps saying how long ago it was (the shell refreshes every .ago[data-t] each second)
export function agoEl(t, cls) {
  return el("span", {class: "ago " + (cls || ""), "data-t": String(t), text: ago(t),
                     title: new Date(t * 1000).toLocaleString()});
}

// the strip under the header for a message the user should see and dismiss
export function notice(text) {
  const box = $("#dlmsg");
  if (!box) return;
  box.replaceChildren(el("span", {text}), el("button", {type: "button", icon: "close", onclick: () => notice(""), text: "dismiss"}));
  box.style.display = text ? "block" : "none";
}
