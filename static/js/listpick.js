// "Add to list": a small menu under the button, with your reading lists (ticked when the issue is on one already)
// and a new list. Story arcs aren't offered: they follow ComicVine's order.
import {followed} from "./lists-model.js";
import {el, api, notice} from "./core.js";

let open = null;
function close() {
  if (open) { open.remove(); open = null; document.removeEventListener("click", outside, true); }
}
function outside(e) { if (open && !open.contains(e.target)) close(); }

export async function addToList(button, issueIds) {
  if (open) return close();
  let lists, holding = [];
  try {
    lists = (await api("/api/lists")).lists.filter((l) => !followed(l));
    if (issueIds.length === 1) holding = (await api("/api/lists/holding/" + encodeURIComponent(issueIds[0]))).lists.map((l) => l.list_id);
  } catch (e) { return notice(e.message); }
  const put = async (lid, name) => {
    close();
    try {
      const r = await api("/api/lists/" + lid + "/items", {issue_ids: issueIds});
      notice(r.added ? "Added to " + name + "." : "Already on " + name + ".");
    } catch (e) { notice(e.message); }
  };
  const fresh = async () => {
    const name = prompt("Name of the new reading list");
    if (!name || !name.trim()) return close();
    try { await put((await api("/api/lists", {name})).list_id, name.trim()); } catch (e) { notice(e.message); }
  };
  open = el("div", {class: "rl-menu", role: "menu"},
    ...lists.map((l) => el("button", {type: "button", role: "menuitem", class: holding.includes(l.list_id) ? "on" : "",
      icon: holding.includes(l.list_id) ? "check" : "lists", text: l.name, onclick: (e) => { e.stopPropagation(); put(l.list_id, l.name); }})),
    el("button", {icon: "add", type: "button", role: "menuitem", text: "New list…", onclick: (e) => { e.stopPropagation(); fresh(); }}));
  const r = button.getBoundingClientRect();
  open.style.left = Math.round(r.left + window.scrollX) + "px";
  open.style.top = Math.round(r.bottom + window.scrollY + 2) + "px";
  document.body.append(open);
  setTimeout(() => document.addEventListener("click", outside, true));
}
