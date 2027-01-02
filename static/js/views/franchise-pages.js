// Explore's franchises: the list of them, and a page for each with its series, where it can be renamed, switched on or
// off, given more series and (one made by hand) title words.
import {el, api, notice, on} from "../core.js";
import {href} from "../route.js";
import {fold} from "../shelf.js";
import {KINDS, explorerGroups, franchiseSummary, byYear, parseWords} from "../franchises.js";
import {seriesCard, colourLists} from "./library.js";

const plural = (n, w) => n + " " + w + (n === 1 ? "" : "s");
const seriesCount = (n) => n + " series";
const link = (f) => el("a", {class: "fr-link", href: href("explore", {kind: "franchise", id: f.id})},
  el("span", {text: f.name}), " ", el("span", {class: "muted small", text: f.count ? String(f.count) : ""}));

const damaged = (error) => (error ? [el("p", {class: "small warn", text:
  "The list of franchises that comes with the app couldn't be read, so series can't be sorted into them. Only ones you made still sort by themselves."})] : []);

// body: where to draw; gone(): whether the page has been left
export async function franchiseList(body, gone) {
  let r;
  try { r = await api("/api/franchises"); }
  catch (e) { if (!gone()) body.replaceChildren(el("div", {class: "empty", text: e.message})); return; }
  if (gone()) return;
  const {groups, empty, off} = explorerGroups(r.franchises);
  const more = (label, list) => (list.length ? [el("details", {class: "ex-group"}, el("summary", {text: label + " (" + list.length + ")"}),
    el("div", {class: "ex-cols"}, ...list.map(link)))] : []);
  body.replaceChildren(...damaged(r.error), ...(groups.length ? [] : [el("div", {class: "empty", text: "None of your series are in a franchise yet."})]),
    ...groups.map((g) => el("section", {class: "fr-group"}, el("h3", {text: g.label + " (" + g.items.length + ")"}),
      el("div", {class: "ex-cols"}, ...g.items.map(link)))),
    ...more("None of yours", empty), ...more("Switched off", off));
}

export async function franchisePage(body, id, gone) {
  const off = on("listed", () => { if (gone()) off(); else colourLists(body); });
  let f, rows, error, seq = 0, typed = "";  // typed: what the Add box holds, kept when the page is redrawn
  async function load() {
    const mine = ++seq;
    let all, shelf;
    try { [all, shelf] = await Promise.all([api("/api/franchises"), api("/api/shelf")]); }
    catch (e) { if (!gone() && mine === seq) body.replaceChildren(el("div", {class: "empty", text: e.message})); return; }
    if (gone() || mine !== seq) return;
    error = all.error;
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
    const switchOn = el("button", {icon: "check", type: "button", class: "small", text: "Switch it on", onclick: () => {
      switchOn.disabled = true;
      change({on: true}).catch((e) => { switchOn.disabled = false; notice(e.message); });
    }});
    const listBtn = el("button", {icon: "lists", type: "button", text: "Reading list", title: "Every issue by cover date, with new ones added by themselves",
      onclick: async () => {
        listBtn.disabled = true;
        try { location.hash = href("lists", {id: String((await api("/api/lists", {franchise_id: id})).list_id)}); }
        catch (e) { listBtn.disabled = false; notice(e.message); }
      }});
    const parts = [...damaged(error),
      el("div", {class: "ex-head"}, el("div", {}, el("h2", {text: f.name}), el("span", {class: "badge", icon: "franchise", text: kind}),
        s.series ? el("div", {class: "muted small", text: [seriesCount(s.series), s.have + " of " + plural(s.total, "issue"),
          s.wanted ? s.wanted + " wanted" : ""].filter(Boolean).join(" · ")}) : null,
        s.publishers.length ? el("div", {class: "muted small", text: s.publishers.map(([p, n]) => p + " " + n).join(" · ")}) : null)),
      el("div", {class: "acts-inline"},
        s.series ? el("a", {icon: "library", class: "button", href: href("library", {franchise: id}), text: "Show in Library"}) : null,
        s.series ? listBtn : null,
        el("button", {icon: "edit", type: "button", text: "Edit", onclick: () => edit(f, change)})),
      f.on ? null : el("p", {class: "muted"}, f.hidden ? "You switched this off, so it isn't shown anywhere else. "
        : "This one starts switched off: series don't join it by themselves. ", switchOn),
      f.hidden ? null : adder(mine),
      mine.length ? el("div", {class: "shelf flush"}, ...mine.map(seriesCard))
        : f.hidden ? null : el("div", {class: "empty", text: "None of your series are in it yet."}),
    ];
    const typing = !!typed;  // adding one after another: back to the box
    body.replaceChildren(...parts.filter((x) => x != null));
    colourLists(body);
    if (typing) body.querySelector(".fr-add input")?.focus();
  }
  function adder(mine) {
    const inIt = new Set(mine.map((r) => r.comic_id));
    const found = el("div", {class: "badges"});
    const q = el("input", {type: "search", class: "wide", "aria-label": "Find a series to add", placeholder: "Add a series: type its name", oninput: suggest});
    q.value = typed;
    function suggest() {
      typed = q.value;
      const want = fold(q.value).trim();
      const hits = want.length < 2 ? [] : rows.filter((r) => !inIt.has(r.comic_id) && fold(r.name).includes(want));
      found.replaceChildren(...hits.slice(0, 12).map((r) => {
        const b = el("button", {type: "button", class: "small", icon: "add", text: r.name + (r.year ? " (" + r.year + ")" : ""), onclick: async () => {
          b.disabled = true;
          try { await api("/api/series/" + encodeURIComponent(r.comic_id) + "/franchises", {add: [id]}); }
          catch (e) { b.disabled = false; notice(e.message); return; }
          notice("Added " + r.name + ". Undo it in Filing history.");
          load();
        }});
        return b;
      }), ...(hits.length > 12 ? [el("span", {class: "muted small", text: (hits.length - 12) + " more: type a little more"})] : []),
        ...(want.length >= 2 && !hits.length ? [el("span", {class: "muted small", text: "No other series by that name."})] : []));
    }
    suggest();
    return el("div", {class: "fr-add"}, q, found);
  }
  await load();
}

