// The download log: what each automatic search queued, by series, newest first.
import {el, api} from "../core.js";
import {href} from "../route.js";
import {sessionTitle, issuesText, wantedText} from "../auto-model.js";

export function render(root) {
  let gone = false, last = null;
  const list = el("div", {class: "al-log"}, el("div", {class: "empty", text: "Loading…"}));
  const older = el("button", {type: "button", text: "Show older", hidden: true, onclick: () => load()});
  root.append(el("section", {class: "panel"},
    el("div", {class: "bar"}, el("strong", {icon: "history", text: "Automatic downloads"}),
      el("a", {class: "button right", icon: "left", href: href("wanted"), text: "Wanted"})),
    el("div", {class: "pad muted small", text: "What each automatic search found and queued. Downloads you started yourself aren't listed."}),
    list, el("div", {class: "pad"}, older)));

  function line(x) {
    const name = x.series || "A series removed since", year = x.year ? el("span", {class: "muted small", text: " (" + x.year + ")"}) : null;
    const wanted = wantedText(x);
    return el("li", {},
      x.here ? el("a", {href: href("series", {id: x.comic_id}), text: name}) : el("span", {text: name}), year, ", " + issuesText(x),
      !x.here ? el("span", {class: "muted small", text: " · no longer in the library"}) : null,
      wanted ? el("span", {class: "small al-wanted"}, el("span", {class: "muted", text: wanted}),
        el("a", {href: href("wanted", {series: x.comic_id, look: "1"}), text: "Open in Wanted"})) : null);
  }

  async function load() {
    older.disabled = true;
    try {
      const v = await api("/api/auto/log" + (last === null ? "" : "?before=" + last));
      if (gone) return;
      const made = v.sessions.map((s) => el("section", {},
        el("h3", {}, sessionTitle(s), el("span", {class: "muted small", text: s.issues + (s.issues === 1 ? " issue" : " issues")})),
        el("ul", {}, ...s.series.map(line))));
      if (last === null) list.replaceChildren(...(made.length ? made : [el("div", {class: "empty", text: "Automatic search hasn't downloaded anything yet."})]));
      else list.append(...made);
      if (v.sessions.length) last = v.sessions[v.sessions.length - 1].at;
      older.hidden = !v.more;
    } catch (e) { if (!gone) { if (last === null) list.replaceChildren(el("div", {class: "empty", text: e.message})); else older.after(" " + e.message); } }
    older.disabled = false;
  }
  load();
  return () => { gone = true; };
}
