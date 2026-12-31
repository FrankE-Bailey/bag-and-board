// The shell: nav, the router that swaps views, health, the queue panel and the activity pane.
import {$, el, api, store, app, emit, on, agoEl, leave, seriesButton, clearOnX, notice} from "./core.js";
import {ago} from "./format.js";
import {icon, VIEW_ICONS} from "./icons.js";
import {parse, href} from "./route.js";
import {MENU, placeOf, counts, seenNow, fresh, target, healthPills} from "./menu.js";
import {canCancel, cancelLabel, cancelAsk, cancelSaid, sourcePill, placeWords} from "./queue-model.js";

const finder = () => import("./finder.js");
const work = () => import("./views/work.js");
const VIEWS = {
  home: () => import("./views/dashboard.js"),
  library: () => import("./views/library.js"),
  series: () => import("./views/series.js"),
  "variants-of": () => import("./views/variants.js"),
  "extra-covers": () => import("./views/extracovers.js"),
  bundles: () => import("./views/bundles.js"),
  damaged: () => import("./views/damaged.js"),
  connecting: () => import("./views/connecting.js"),
  wanted: finder, all: finder, upgrade: finder, "find-variants": finder, "better-copies": finder,
  "dead-ends": work, unmatched: work, duplicates: work, variants: work, rename: work, history: work,
  "auto-log": () => import("./views/autolog.js"),
  settings: () => import("./views/settings.js"),
  explore: () => import("./views/explore.js"),
  releases: () => import("./views/releases.js"),
  lists: () => import("./views/lists.js"),
  diary: () => import("./views/diary.js"),
  pile: () => import("./views/pile.js"),
  keys: () => import("./views/keys.js"),
  read: () => import("./views/read.js"),
};

/* ---------- the menu, and the tabs of the section that's open ---------- */
const SEEN = "bnb.upkeep-seen";
const N = {now: {}, seen: {}, at: 0, view: "home"};
try { N.seen = JSON.parse(store.get(SEEN, "{}")) || {}; } catch (e) { /* nothing seen yet, then */ }
// new links in place of the old ones, keeping the keyboard on the one it was on
function redraw(box, links) {
  const i = [...box.children].indexOf(document.activeElement);
  box.replaceChildren(...links);
  if (i >= 0 && links[i]) links[i].focus();
}
function drawMenu() {
  const {item, tab} = placeOf(N.view), news = fresh(N.seen, N.now);
  const many = Object.values(news).reduce((a, b) => a + b, 0);
  redraw($("#nav"), MENU.map((m) => el("a", {href: href(target(m, m.news ? news : {})), "data-view": m.view, icon: m.icon, text: m.text,
    class: m === item ? "on" : "", "aria-current": m === item ? (m.tabs.length ? "true" : "page") : null},
    m.news && many ? el("span", {class: "news", text: many > 99 ? "99+" : String(many), "aria-label": many + " new", title: many + " new since you last looked"}) : null)));
  const box = $("#tabs");
  box.hidden = !(item && item.tabs.length);
  redraw(box, (item ? item.tabs : []).map((t) => el("a", {href: href(t.view), icon: VIEW_ICONS[t.view], text: t.text, class: t === tab ? "on" : "",
    "aria-current": t === tab ? "page" : null}, N.now[t.view] ? el("span", {class: "n" + (news[t.view] ? " new" : ""), text: N.now[t.view].toLocaleString("en-US")}) : null)));
}
function look() {  // what's on the page that's open has been seen
  N.seen = seenNow(N.seen, N.now, N.view);
  store.set(SEEN, JSON.stringify(N.seen));
  drawMenu();
}
async function count(old = 0) {  // unless it was done in the last `old` ms: the library's report takes a while
  if (Date.now() - N.at < old) return;
  N.at = Date.now();
  const got = (path) => api(path).catch(() => null);
  const [library, waiting, dead, drop] = await Promise.all(["/api/library", "/api/dashboard/waiting", "/api/dead-ends", "/api/drop"].map(got));
  N.now = {...N.now, ...counts({library, waiting, dead, drop})};
  const box = $("#tabs"), at = box.scrollLeft;
  look();
  box.scrollLeft = at;
  const on = box.querySelector(".on");  // the numbers made the tabs wider: the open one may have gone off the edge
  if (on && (on.offsetLeft < box.scrollLeft || on.offsetLeft + on.offsetWidth > box.scrollLeft + box.clientWidth)) centre();
}
function centre() {
  const on = document.querySelector("#tabs .on"), box = $("#tabs");
  if (on) box.scrollLeft = on.offsetLeft - (box.clientWidth - on.offsetWidth) / 2;
}
function openMenu(view) {
  N.view = view;
  look();
  centre();
  if (placeOf(view).item?.tabs.length) count(20000);
}

