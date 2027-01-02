// The library home: a card per series with its cover and counts, filters, and Add series.
import {el, api, store, on} from "../core.js";
import {icon} from "../icons.js";
import {href} from "../route.js";
import {filterSeries, sortSeries, dirFor, countLine, indexNote, toGoText} from "../shelf.js";
import {openAddSeries} from "../addseries.js";
import {surprise} from "../pile.js";
import {badge} from "../trades.js";
import {addToList, onLists} from "../listpick.js";
import {listState} from "../lists-model.js";
import {isHad} from "../fields.js";
import {fillGrid} from "../cards.js";
import {menuGroups, keepChoice, groupByFranchise} from "../franchises.js";

const KEY = "mad.shelf";
const SORT_NAMES = {name: "Name", year: "Year", publisher: "Publisher", total: "Issues", have: "Share had",
                    wanted: "Wanted", scans: "Scans", digital: "Share digital", unread: "Unread", togo: "Nearly complete",
                    added: "Date added"};

export function initials(name) {
  return String(name || "?").split(/\s+/).filter(Boolean).slice(0, 2).map(w => w[0]).join("").toUpperCase();
}

export function placeholder(text, cls) {
  return el("div", {class: "noimg " + (cls || ""), "aria-hidden": "true"}, el("span", {text}));
}

let listed = new Map();  // what's on a reading list, as last heard
function showListed(b, r) {
  const s = listState(listed, r.comic_id, r.have);
  b.dataset.listed = s.state;
  b.title = s.says + ". Add the issues you have";
  b.setAttribute("aria-label", r.name + ": " + s.says.toLowerCase() + ". Add to a reading list");
}
// the cards on the page now, coloured by what's on a list
export async function colourLists(root) {
  try { listed = await onLists(); } catch (e) { return; }  // grey until it's known
  root.querySelectorAll(".to-list").forEach((b) => b.recolour());
}
// every issue here of a series, onto a reading list
function listButton(r) {
  const n = r.have, ids = async () => (await api("/api/series/" + encodeURIComponent(r.comic_id) + "/gallery")).issues.filter(isHad).map((i) => i.issue_id);
  const b = el("button", {type: "button", class: "to-list", icon: "lists",
    onclick: (e) => { e.stopPropagation(); addToList(e.currentTarget, {title: n === 1 ? "Add the issue you have to:" : "Add the " + n + " issues you have to:", ids}); }});
  b.recolour = () => showListed(b, r);
  b.recolour();
  return b;
}

// a series as a card: cover, name and counts, and + List when there's something of it here
export function seriesCard(r) {
  const img = el("img", {src: "/api/cover/series/" + encodeURIComponent(r.comic_id) + "?size=thumb" + (r.own_cover ? "&own=" + r.own_cover : ""), alt: "", loading: "lazy", decoding: "async"});
  img.addEventListener("error", () => img.replaceWith(placeholder(initials(r.name))));
  const badges = el("div", {class: "badges"});
  if (badge(r.format)) badges.append(el("span", {class: "badge fmt", icon: "trade", text: badge(r.format)}));
  if (r.wanted) badges.append(el("span", {class: "badge wanted", icon: "wanted", text: r.wanted + " wanted"}));
  if (toGoText(r)) badges.append(el("span", {class: "badge togo", text: toGoText(r), title: "You have " + r.have + " of the " + r.total + " out so far"}));
  if (r.scans) badges.append(el("span", {class: "badge scan", icon: "scan", text: r.scans + " scans"}));
  const card = el("a", {class: "card", href: href("series", {id: r.comic_id}), title: r.name + (r.publisher ? " — " + r.publisher : "")},
    el("div", {class: "cover"}, img),
    el("div", {class: "cap"},
      el("div", {class: "title"}, el("span", {text: r.name}), " ", el("span", {class: "muted", text: r.year ? "(" + r.year + ")" : ""})),
      el("div", {class: "muted small", text: countLine(r)}), badges));
  return el("div", {class: "card-at"}, card, r.have ? listButton(r) : null);
}

