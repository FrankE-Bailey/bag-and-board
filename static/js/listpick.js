// "Add to list": a small menu under the button, with your reading lists (ticked when the issue is on one already)
// and a new list. Story arcs aren't offered: they follow ComicVine's order.
import {followed, listedBy} from "./lists-model.js";
import {el, api, emit} from "./core.js";

// what's on the lists filled by hand (lists-model.js's listedBy). "listed" is emitted when something is put on one
export async function onLists() {
  const lists = (await api("/api/lists/names")).lists.filter((l) => !followed(l));
  return listedBy(await Promise.all(lists.map(async (l) => (await api("/api/lists/" + l.list_id)).items)));
}

const SAID = 2500;  // how long "Added to …" stays
let open = null, from = null;  // the menu, and the button it belongs to
function close() {
  if (open) open.remove();
  open = from = null;
  document.removeEventListener("click", outside, true);
}
// a click on the menu's own button is the button's to answer: it closes the menu
function outside(e) { if (open && !open.contains(e.target) && !from.contains(e.target)) close(); }

// under the button, or above it where there's no room below, and never past an edge. The big cover view is a dialog over
// the page: a menu for a button in it has to be in it too, or it opens behind
function place(menu, button) {
  const host = button.closest("dialog"), r = button.getBoundingClientRect();
  const at = host ? host.getBoundingClientRect() : {left: 0, top: 0};
  const wide = host ? host.clientWidth : document.documentElement.clientWidth, high = host ? host.clientHeight : window.innerHeight;
  const x = Math.max(8, Math.min(r.left - at.left, wide - menu.offsetWidth - 8));
  const below = r.bottom - at.top + 2, above = r.top - at.top - menu.offsetHeight - 2;
  const y = below + menu.offsetHeight > high && above >= 0 ? above : below;
  menu.style.left = Math.round(x + (host ? host.scrollLeft : window.scrollX)) + "px";
  menu.style.top = Math.round(y + (host ? host.scrollTop : window.scrollY)) + "px";
}

// what: the issue ids, or for a whole series {title: what the menu says above the lists, ids: () => a promise of the ids}
export async function addToList(button, what) {
  const many = Array.isArray(what) ? null : what, issueIds = many ? [] : what;
  const again = open && open.isConnected && from === button;
  close();
  if (again) return;
  const menu = open = el("div", {class: "rl-menu", role: "menu", onclick: (e) => e.stopPropagation()});
  from = button;
  const show = (...rows) => { if (open === menu) { menu.replaceChildren(...rows); place(menu, button); } };
  const say = (text) => el("span", {class: "rl-said", role: "status", text});
  (button.closest("dialog") || document.body).append(menu);
  document.addEventListener("click", outside, true);
  show(say("Loading your lists…"));  // at once: behind a page full of covers, the answer can take a while

  const put = async (lid, name) => {
    show(say("Adding to " + name + "…"));
    try {
      const r = await api("/api/lists/" + lid + "/items", {issue_ids: many ? await many.ids() : issueIds});
      show(say(r.added ? (many ? "Added " + r.added : "Added") + " to " + name + "." : "Already on " + name + "."));
      emit("listed");
      setTimeout(() => { if (open === menu) close(); }, SAID);
    } catch (e) { show(say(e.message)); }
  };
  const fresh = async () => {
    const name = prompt("Name of the new reading list");
    if (!name || !name.trim()) return close();
    try { await put((await api("/api/lists", {name})).list_id, name.trim()); } catch (e) { show(say(e.message)); }
  };
  let lists, holding = [];
  try {
    const [all, on] = await Promise.all([api("/api/lists/names"),
      issueIds.length === 1 ? api("/api/lists/holding/" + encodeURIComponent(issueIds[0])) : {lists: []}]);
    lists = all.lists.filter((l) => !followed(l));
    holding = on.lists.map((l) => l.list_id);
  } catch (e) { return show(say(e.message)); }
  show(...(many ? [say(many.title)] : []), ...lists.map((l) => el("button", {type: "button", role: "menuitem", class: holding.includes(l.list_id) ? "on" : "",
      icon: holding.includes(l.list_id) ? "check" : "lists", text: l.name, onclick: (e) => { e.stopPropagation(); put(l.list_id, l.name); }})),
    el("button", {icon: "add", type: "button", role: "menuitem", text: "New list…", onclick: (e) => { e.stopPropagation(); fresh(); }}));
}
