// Key issues (#/keys): the comics where somebody well known first appears, by the person's copy of the Grand Comics Database.
import {el, api} from "../core.js";
import {href} from "../route.js";
import {GROUP_ICONS} from "../icons.js";
import {keyText, pick, tally} from "../keys-model.js";

export function render(root) {
  let gone = false, keys = [];
  const choice = (label, opts) => el("select", {"aria-label": label, onchange: () => draw()}, ...opts.map(([value, text]) => el("option", {value, text})));
  const which = choice("Which", [["have", "The ones I have"], ["missing", "The ones I don't"], ["all", "All"]]);
  const order = choice("Order", [["known", "Best known first"], ["series", "By series"], ["old", "Oldest first"]]);
  const count = el("span", {class: "muted small"});
  const body = el("div", {}, el("div", {class: "empty", text: "Loading…"}));
  root.append(el("section", {class: "panel"}, el("div", {class: "bar"}, el("strong", {icon: "key", text: "Key issues"}), count,
    el("span", {class: "right acts-inline"}, which, order)), body,
    el("div", {class: "pad small muted", text: "Where somebody first appears who is in 30 or more stories, by the Grand Comics Database (CC BY-SA 4.0). It isn't a price guide."})));

  function card(k) {
    const img = el("img", {src: "/api/cover/issue/" + encodeURIComponent(k.comic_id) + "/" + encodeURIComponent(k.issue_id) + "?annual=0&size=small", alt: "", loading: "lazy", decoding: "async"});
    img.addEventListener("error", () => img.remove());
    const group = k.have ? "have" : k.status === "Wanted" ? "wanted" : "skipped";
    return el("a", {class: "kcard" + (k.have ? "" : " lacking"), href: href("series", {id: k.comic_id})}, el("div", {class: "kcover"}, img),
      el("strong", {text: k.series + " #" + k.number + (k.year ? " (" + k.year + ")" : "")}),
      el("span", {class: "small", text: keyText(k.who, 5)}),
      k.have ? null : el("span", {class: "badge " + (group === "wanted" ? "wanted" : ""), icon: GROUP_ICONS[group], text: group === "wanted" ? "Wanted" : "Skipped"}));
  }
  function draw() {
    const shown = pick(keys, which.value, order.value);
    body.replaceChildren(shown.length ? el("div", {class: "vgrid kgrid"}, ...shown.map(card)) : el("div", {class: "empty", icon: "key", text: !keys.length
      ? "No key issues yet. They come from your copy of the Grand Comics Database: say where it is in Settings, Library."
      : which.value === "have" ? "None in your library yet." : "You have them all."}));
  }
  (async () => {
    try { keys = (await api("/api/keys")).keys; } catch (e) { if (!gone) body.replaceChildren(el("div", {class: "empty", text: e.message})); return; }
    if (gone) return;
    count.textContent = keys.length ? tally(keys) : "";
    draw();
  })();
  return () => { gone = true; };
}
