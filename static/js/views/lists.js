// Reading lists: your own ordered lists of catalogue issues, story arcs kept from Explore (which follow ComicVine's
// reading order and are refreshed monthly), franchises' lists (every issue by cover date), and reading orders brought in
// from Metron or a .cbl file.
import {el, api, notice} from "../core.js";
import {GROUP_ICONS} from "../icons.js";
import {href} from "../route.js";
import {rulesEditor} from "../smart-edit.js";
import {tagsOffered} from "../mine.js";
import {GROUP_NAMES, itemLabel, countsText, summaryText, followed, orderText, dateText, wantResult, roleText, rolesIn, broughtText, foundText} from "../lists-model.js";

export function render(root, params) {
  let gone = false, role = "";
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
    const file = el("input", {type: "file", accept: ".cbl,.xml", hidden: true, onchange: () => file.files[0] && openCbl(file.files[0])});
    side.replaceChildren(
      el("div", {class: "acts-inline"}, name, el("button", {icon: "add", type: "button", text: "New list", onclick: create})),
      el("div", {class: "acts-inline"},
        el("a", {class: "button small", icon: "bolt", href: href("lists", {find: "smart"}), text: "List that fills itself", title: "Pick rules, such as unread and 4 stars: the list keeps up by itself"}),
        el("a", {class: "button small", icon: "search", href: href("lists", {find: "metron"}), text: "Find on Metron"}),
        el("button", {type: "button", class: "small", icon: "open", text: "Open a .cbl file", title: "A reading list made for ComicRack and the readers that copy it", onclick: () => file.click()}), file),
      r.lists.length
        ? el("ul", {class: "rl-lists"}, ...r.lists.map((l) => el("li", {class: l.list_id === id ? "on" : ""},
            el("a", {href: href("lists", {id: String(l.list_id)}), text: l.name}),
            el("div", {class: "muted small", text: summaryText(l)}))))
        : el("p", {class: "muted small", text: "No lists yet. Make one here, use Add to list on a series page, or keep a story arc or a franchise from Explore."}));
  }

  // a job: its words while it runs, then its result (null when it failed)
  async function follow(job, line) {
    for (;;) {
      let j;
      try { j = await api("/api/jobs/" + encodeURIComponent(job)); } catch (e) { line.textContent = e.message; return null; }
      if (gone) return null;
      if (j.state === "done") return j.result;
      if (j.state === "failed") { line.textContent = j.message || "That didn't work."; return null; }
      if (j.state === "waiting" && j.message) line.textContent = j.message;
      await new Promise((r) => setTimeout(r, 1000));
    }
  }
  const brought = (r) => { notice(broughtText(r)); location.hash = href("lists", {id: String(r.list_id)}); };

  async function openCbl(f) {
    try { brought(await api("/api/lists/cbl", {text: await f.text()})); } catch (e) { notice(e.message); }
  }

  function findMetron() {
    const box = el("input", {type: "search", class: "wide", placeholder: "An event, a character, a team or a creator", "aria-label": "Search Metron's reading lists",
                             onkeydown: (e) => { if (e.key === "Enter") look(); }});
    const line = el("div", {class: "muted small", role: "status"}), out = el("div", {class: "ex-results"});
    const go = el("button", {type: "button", icon: "search", text: "Search", onclick: () => look()});
    async function look() {
      if (box.value.trim().length < 2) return box.focus();
      go.disabled = true; line.textContent = "Asking Metron…";
      try {
        const r = await api("/api/lists/metron?name=" + encodeURIComponent(box.value.trim()));
        if (gone) return;
        line.textContent = r.results.length ? "" : "Metron has no list with that in its name.";
        out.replaceChildren(...r.results.map((l) => {
          const said = el("span", {class: "muted small", role: "status"});
          const b = el("button", {type: "button", class: "small", icon: "add", text: "Keep it", "aria-label": "Keep " + l.name, onclick: async () => {
            b.disabled = true; said.textContent = "Getting its issues…";
            try {
              const got = await follow((await api("/api/lists/metron", {id: l.id})).job, said);
              if (got) return brought(got);
            } catch (e) { said.textContent = e.message; }
            b.disabled = false;
          }});
          return el("div", {class: "ex-row"}, b, el("div", {}, el("strong", {text: l.name}), el("div", {class: "muted small", text: foundText(l)})), said);
        }));
      } catch (e) { line.textContent = e.message; }
      go.disabled = false;
    }
    main.replaceChildren(el("h2", {text: "Metron's reading lists"}),
      el("p", {class: "muted small", text: "Reading orders put together by Metron's readers. Keep one and it becomes a list of your own: move or remove what you like."}),
      el("div", {class: "acts-inline"}, box, go), line, out, credit());
    box.focus();
  }
  const out = (url, text) => el("a", {href: url, target: "_blank", rel: "noopener noreferrer", text});
  // Metron asks for a link to it and to the licence of what it gives
  const credit = (s) => el("p", {class: "muted small"}, s && s.url ? out(s.url, "This list") : "From", s && s.url ? " is from " : " ", out("https://metron.cloud/", "Metron"),
    s && s.from ? ", which had it from " : null, s && s.from ? (s.from_url ? out(s.from_url, s.from) : s.from) : null,
    " (", out("https://creativecommons.org/licenses/by-sa/4.0/", "CC BY-SA 4.0"), ").");

  async function offerTags() { try { tagsOffered((await api("/api/mine/tags")).tags); } catch (e) { /* typed by hand then */ } }
  function newSmart() {
    offerTags();
    const name = el("input", {type: "text", placeholder: "Its name", "aria-label": "The list's name", maxlength: "100", value: "Unread"});
    main.replaceChildren(el("h2", {text: "A list that fills itself"}), el("p", {class: "muted small", text: "Pick rules, and the list holds the issues in your library that fit them, always up to date (500 at most)."}),
      el("div", {class: "acts-inline"}, name), rulesEditor(null, async (smart) => {
        location.hash = href("lists", {id: String((await api("/api/lists", {name: name.value, smart})).list_id)});
      }, () => { location.hash = href("lists"); }));
  }

  async function loadMain() {
    if (!id && params.find === "smart") return newSmart();
    if (!id && params.find === "metron") return findMetron();
    if (!id) return main.replaceChildren(el("div", {class: "empty", icon: "big-lists", text: "Pick a list, or make one."}));
    let v;
    try { v = await api("/api/lists/" + id); } catch (e) { if (!gone) main.replaceChildren(el("div", {class: "empty", text: e.message})); return; }
    if (gone) return;
    const L = v.list, arc = !!L.arc_id, fixed = followed(L), items = v.items;
    const tools = [], line = el("div", {class: "muted small", role: "status"}), roles = rolesIn(items);
    if (!fixed && items.some((i) => i.group === "missing" || i.group === "skipped")) {
      const b = el("button", {type: "button", class: "small", icon: "wanted", text: "Want missing",
        title: "Every issue on the list you don't have becomes Wanted; a series it needs is added (its other issues Skipped)", onclick: async () => {
          b.disabled = true; line.textContent = "Working…";
          try {
            const r = await follow((await api("/api/lists/" + id + "/want", {})).job, line);
            if (r) { notice(wantResult(r)); return refresh(); }
          } catch (e) { line.textContent = e.message; }
          b.disabled = false;
        }});
      tools.push(b);
    }
    if (roles.length > 1 || (roles.length && items.some((i) => !i.role))) {
      tools.push(el("select", {"aria-label": "Show", onchange: (e) => { role = e.target.value; draw(); }}, el("option", {value: "", text: "Every issue"}),
        ...roles.map((r) => el("option", {value: r, text: roleText(r) + " only"}))));
    }
    if (arc) tools.push(el("a", {icon: "explore", class: "button small", href: href("explore", {kind: "arc", id: L.arc_id}), text: "Open in Explore (Want missing)"}));
    if (L.franchise_id && L.franchise !== "gone") tools.push(el("a", {icon: "franchise", class: "button small", href: href("explore", {kind: "franchise", id: L.franchise_id}), text: "Open the franchise"}));
    if (L.smart) tools.push(el("button", {type: "button", class: "small", icon: "settings", text: "Change the rules", onclick: () => {
      offerTags();
      main.replaceChildren(el("h2", {text: L.name}), rulesEditor(L.smart, async (smart) => { await api("/api/lists/" + id + "/rules", {smart}); refresh(); }, loadMain));
    }}));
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
      i.role ? el("span", {class: "badge", text: roleText(i.role)}) : null, i.role ? " " : null,
      i.comic_id ? el("a", {href: href("series", {id: i.comic_id}), text: itemLabel(i)}) : el("span", {text: itemLabel(i)}),
      dateText(i.cover_date) ? el("span", {class: "muted small", text: " · " + i.cover_date}) : null,
      fixed || role ? null : el("span", {class: "rl-move"},
        el("button", {type: "button", class: "small", icon: "up", title: "Move up", "aria-label": "Move " + itemLabel(i) + " up",
                      disabled: n === 0, onclick: () => move(i, n - 1)}),
        el("button", {type: "button", class: "small", icon: "down", title: "Move down", "aria-label": "Move " + itemLabel(i) + " down",
                      disabled: n === items.length - 1, onclick: () => move(i, n + 1)}),
        el("button", {icon: "remove", type: "button", class: "small", text: "Remove", "aria-label": "Remove " + itemLabel(i), onclick: () => remove(i)})));
    const nothing = L.smart ? "Nothing in your library fits these rules now." : {on: "None of your series are in this franchise.", off: "This franchise is switched off. Switch it on from its page to see its issues here.",
                     gone: "This franchise isn't there any more, so you can delete this list."}[L.franchise]
      || "Nothing on this list yet. On a series page, use Add to list on an issue.";
    main.replaceChildren(...[el("h2", {text: L.name}),
      el("div", {class: "muted small", text: countsText(items) + " · " + orderText(L)}),
      el("div", {class: "acts-inline"}, ...tools), line,
      items.length ? el("ol", {class: "ex-arc rl-items"}) : el("p", {class: "muted", text: nothing}), L.source ? credit(L.source) : null].filter(Boolean));
    const draw = () => {
      const ol = main.querySelector(".rl-items");
      if (ol) ol.replaceChildren(...items.map((i, n) => (role && i.role !== role ? null : Object.assign(row(i, n), {value: n + 1}))).filter(Boolean));
    };
    if (role && !roles.includes(role)) role = "";
    const show = main.querySelector("select");
    if (show) show.value = role;
    draw();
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
