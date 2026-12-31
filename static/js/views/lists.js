// Reading lists: your own ordered lists of catalogue issues, story arcs kept from Explore (which follow ComicVine's
// reading order and are refreshed monthly), and franchises' lists (every issue by cover date).
import {el, api, notice} from "../core.js";
import {GROUP_ICONS} from "../icons.js";
import {href} from "../route.js";
import {GROUP_NAMES, itemLabel, countsText, summaryText, followed, orderText, dateText} from "../lists-model.js";

export function render(root, params) {
  let gone = false;
  const id = params.id && /^\d+$/.test(params.id) ? Number(params.id) : null;
  const side = el("div", {class: "rl-side"});
  const main = el("div", {class: "rl-main"});
  root.append(el("div", {class: "panel"}, el("div", {class: "bar"}, el("strong", {text: "Reading lists"})),
    el("div", {class: "rl pad"}, side, main)));

  async function loadSide() {
    let r;
    try { r = await api("/api/lists"); } catch (e) { if (!gone) side.replaceChildren(el("div", {class: "empty", text: e.message})); return; }
    if (gone) return;
    const name = el("input", {type: "text", placeholder: "New list name", "aria-label": "New list name", maxlength: "100"});
    const create = async () => {
      if (!name.value.trim()) return name.focus();
      try { location.hash = href("lists", {id: String((await api("/api/lists", {name: name.value})).list_id)}); }
      catch (e) { notice(e.message); }
    };
    name.addEventListener("keydown", (e) => { if (e.key === "Enter") create(); });
    side.replaceChildren(
      el("div", {class: "acts-inline"}, name, el("button", {icon: "add", type: "button", text: "New list", onclick: create}),
        el("a", {class: "button", icon: "history", href: href("diary"), text: "Reading diary"})),
      r.lists.length
        ? el("ul", {class: "rl-lists"}, ...r.lists.map((l) => el("li", {class: l.list_id === id ? "on" : ""},
            el("a", {href: href("lists", {id: String(l.list_id)}), text: l.name}),
            el("div", {class: "muted small", text: summaryText(l)}))))
        : el("p", {class: "muted small", text: "No lists yet. Make one here, use Add to list on a series page, or keep a story arc or a franchise from Explore."}));
  }

  async function loadMain() {
    if (!id) return main.replaceChildren(el("div", {class: "empty", icon: "big-lists", text: "Pick a list, or make one."}));
    let v;
    try { v = await api("/api/lists/" + id); } catch (e) { if (!gone) main.replaceChildren(el("div", {class: "empty", text: e.message})); return; }
    if (gone) return;
    const L = v.list, arc = !!L.arc_id, fixed = followed(L), items = v.items;
    const tools = [];
    if (arc) tools.push(el("a", {icon: "explore", class: "button small", href: href("explore", {kind: "arc", id: L.arc_id}), text: "Open in Explore (Want missing)"}));
    if (L.franchise_id && L.franchise !== "gone") tools.push(el("a", {icon: "franchise", class: "button small", href: href("explore", {kind: "franchise", id: L.franchise_id}), text: "Open the franchise"}));
    if (!arc) tools.push(el("button", {icon: "edit", type: "button", class: "small", text: "Rename", onclick: async () => {
      const n = prompt("New name for " + L.name, L.name);
      if (n == null) return;
      try { await api("/api/lists/" + id, {name: n}); refresh(); } catch (e) { notice(e.message); }
    }}));
    tools.push(el("button", {type: "button", class: "small", icon: "remove", text: arc ? "Stop keeping this arc" : "Delete list", onclick: async () => {
      if (!confirm((arc ? "Stop keeping the story arc " : "Delete the reading list ") + L.name + "? Its issues stay in the catalogue.")) return;
      try { await api("/api/lists/" + id + "/delete", {}); location.hash = href("lists"); } catch (e) { notice(e.message); }
    }}));
    const row = (i, n) => el("li", {class: "ex-member " + i.group},
      el("span", {class: "badge " + (i.group === "wanted" ? "wanted" : ""), icon: GROUP_ICONS[i.group], text: GROUP_NAMES[i.group] || i.group}), " ",
      i.comic_id ? el("a", {href: href("series", {id: i.comic_id}), text: itemLabel(i)}) : el("span", {text: itemLabel(i)}),
      dateText(i.cover_date) ? el("span", {class: "muted small", text: " · " + i.cover_date}) : null,
      fixed ? null : el("span", {class: "rl-move"},
        el("button", {type: "button", class: "small", icon: "up", title: "Move up", "aria-label": "Move " + itemLabel(i) + " up",
                      disabled: n === 0, onclick: () => move(i, n - 1)}),
        el("button", {type: "button", class: "small", icon: "down", title: "Move down", "aria-label": "Move " + itemLabel(i) + " down",
                      disabled: n === items.length - 1, onclick: () => move(i, n + 1)}),
        el("button", {icon: "remove", type: "button", class: "small", text: "Remove", "aria-label": "Remove " + itemLabel(i), onclick: () => remove(i)})));
    const nothing = {on: "None of your series are in this franchise.", off: "This franchise is switched off. Switch it on from its page to see its issues here.",
                     gone: "This franchise isn't there any more, so you can delete this list."}[L.franchise]
      || "Nothing on this list yet. On a series page, use Add to list on an issue.";
    main.replaceChildren(el("h2", {text: L.name}),
      el("div", {class: "muted small", text: countsText(items) + " · " + orderText(L)}),
      el("div", {class: "acts-inline"}, ...tools),
      items.length ? el("ol", {class: "ex-arc rl-items"}, ...items.map(row))
                   : el("p", {class: "muted", text: nothing}));
  }

  async function move(i, to) {
    try { await api("/api/lists/" + id + "/move", {issue_id: i.issue_id, to}); loadMain(); } catch (e) { notice(e.message); }
  }
  async function remove(i) {
    try { await api("/api/lists/" + id + "/remove", {issue_id: i.issue_id}); refresh(); } catch (e) { notice(e.message); }
  }
  function refresh() { loadSide(); loadMain(); }
  refresh();
  return () => { gone = true; };
}