export function render(root, params = {}) {
  if (params.add) {  // from another page's Add series: open it here, searching for that name
    history.replaceState(null, "", "#/library");
    setTimeout(() => openAddSeries(params.add), 0);
  }
  let saved = {};
  try { saved = JSON.parse(store.get(KEY, "{}")) || {}; } catch (e) { saved = {}; }
  const ALL = {q: "", publisher: "", franchise: "", run: "any", format: "all", reading: "any", wanted: false, missing: false, scans: false};
  const f = Object.assign({...ALL, sort: "name", dir: 1, group: false}, saved);
  if (params.franchise) {  // from a franchise's page: everything in it
    history.replaceState(null, "", "#/library");
    Object.assign(f, ALL, {franchise: params.franchise});
  }
  let rows = [], timer = null, gone = false, stop = () => {};  // stop: no more cards for the last filter's grid
  const save = () => store.set(KEY, JSON.stringify(f));

  const q = el("input", {type: "search", placeholder: "Find a series, publisher or franchise", "aria-label": "Find a series", value: f.q,
    oninput: (e) => { f.q = e.target.value; clearTimeout(timer); timer = setTimeout(draw, 120); }});
  const pub = el("select", {"aria-label": "Publisher", onchange: (e) => { f.publisher = e.target.value; draw(); }});
  const fran = el("select", {"aria-label": "Franchise", onchange: (e) => { f.franchise = e.target.value; draw(); }});
  const run = el("select", {"aria-label": "Ongoing or ended", onchange: (e) => { f.run = e.target.value; draw(); }},
    ...[["any", "Ongoing or ended"], ["ongoing", "Ongoing"], ["ended", "Ended"]].map(([v, t]) => el("option", {value: v, text: t})));
  run.value = f.run;
  const fmt = el("select", {"aria-label": "Format", onchange: (e) => { f.format = e.target.value; draw(); }},
    ...[["all", "All formats"], ["issues", "Issues"], ["collected", "Collected"], ["oneshot", "One-shot"]].map(([v, t]) => el("option", {value: v, text: t})));
  fmt.value = f.format;
  const readSel = el("select", {"aria-label": "Read or unread", onchange: (e) => { f.reading = e.target.value; draw(); }},
    ...[["any", "Read or unread"], ["unread", "Unread"], ["started", "Started"], ["read", "All read"]].map(([v, t]) => el("option", {value: v, text: t})));
  readSel.value = f.reading;
  const tick = (key, text) => {
    const c = el("input", {type: "checkbox", onchange: (e) => { f[key] = e.target.checked; draw(); }});
    c.checked = !!f[key];
    return el("label", {class: "small"}, c, " " + text);
  };
  const sort = el("select", {"aria-label": "Sort by", onchange: (e) => { f.dir = dirFor(e.target.value, f.sort, f.dir); f.sort = e.target.value; draw(); }},
    ...Object.entries(SORT_NAMES).map(([v, t]) => el("option", {value: v, text: t})));
  sort.value = f.sort;
  const dir = el("button", {type: "button", title: "Reverse the order", onclick: () => { f.dir = -f.dir; draw(); }});
  const count = el("span", {class: "muted small"});
  const note = el("span", {class: "muted small"});
  const grid = el("div", {class: "shelf"});
  root.append(el("section", {class: "panel"},
    el("div", {class: "bar"}, q, pub, fran, run, fmt, readSel, tick("wanted", "Has wanted"), tick("missing", "Has missing"), tick("scans", "Has scans"), sort, dir, tick("group", "Group by franchise"), count, note,
      el("span", {class: "acts-inline right"}, el("button", {icon: "bolt", type: "button", text: "Surprise me", title: "Open an unread comic from one of the series shown here",
        onclick: () => surprise(filterSeries(rows, f).map((r) => r.comic_id))}),
      el("button", {icon: "add", type: "button", class: "primary", text: "Add series", onclick: () => openAddSeries()}))),
    grid));

  function heading(g) {
    return el("h3", {class: "shelf-head"}, g.kind ? el("a", {href: href("explore", {kind: "franchise", id: g.id}), text: g.name}) : g.name,
      " ", el("span", {class: "muted small", text: String(g.rows.length)}));
  }
  function draw() {
    save();
    dir.replaceChildren(icon(f.dir > 0 ? "up" : "down", "alone"));
    dir.setAttribute("aria-label", f.dir > 0 ? "Sorted upwards: reverse" : "Sorted downwards: reverse");
    const shown = sortSeries(filterSeries(rows, f), f.sort, f.dir);
    count.textContent = shown.length === rows.length ? rows.length + " series" : shown.length + " of " + rows.length + " series";
    stop();
    stop = fillGrid(grid, f.group ? groupByFranchise(shown, f.franchise).flatMap((g) => [() => heading(g), ...g.rows.map((r) => () => seriesCard(r))])
      : shown.map((r) => () => seriesCard(r)));
    if (!shown.length) grid.append(rows.length ? el("div", {class: "empty", icon: "big-search", text: "No series match these filters."})
      : el("div", {class: "empty", icon: "big-library"}, "No series yet. Coming from Mylar? ",
          el("a", {href: href("settings", {group: "library"}), text: "Import your collection"}), " in one go, or add a series."));
  }
  (async () => {
    grid.replaceChildren(el("div", {class: "empty", text: "Loading the library…"}));
    let d;
    try { d = await api("/api/shelf"); } catch (e) { grid.replaceChildren(el("div", {class: "empty", text: e.message})); return; }
    if (gone) return;
    rows = d.series;
    pub.replaceChildren(el("option", {value: "", text: "All publishers"}), ...d.publishers.map(p => el("option", {value: p, text: p})));
    if (f.publisher && !d.publishers.includes(f.publisher)) f.publisher = "";
    pub.value = f.publisher;
    fran.replaceChildren(el("option", {value: "", text: "All franchises"}), el("option", {value: "none", text: "No franchise"}),
      ...menuGroups(d.franchises).map((g) => el("optgroup", {label: g.label},
        ...g.items.map((x) => el("option", {value: x.id, text: x.name + " (" + x.count + ")"})))));
    fran.value = f.franchise = keepChoice(f.franchise, d.franchises);
    note.textContent = indexNote(d.library);
    draw();
  })();
  const colour = () => colourLists(grid), off = on("listed", colour);
  colour();
  return () => { gone = true; clearTimeout(timer); off(); stop(); };
}
