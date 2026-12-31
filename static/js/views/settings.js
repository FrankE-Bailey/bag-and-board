// Settings: a side menu of groups, one shown at a time, each with one Save bar for everything changed in it.
// Logins and keys are typed here and kept by the server: it only ever says whether one is set.
import {el, api, leave} from "../core.js";
import {href} from "../route.js";
import {GROUPS, groupOf, settingsPatch, folders} from "../settings-model.js";
import * as G from "./settings-groups.js";

const GROUP_PICS = {connections: "test", searching: "search", library: "library", filetypes: "pages", languages: "details", comicvine: "explore", display: "display", notifications: "bell", login: "key", backups: "backup"};
const clone = (x) => JSON.parse(JSON.stringify(x));

export function render(root, params = {}) {
  const group = groupOf(params.group);
  const ctx = {S: null, D: null, SRC: null, CV: {set: false, clear: false, typed: ""}, MT: {set: false, clear: false, typed: ""},
               gone: false, statusTimer: null, statusGen: 0};
  const msg = el("span", {class: "muted small"});
  const body = el("div", {class: "settings-body"}, el("div", {class: "muted", text: "Loading…"}));
  const saveBtn = el("button", {icon: "save", type: "button", class: "primary", text: "Save"});
  const discardBtn = el("button", {icon: "close", type: "button", text: "Discard"});
  const barMsg = el("span", {class: "small", text: "Unsaved changes"});
  const bar = el("div", {class: "savebar", hidden: true}, barMsg, el("span", {class: "acts-inline"}, discardBtn, saveBtn));
  const nav = el("nav", {class: "settings-nav", "aria-label": "Settings groups"},
    ...GROUPS.map((g) => el("a", {href: href("settings", {group: g.id}), class: g === group ? "on" : "",
      "aria-current": g === group ? "page" : null}, el("span", {icon: GROUP_PICS[g.id], text: g.title}), el("span", {class: "muted small", text: g.hint}))));
  root.append(el("section", {class: "panel"},
    el("div", {class: "bar"}, el("strong", {text: "Settings"}), msg),
    el("div", {class: "settings-layout"}, nav,
      el("div", {class: "settings-main"}, el("h2", {text: group.title}), body, bar))));

  const say = (text) => { msg.textContent = text ? "· " + text : ""; };
  const sourcesDirty = () => group.sources && ctx.SRC && JSON.stringify(G.sourcesBody(ctx)) !== ctx.SRC.saved;
  const cvDirty = () => group.cvKey && !!(ctx.CV.typed || ctx.CV.clear);
  const metronDirty = () => group.cvKey && !!(ctx.MT.typed || ctx.MT.clear);
  const notifyDirty = () => group.notify && ctx.NOT && JSON.stringify(G.notificationsBody(ctx)) !== ctx.NOT.saved;
  const patch = () => {
    if (!ctx.S) return {};
    const d = {...ctx.D};
    if (group.keys.includes("variant_sources")) d.variant_sources = folders(d.variant_sources);
    return settingsPatch(ctx.S, d, group.keys);
  };
  const dirty = () => !!ctx.S && (Object.keys(patch()).length > 0 || sourcesDirty() || cvDirty() || metronDirty() || notifyDirty());

  function changed() {
    const was = bar.hidden;
    bar.hidden = !dirty();
    if (was && !bar.hidden) { barMsg.textContent = "Unsaved changes"; barMsg.className = "small"; }
  }
  function draw() {
    body.replaceChildren(...G[group.id](ctx));
    changed();
  }
  Object.assign(ctx, {say, changed, draw});

  function takeSaved() {
    ctx.D = clone(ctx.S);
    ctx.CV.typed = ""; ctx.CV.clear = false;
    ctx.MT.typed = ""; ctx.MT.clear = false;
  }
  discardBtn.onclick = () => {
    takeSaved();
    if (ctx.SRC) G.takeSources(ctx, ctx.SRC.raw);
    if (ctx.NOT) G.takeNotifications(ctx, ctx.NOT.raw);
    draw(); say("changes discarded");
  };
  saveBtn.onclick = async () => {
    const problem = group.id === "searching" ? G.searchingProblem(ctx) : null;
    if (problem) { barMsg.textContent = problem; barMsg.className = "small bad"; return; }
    saveBtn.disabled = discardBtn.disabled = true;
    barMsg.textContent = "Saving…"; barMsg.className = "small";
    try {
      const p = patch();
      if (Object.keys(p).length) Object.assign(ctx.S, await api("/api/settings", p));
      if (sourcesDirty()) G.takeSources(ctx, await api("/api/settings/sources", G.sourcesBody(ctx)));
      if (notifyDirty()) G.takeNotifications(ctx, await api("/api/settings/notifications", G.notificationsBody(ctx)));
      if (cvDirty()) Object.assign(ctx.S, await api("/api/settings/comicvine", {key: ctx.CV.typed ? ctx.CV.typed : ""}));
      if (metronDirty()) Object.assign(ctx.S, await api("/api/settings/metron", {token: ctx.MT.typed || ""}));
      takeSaved();
      draw(); say(group.title + " saved");
    } catch (e) {  // what did save stays saved; the rest stays in the draft to fix and save again
      barMsg.textContent = e.message; barMsg.className = "small bad";
    }
    saveBtn.disabled = discardBtn.disabled = false;
  };

  const ask = () => (dirty() ? `You have unsaved changes in ${group.title}. Leave without saving them?` : null);
  const onUnload = (e) => { if (dirty()) { e.preventDefault(); e.returnValue = ""; } };
  leave.guard = ask;
  window.addEventListener("beforeunload", onUnload);

  Promise.all([api("/api/settings"), api("/api/settings/sources").catch(() => null),
               group.notify ? api("/api/settings/notifications").catch(() => null) : null])
    .then(([s, src, nt]) => {
      if (ctx.gone) return; ctx.S = s; takeSaved(); if (src) G.takeSources(ctx, src);
      if (nt) G.takeNotifications(ctx, nt);
      draw();
    })
    .catch(e => body.replaceChildren(el("div", {class: "empty", text: e.message})));
  return () => {
    ctx.gone = true; clearTimeout(ctx.statusTimer);
    if (leave.guard === ask) leave.guard = null;
    window.removeEventListener("beforeunload", onUnload);
  };
}
