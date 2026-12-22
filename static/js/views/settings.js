// Settings: which fields show on cover cards and as list columns. Other settings come with later phases.
import {el, api} from "../core.js";
import {FIELD_NAMES} from "../fields.js";

export function render(root) {
  let S = null, gone = false;
  const msg = el("span", {class: "muted small"});
  const body = el("div", {class: "pad settings"}, el("div", {class: "muted", text: "Loading…"}));
  root.append(el("section", {class: "panel"}, el("div", {class: "bar"}, el("strong", {text: "Settings"}), msg), body));

  function picker(key, title, hint) {
    const chosen = S.display[key];
    const list = el("ol", {class: "picks"});
    chosen.forEach((f, n) => {
      const move = (d) => { const k = n + d; [chosen[n], chosen[k]] = [chosen[k], chosen[n]]; draw(); };
      list.append(el("li", {},
        el("span", {text: FIELD_NAMES[f] || f}),
        el("span", {class: "right"},
          el("button", {type: "button", "aria-label": "Move " + FIELD_NAMES[f] + " up", text: "↑", disabled: n === 0, onclick: () => move(-1)}),
          el("button", {type: "button", "aria-label": "Move " + FIELD_NAMES[f] + " down", text: "↓", disabled: n === chosen.length - 1, onclick: () => move(1)}),
          el("button", {type: "button", "aria-label": "Remove " + FIELD_NAMES[f], text: "Remove", onclick: () => { chosen.splice(n, 1); draw(); }}))));
    });
    if (!chosen.length) list.append(el("li", {class: "muted", text: "Nothing: only the badges and buttons show."}));
    const unused = S.fields.filter(f => !chosen.includes(f));
    const add = el("select", {"aria-label": "Add a field to " + title},
      el("option", {value: "", text: unused.length ? "Add a field…" : "All fields are shown"}),
      ...unused.map(f => el("option", {value: f, text: FIELD_NAMES[f] || f})));
    add.disabled = !unused.length;
    add.addEventListener("change", () => { if (add.value) { chosen.push(add.value); draw(); } });
    return el("div", {class: "setting"}, el("h3", {text: title}), el("div", {class: "muted small", text: hint}), list, add);
  }
  function draw() {
    msg.textContent = "";
    body.replaceChildren(
      el("div", {class: "setting-row"},
        picker("cards", "On cover cards", "Shown under each cover in a series' gallery, in this order."),
        picker("list", "List columns", "The columns of a series' list view, in this order.")),
      el("div", {class: "acts"}, el("button", {type: "button", class: "primary", text: "Save", onclick: save})),
      el("div", {class: "setting"}, el("h3", {text: "Library and sources"}),
        el("div", {class: "small", text: "Library folders indexed: " + (S.library_roots.length ? S.library_roots.join(" ; ") : "none yet")}),
        el("div", {class: "small", text: "ComicVine key: " + (S.comicvine ? "set" : "not set — Add series needs one in config.ini")}),
        el("div", {class: "muted small", text: "These are set in config.ini for now. Sources, scoring, naming and the switchover arrive with later phases."})));
  }
  async function save() {
    try {
      S.display = (await api("/api/settings", {display: S.display})).display;
      draw();
      msg.textContent = "· saved";
    } catch (e) { msg.textContent = "· " + e.message; }
  }
  api("/api/settings").then(s => { if (!gone) { S = s; draw(); } })
    .catch(e => body.replaceChildren(el("div", {class: "empty", text: e.message})));
  return () => { gone = true; };
}
