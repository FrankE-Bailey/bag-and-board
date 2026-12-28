// The dialog that corrects which franchises and hero families a series is in.
import {el, api} from "./core.js";
import {KINDS, findFranchises, goesBy} from "./franchises.js";

// current: the series' franchises as the page has them; onSaved(changed) runs after a save
export async function openFranchises({comicId, name, current, onSaved}) {
  const all = (await api("/api/franchises")).franchises;
  const was = new Set(current.map((f) => f.id));
  let chosen = [...current], made = null;  // made: one new franchise, {name, kind}

  const mine = el("div", {class: "badges"});
  const found = el("div", {class: "badges"});
  const err = el("div", {class: "small warn"});
  const q = el("input", {type: "search", "aria-label": "Find a franchise or hero family to add", placeholder: "Star Trek, Batman…",
    maxlength: 60, oninput: draw});
  const save = el("button", {icon: "save", type: "button", class: "primary", text: "Save", onclick: run});
  const dlg = el("dialog", {class: "panel popover", "aria-label": "Edit franchises"},
    el("div", {class: "bar"}, el("strong", {text: "Franchises of " + name}),
      el("button", {icon: "close", type: "button", class: "right", text: "Cancel", onclick: () => dlg.close()})),
    el("div", {class: "pad form"}, mine, el("label", {class: "field"}, el("span", {class: "small muted", text: "Add to"}), q), found, err,
      el("div", {class: "acts-inline"}, save)));

  const drop = (text, off) => el("span", {class: "badge"}, text + " ",
    el("button", {type: "button", class: "linkish", icon: "close", "aria-label": "Take out of " + text, title: "Take out of " + text, onclick: off}));
  function pick(change) { change(); q.value = ""; draw(); q.focus(); }

  function draw() {
    err.textContent = "";
    mine.replaceChildren(...chosen.map((f) => drop(f.name, () => { chosen = chosen.filter((x) => x !== f); draw(); })),
      ...(made ? [drop(made.name + " (new)", () => { made = null; draw(); })] : []));
    if (!mine.childNodes.length) mine.append(el("span", {class: "muted small", text: "Not in any franchise or hero family."}));
    const text = q.value.trim().replace(/\s+/g, " ");
    const taken = new Set(chosen.map((f) => f.id));
    const known = text && all.find((f) => goesBy(f, text));
    found.replaceChildren(...(known && known.hidden ? [el("span", {class: "muted small", text: known.name +
      " is switched off. Switch it on from its page in Explore."})] : []),
      ...findFranchises(all, text, taken).map((f) => el("button", {type: "button", class: "small", icon: "add", text: f.name,
        onclick: () => pick(() => { chosen.push(f); })})),
      ...(text && !known && !made ? KINDS.map(([kind, label]) => el("button", {type: "button", class: "small",
        text: "Make “" + text + "” a new " + label.toLowerCase(), onclick: () => pick(() => { made = {name: text, kind}; })})) : []));
  }
  async function run() {
    if (q.value.trim()) {  // typed but not picked: saving now would quietly lose it
      err.textContent = "Pick one of the buttons above for “" + q.value.trim() + "”, or clear the box.";
      return;
    }
    const now = new Set(chosen.map((f) => f.id));
    const body = {};
    const add = [...now].filter((i) => !was.has(i)), remove = [...was].filter((i) => !now.has(i));
    if (add.length) body.add = add;
    if (remove.length) body.remove = remove;
    if (made) body.create = made;
    if (!Object.keys(body).length) return dlg.close();
    save.disabled = true;
    let r;
    try { r = await api("/api/series/" + encodeURIComponent(comicId) + "/franchises", body); }
    catch (e) { err.textContent = e.message; save.disabled = false; return; }
    dlg.close();
    onSaved(r.changed);
  }
  dlg.addEventListener("close", () => dlg.remove());
  draw();
  document.body.append(dlg);
  dlg.showModal();
  q.focus();
}
