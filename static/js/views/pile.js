// The Read next pile (#/pile): what was put aside to read, top first; an issue leaves when it's been read.
import {el, api, notice} from "../core.js";
import {href} from "../route.js";
import {surprise, takeOff, toTop} from "../pile.js";

export function render(root) {
  let gone = false;
  const count = el("span", {class: "muted small"});
  const body = el("div", {}, el("div", {class: "empty", text: "Loading…"}));
  root.append(el("section", {class: "panel"}, el("div", {class: "bar"}, el("strong", {icon: "read", text: "Read next"}), count,
    el("button", {type: "button", class: "right", icon: "bolt", text: "Surprise me", title: "Open an unread comic picked at random", onclick: () => surprise()})), body));

  function line(x, at) {
    const img = el("img", {src: "/api/cover/issue/" + encodeURIComponent(x.comic_id) + "/" + encodeURIComponent(x.issue_id) + "?annual=" + (x.annual ? 1 : 0) + "&size=thumb",
      alt: "", loading: "lazy", decoding: "async"});
    img.addEventListener("error", () => img.remove());
    const act = (fn) => async (e) => {
      e.currentTarget.disabled = true;
      try { await fn(x); } catch (err) { notice(err.message); }
      if (!gone) load();
    };
    return el("li", {}, el("div", {class: "di-cover"}, img),
      el("div", {class: "di-what"}, el("a", {href: href("series", {id: x.comic_id}), text: x.label}),
        x.progress != null ? el("span", {class: "muted small", text: Math.round(x.progress * 100) + "% read"}) : null),
      el("div", {class: "acts-inline right"}, el("a", {class: "button primary small", icon: "read", href: href("read", {key: x.key, issue: x.issue_id}), text: "Read", "aria-label": "Read " + x.label}),
        at ? el("button", {type: "button", class: "small", icon: "up", text: "To the top", "aria-label": "Move " + x.label + " to the top", onclick: act(toTop)}) : null,
        el("button", {type: "button", class: "small", icon: "remove", text: "Take off", "aria-label": "Take " + x.label + " off the pile", onclick: act(takeOff)})));
  }
  async function load() {
    let r;
    try { r = await api("/api/read/pile"); } catch (e) { if (!gone) body.replaceChildren(el("div", {class: "empty", text: e.message})); return; }
    if (gone) return;
    count.textContent = r.pile.length ? r.pile.length + (r.pile.length === 1 ? " issue" : " issues") : "";
    body.replaceChildren(r.pile.length ? el("ol", {class: "pile"}, ...r.pile.map(line))
      : el("div", {class: "empty", icon: "big-read", text: "Nothing here yet. On a series page, open an issue and pick Read next to put it on the pile."}));
  }
  load();
  return () => { gone = true; };
}
