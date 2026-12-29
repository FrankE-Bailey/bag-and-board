// Coming up: the next issue of each of your series, by week, on its announced day or a guess from the last few.
import {el, api} from "../core.js";
import {href} from "../route.js";
import {comingGroups, comingWhen, comingNote, comingCover} from "../coming.js";

export function render(root) {
  let gone = false;
  const list = el("div", {}, el("div", {class: "empty", text: "Loading…"}));
  root.append(el("section", {class: "panel"},
    el("div", {class: "bar"}, el("strong", {icon: "releases", text: "Coming up"}),
      el("a", {class: "button right", icon: "left", href: href("releases"), text: "Releases by week"})),
    el("div", {class: "pad muted small", text: "The next issue of each of your series. Most days are worked out from when the last few came out, so take them as a guide, and a series that has ended can stay here a while. Paused series are left out."}),
    list));

  function card(i) {
    const c = comingCover(i);
    const img = el("img", {src: c.url, alt: "", loading: "lazy", decoding: "async"});
    const cover = el("div", {class: "cover"}, img, c.tag ? el("span", {class: "cu-tag", text: c.tag}) : null);
    img.addEventListener("error", () => cover.replaceChildren(el("div", {class: "noimg", text: "#" + i.number})));
    return el("a", {class: "icard", href: href("series", {id: i.comic_id})}, cover,
      el("div", {class: "cap"}, el("div", {class: "title", text: i.series + " #" + i.number}),
        el("div", {class: "small", text: comingWhen(i)}),
        el("div", {class: "muted small", text: comingNote(i)})));
  }

  api("/api/releases/coming").then((v) => {
    if (gone) return;
    const groups = comingGroups(v.items, v.this_week);
    list.replaceChildren(...(groups.length ? [el("div", {class: "cu-weeks"}, ...groups.map((g) => el("section", {class: "cu-week"},
      el("div", {class: "cu-head"}, el("strong", {text: g.title}), el("span", {class: "muted small", text: g.dates})),
      el("div", {class: "cu-cards"}, ...g.items.map(card)))))]
      : [el("div", {class: "empty", text: "Nothing to go by yet: none of your series has had an issue out lately."})]));
  }).catch((e) => { if (!gone) list.replaceChildren(el("div", {class: "empty", text: e.message})); });
  return () => { gone = true; };
}