/* ---------- router ---------- */
let cleanup = null, seq = 0, shownHash = null;
async function show() {
  if (leave.guard && shownHash !== null && location.hash !== shownHash) {
    const ask = leave.guard();
    if (ask && !confirm(ask)) { history.replaceState(null, "", shownHash || "#/"); return; }  // no hashchange: stay put
  }
  shownHash = location.hash;
  const {view, params} = parse(location.hash);
  const mine = ++seq;
  if (cleanup) { try { cleanup(); } catch (e) { console.error(e); } cleanup = null; }
  openMenu(view);
  const root = $("#view");
  root.replaceChildren(el("div", {class: "empty", text: "Loading…"}));
  const load = VIEWS[view];
  if (!load) return root.replaceChildren(el("div", {class: "panel"}, el("div", {class: "empty", text: "This page isn't built yet."})));
  let mod;
  try { mod = await load(); } catch (e) { return root.replaceChildren(el("div", {class: "empty", text: "Couldn't load the page: " + e.message})); }
  if (mine !== seq) return;
  root.replaceChildren();
  cleanup = mod.render(root, {view, ...params}) || null;
}

/* ---------- health ---------- */
const AIRDC_MSG = {unreachable: "AirDC++ isn't reachable — is it running with the Web Server on?",
  login_failed: "AirDC++ login failed — check the user and password in config.ini",
  no_hubs: "AirDC++ has no hubs connected"};
async function health() {
  let h;
  try { h = await api("/api/health"); } catch (e) { h = {catalogue: "server not reachable", airdcpp: "?"}; }
  const box = $("#health"); box.replaceChildren();
  const src = h.sources || {dc: h.airdcpp};
  box.append(...healthPills(h).map((p) => el("a", {class: "pill " + p.cls, href: href("settings", {group: "connections"}), text: p.text, title: p.title || null})));
  const msgs = [];
  if (h.catalogue !== "ok") msgs.push(h.catalogue);
  if (src.dc !== "off" && h.airdcpp !== "ok") msgs.push(AIRDC_MSG[h.airdcpp] || ("AirDC++: " + h.airdcpp));
  if (!Object.values(src).some(v => v === "ok")) msgs.push("No source can search right now — check Settings → Connections.");
  $("#banner").textContent = msgs.join("  ·  ");
  $("#banner").style.display = msgs.length ? "block" : "none";
  // searching and downloading need one working source, not AirDC++ in particular
  app.airdcOk = Object.values(src).some(v => v === "ok");
  if (h.run) {
    // a new run id means the finder restarted: any search on screen died with the old run
    if (app.run && h.run !== app.run) emit("restart");
    app.run = h.run;
  }
  emit("health", h);
}

/* ---------- queue ---------- */
const filed = new Set();
$("#q-sweep").addEventListener("click", async (e) => {
  e.target.disabled = true;
  try { await api("/api/queue/sweep", {}); } catch (err) { notice("Couldn't sweep the queue: " + err.message); }
  loadQueue();
});
async function loadQueue() {
  let items;
  try { items = (await api("/api/queue")).items; } catch (e) { return; }
  const q = $("#queue");
  $("#q-sweep").disabled = !items.some(it => !it.held && (it.filed || it.state === "failed"));
  if (!items.length) return q.replaceChildren(el("div", {class: "empty", icon: "big-getting", text: "Nothing queued."}));
  q.replaceChildren(...items.map(it => {
    let st;
    const [pic, look] = it.held || it.state === "failed" ? ["held", "bad"] : it.filed ? ["bagged", "have"] : it.state === "queued" ? ["getting", "wait"] : ["getting", "get"];
    if (it.held) {
      // the app couldn't file it: the download waits in staging until Retry filing
      const retry = el("button", {icon: "retry", type: "button", class: "small", text: "Retry filing", onclick: async () => {
        retry.disabled = true;
        try { await api("/api/filing/retry", {issue_id: it.issue_id}); loadQueue(); }
        catch (e) { retry.disabled = false; retry.title = e.message; }
      }});
      st = el("span", {class: "st-failed"}, el("span", {text: "held: " + (it.error || "") + " "}), retry);
    } else if (it.state === "failed") st = el("span", {class: "st-failed", text: "failed: " + (it.error || "")});
    else if (it.filed) st = el("span", {class: "st-finished"}, el("span", {text: (it.msg || "filed") + " "}), seriesButton(it.comic_id));
    else if (it.state === "finished") st = el("span", {class: it.msg ? "st-failed" : "muted", text: it.msg || "filing…"});
    else st = el("span", {class: "muted", text: placeWords(it) || it.state, title: placeWords(it) ? "Asked again every two minutes" : null});
    const stop = !canCancel(it) ? null : el("button", {icon: "stop", type: "button", class: "small", text: cancelLabel(it), onclick: async () => {
      const ask = cancelAsk(it, items);
      if (ask && !confirm(ask)) return;
      stop.disabled = true;
      try { await api("/api/queue/cancel", {issue_id: it.issue_id}); notice(cancelSaid(it)); }
      catch (e) { notice("Couldn't cancel " + it.series + " #" + it.number + ": " + e.message); }
      loadQueue();
    }});
    const from = sourcePill(it);
    const pct = Math.round((it.progress || 0) * 100);
    return el("div", {class: "row ink-" + look}, icon(pic, "state"), el("div", {class: "qmain"},
      el("div", {}, el("div", {text: (it.series ? it.series + " #" + it.number : "Issue " + it.issue_id) + (it.variant ? " · variant cover" : "") + " "},
        from ? el("span", {class: from.cls, text: from.text}) : null),
        el("div", {class: "muted small", text: it.pack ? "in pack " + (it.pack_name || it.name || "") : it.name || ""})),
      it.filed || it.state === "failed" ? null : el("span", {class: "prog", title: pct + "%"}, el("i", {style: "width:" + pct + "%"})),
      el("div", {class: "qst"}, st, it.since ? agoEl(it.since, "muted small") : null, stop)));
  }));
  const newly = items.filter(it => it.filed && !filed.has(it.issue_id));
  newly.forEach(it => filed.add(it.issue_id));
  if (newly.length) emit("filed", newly);
}

