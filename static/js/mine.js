// "Yours": the person's own stars, tags and a note, on an issue (issue_id) or a series (issue_id ""). Each is kept as soon as it's changed.
import {el, api, notice} from "./core.js";
import {starsText, nextStars, splitTags} from "./mine-model.js";

// who: {comic_id, issue_id, annual}; now: {stars, tags, note} or null; changed(now) after each change
export function mineBox(who, now, changed) {
  let v = now || {stars: null, tags: [], note: ""};
  const said = el("span", {class: "muted small", role: "status", text: starsText(v.stars)});
  async function keep(change) {
    try { v = (await api("/api/mine", {...who, ...change})).mine || {stars: null, tags: [], note: ""}; } catch (e) { return notice(e.message); }
    draw();
    changed(v.stars || v.tags.length || v.note ? v : null);
  }
  const stars = [1, 2, 3, 4, 5].map((n) => el("button", {type: "button", class: "star", icon: "star", "aria-label": starsText(n), title: starsText(n), onclick: () => keep({stars: nextStars(v.stars, n)})}));
  const tags = el("input", {type: "text", list: "mine-tags", "aria-label": "Your tags, with commas between", placeholder: "Tags, with commas between", value: v.tags.join(", "),
    onchange: () => keep({tags: splitTags(tags.value)}), onkeydown: (e) => { e.stopPropagation(); if (e.key === "Enter") tags.blur(); }});
  const note = el("textarea", {rows: 2, maxlength: 5000, "aria-label": "Your note", placeholder: "A note to yourself", onchange: () => keep({note: note.value}), onkeydown: (e) => { if (e.key !== "Escape") e.stopPropagation(); }});
  note.value = v.note;
  function draw() {
    stars.forEach((b, i) => { b.classList.toggle("lit", i < (v.stars || 0)); b.setAttribute("aria-pressed", String(i < (v.stars || 0))); });
    said.textContent = starsText(v.stars);
    if (document.activeElement !== tags) tags.value = v.tags.join(", ");
  }
  draw();
  return el("div", {class: "mine"}, el("div", {class: "stars"}, ...stars, said), tags, note);
}

// the tags already in use, offered while typing
export function tagsOffered(tags) {
  const old = document.getElementById("mine-tags");
  const list = el("datalist", {id: "mine-tags"}, ...tags.map((t) => el("option", {value: t.tag})));
  if (old) old.replaceWith(list); else document.body.append(list);
}