// the dialog: name, on or off, and title words for one made by hand
function edit(f, change) {
  const name = el("input", {type: "text", maxlength: 60});
  name.value = f.name;
  const state = f.on ? "on" : f.hidden ? "off" : "";
  const on = el("select", {}, ...[["on", "On: series join by themselves"], ...(state ? [] : [["", "Only series I add myself"]]),
    ["off", "Off: hidden everywhere but here"]].map(([v, t]) => el("option", {value: v, text: t})));
  on.value = state;
  const words = el("textarea", {rows: 4, placeholder: "One per line"});
  words.value = f.words.join("\n");
  const err = el("div", {class: "small warn", role: "alert"});
  const save = el("button", {icon: "save", type: "submit", class: "primary", text: "Save"});
  const dlg = el("dialog", {class: "panel popover", "aria-label": "Edit " + f.name},
    el("div", {class: "bar"}, el("strong", {text: "Edit " + f.name}),
      el("button", {icon: "close", type: "button", class: "right", text: "Cancel", onclick: () => dlg.close()})),
    el("form", {class: "pad form", onsubmit: run},
      el("label", {class: "field"}, el("span", {class: "small muted", text: "Name"}), name),
      f.shipped_name !== f.name ? el("div", {class: "muted small"}, "First called " + f.shipped_name + ". ",
        el("button", {type: "button", class: "linkish small", text: "Use that name", onclick: () => { name.value = f.shipped_name; }})) : null,
      el("label", {class: "field"}, el("span", {class: "small muted", text: "Switched"}), on),
      f.own ? el("label", {class: "field"}, el("span", {class: "small muted",
        text: "Title words: any series with one of these in its title joins by itself, now and later"}), words) : null,
      err, el("div", {class: "acts-inline"}, save)));
  async function run(ev) {
    ev.preventDefault();
    const fields = {}, typedWords = parseWords(words.value);  // only what was changed here
    if (name.value.trim() !== f.name) fields.name = name.value;
    if (on.value !== state) fields.on = on.value === "on";
    if (f.own && typedWords.join("\n") !== f.words.join("\n")) fields.words = typedWords;
    if (!Object.keys(fields).length) return dlg.close();
    save.disabled = true;
    try { await change(fields); } catch (e) {
      if (!dlg.open) return notice(e.message);  // cancelled while it was saving
      err.textContent = e.message; save.disabled = false; return;
    }
    dlg.close();
  }
  dlg.addEventListener("close", () => dlg.remove());
  document.body.append(dlg);
  dlg.showModal();
}