/* ---------- activity pane: what the backend is doing, as it happens ---------- */
const A = {after: 0, all: [], open: store.get("mad.act", "open") === "open", polls: store.get("mad.actpoll", "0") === "1",
           unseen: 0, timer: null};
function actRow(e) {
  const row = el("div", {class: "ae" + (e.level === "error" ? " error" : "") + (e.poll ? " poll" : "") + (e.detail.length ? " has" : "")},
    agoEl(e.t, "t"),
    el("span", {class: "src src-" + e.src, text: e.src}),
    el("span", {class: "m", text: e.msg}), e.detail.length ? icon("right") : "");
  if (e.detail.length) row.addEventListener("click", () => {
    const open = row.querySelector("pre");
    if (open) { open.remove(); return; }
    row.append(el("pre", {text: e.detail.join(String.fromCharCode(10))}));
  });
  return row;
}
function actRender(entries, reset) {
  const list = $("#act-list");
  const atBottom = list.scrollHeight - list.scrollTop - list.clientHeight < 30;
  if (reset) list.textContent = "";
  for (const e of entries) if (A.polls || !e.poll) list.append(actRow(e));
  while (list.childElementCount > 800) list.firstElementChild.remove();
  if (atBottom || reset) list.scrollTop = list.scrollHeight;
}
function actBadge() {
  const b = $("#act-badge");
  b.textContent = A.unseen > 99 ? "99+" : String(A.unseen);
  b.style.display = !A.open && A.unseen ? "inline-block" : "none";
}
async function actPoll() {
  try {
    const r = await api("/api/activity?after=" + A.after);
    if (r.entries.length) {
      A.after = r.entries[r.entries.length - 1].seq;
      A.all.push(...r.entries);
      if (A.all.length > 1500) A.all.splice(0, A.all.length - 1500);
      actRender(r.entries, false);
      if (!A.open) { A.unseen += r.entries.filter((e) => A.polls || !e.poll).length; actBadge(); }
    }
  } catch (e) { /* server restarting; try again next tick */ }
  A.timer = setTimeout(actPoll, A.open ? 1500 : 4000);
}
function actSetOpen(open) {
  A.open = open; store.set("mad.act", open ? "open" : "closed");
  $("#act").classList.toggle("closed", !open);
  $("#act-toggle").textContent = open ? "Hide" : "Show";
  $("#act-toggle").setAttribute("aria-expanded", String(open));
  document.querySelector("main").style.paddingBottom = open ? "" : "60px";
  if (open) { A.unseen = 0; actBadge(); const l = $("#act-list"); l.scrollTop = l.scrollHeight; }
}

/* ---------- wiring ---------- */
clearOnX(document);
drawMenu();
on("filed", () => count(20000));
setInterval(() => { if (!document.hidden) count(); }, 300000);
document.addEventListener("visibilitychange", () => { if (!document.hidden) count(300000); });
$("#q-sweep").prepend(icon("sweep"));
$("#act strong").prepend(icon("activity"));
$("#act-toggle").addEventListener("click", () => actSetOpen(!A.open));
$("#act-clear").addEventListener("click", () => { A.all = []; $("#act-list").textContent = ""; });
$("#act-poll").checked = A.polls;
$("#act-poll").addEventListener("change", (ev) => {
  A.polls = ev.target.checked; store.set("mad.actpoll", A.polls ? "1" : "0"); actRender(A.all, true);
});
setInterval(() => document.querySelectorAll(".ago[data-t]").forEach((x) => { x.textContent = ago(+x.dataset.t); }), 1000);
on("queue", loadQueue);
window.addEventListener("hashchange", show);
actSetOpen(A.open);
actPoll();
loadQueue(); setInterval(loadQueue, 5000);
// the app opens on the dashboard, or on the library when Settings → Display says so
async function startPage() {
  if (!["", "#", "#/"].includes(location.hash)) return;
  try { if ((await api("/api/settings")).start_dashboard === false) history.replaceState(null, "", "#/library"); }
  catch (e) { /* the dashboard, then */ }
}
count();
health().then(startPage).then(show); setInterval(health, 15000);
