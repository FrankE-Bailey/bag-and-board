// Explore's franchises: the list of them, and a page for each with its series, where it can be renamed, switched on or
// off, given more series and (one made by hand) title words.
import {el, api, notice} from "../core.js";
import {href} from "../route.js";
import {fold} from "../shelf.js";
import {KINDS, explorerGroups, franchiseSummary, byYear, parseWords} from "../franchises.js";
import {seriesCard} from "./library.js";

const plural = (n, w) => n + " " + w + (n === 1 ? "" : "s");
const seriesCount = (n) => n + " series";
const link = (f) => el("a", {class: "fr-link", href: href("explore", {kind: "franchise", id: f.id})},
  el("span", {text: f.name}), " ", el("span", {class: "muted small", text: f.count ? String(f.count) : ""}));

// body: where to draw; gone(): whether the page has been left
export async function franchiseList(body, gone) {
  let r;
  try { r = await api("/api/franchises"); }
  catch (e) { if (!gone()) body.replaceChildren(el("div", {class: "empty", text: e.message})); return; }
  if (gone()) return;
  const {groups, off} = explorerGroups(r.franchises);
  body.replaceChildren(...(groups.length ? [] : [el("div", {class: "empty", text: "None of your series are in a franchise yet."})]),
    ...groups.map((g) => el("section", {class: "fr-group"}, el("h3", {text: g.label + " (" + g.items.length + ")"}),
      el("div", {class: "ex-cols"}, ...g.items.map(link)))),
    ...(off.length ? [el("details", {class: "ex-group"}, el("summary", {text: "Switched off (" + off.length + ")"}),
      el("div", {class: "ex-cols"}, ...off.map(link)))] : []));
}

export async function franchisePage(body, id, gone) {
  let f, rows;
  async function load() {
    let all, shelf;
    try { [all, shelf] = await Promise.all([api("/api/franchises"), api("/api/shelf")]); }
    catch (e) { if (!gone()) body.replaceChildren(el("div", {class: "empty", text: e.message})); return; }
    if (gone()) return;
    f = all.franchises.find((x) => x.id === id);
    rows = shelf.series;
    draw();
  }
  async function change(fields) {
    const r = await api("/api/franchises/" + encodeURIComponent(id), fields);
    notice(r.changed ? "Saved. Undo it in Filing history." : "Nothing to change.");
    await load();
  }
  function draw() {
    if (!f) {
      return body.replaceChildren(el("div", {class: "empty"}, "There's no such franchise any more. ",
        el("a", {href: href("explore", {tab: "franchises"}), text: "See them all"})));
    }
    const mine = byYear(rows.filter((r) => (r.franchises || []).some((x) => x.id === id)));
    const s = franchiseSummary(mine);
    const [, kind] = KINDS.find((k) => k[0] === f.kind);
    const switchOn = el("button", {type: "button", class: "small", text: "Switch it on", onclick: () => {
      switchOn.disabled = true;
      change({on: true}).catch((e) => { switchOn.disabled = false; notice(e.message); });
    }});
    const parts = [
      el("div", {class: "ex-head"}, el("div", {}, el("h2", {text: f.name}), el("span", {class: "badge", text: kind}),
        s.series ? el("div", {class: "muted small", text: [seriesCount(s.series), s.have + " of " + plural(s.total, "issue"),
          s.wanted ? s.wanted + " wanted" : ""].filter(Boolean).join(" · ")}) : null,
        s.publishers.length ? el("div", {class: "muted small", text: s.publishers.map(([p, n]) => p + " " + n).join(" · ")}) : null)),
      el("div", {class: "acts-inline"},
        s.series ? el("a", {class: "button", href: href("library", {franchise: id}), text: "Show in Library"}) : null,
        el("button", {type: "button", text: "Edit", onclick: () => edit(f, change)})),
      f.on ? null : el("p", {class: "muted"}, f.hidden ? "You switched this off, so it isn't shown anywhere else. "
        : "This one starts switched off: series don't join it by themselves. ", switchOn),
      f.hidden ? null : adder(mine),
      mine.length ? el("div", {class: "shelf flush"}, ...mine.map(seriesCard))
        : f.hidden ? null : el("div", {class: "empty", text: "None of your series are in it yet."}),
    ];
    body.replaceChildren(...parts.filter((x) => x != null));
  }
  function adder(mine) {
    const inIt = new Set(mine.map((r) => r.comic_id));
    const found = el("div", {class: "badges"});
    const q = el("input", {type: "search", class: "wide", "aria-label": "Find a series to add", placeholder: "Add a series: type its name", oninput: () => {
      const want = fold(q.value).trim();
      const hits = want.length < 2 ? [] : rows.filter((r) => !inIt.has(r.comic_id) && fold(r.name).includes(want));
      found.replaceChildren(...hits.slice(0, 12).map((r) => {
        const b = el("button", {type: "button", class: "small", text: "+ " + r.name + (r.year ? " (" + r.year + ")" : ""), onclick: async () => {
          b.disabled = true;
          try { await api("/api/series/" + encodeURIComponent(r.comic_id) + "/franchises", {add: [id]}); }
          catch (e) { b.disabled = false; notice(e.message); return; }
          notice("Added " + r.name + ". Undo it in Filing history.");
          load();
        }});
        return b;
      }), ...(hits.length > 12 ? [el("span", {class: "muted small", text: (hits.length - 12) + " more: type a little more"})] : []),
        ...(want.length >= 2 && !hits.length ? [el("span", {class: "muted small", text: "No other series by that name."})] : []));
    }});
    return el("div", {class: "fr-add"}, q, found);
  }
  await load();
}

// the dialog: name, on or off, and title words for one made by hand
function edit(f, change) {
  const name = el("input", {type: "text", maxlength: 60});
  name.value = f.name;
  const on = el("input", {type: "checkbox"});
  on.checked = f.on;
  const words = el("textarea", {rows: 4, placeholder: "One per line"});
  words.value = f.words.join("\n");
  const err = el("div", {class: "small warn", role: "alert"});
  const save = el("button", {type: "submit", class: "primary", text: "Save"});
  const dlg = el("dialog", {class: "panel popover", "aria-label": "Edit " + f.name},
    el("div", {class: "bar"}, el("strong", {text: "Edit " + f.name}),
      el("button", {type: "button", class: "right", text: "Cancel", onclick: () => dlg.close()})),
    el("form", {class: "pad form", onsubmit: run},
      el("label", {class: "field"}, el("span", {class: "small muted", text: "Name"}), name),
      f.shipped_name !== f.name ? el("div", {class: "muted small"}, "First called " + f.shipped_name + ". ",
        el("button", {type: "button", class: "linkish small", text: "Use that name", onclick: () => { name.value = f.shipped_name; }})) : null,
      el("label", {class: "check"}, on, " Switched on"),
      el("div", {class: "muted small", text: "Switched off, it's hidden everywhere but here, and no series join it."}),
      f.own ? el("label", {class: "field"}, el("span", {class: "small muted",
        text: "Title words: any series with one of these in its title joins by itself, now and later"}), words) : null,
      err, el("div", {class: "acts-inline"}, save)));
  async function run(ev) {
    ev.preventDefault();
    const fields = {name: name.value};
    if (on.checked !== f.on) fields.on = on.checked;
    if (f.own) fields.words = parseWords(words.value);
    save.disabled = true;
    try { await change(fields); } catch (e) { err.textContent = e.message; save.disabled = false; return; }
    dlg.close();
  }
  dlg.addEventListener("close", () => dlg.remove());
  document.body.append(dlg);
  dlg.showModal();
}
