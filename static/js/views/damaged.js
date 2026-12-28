// Damaged comics: what the library check found. It reads each comic once in the background and never changes one; a better
// copy is searched for only when asked, and takes the damaged one's place when it's filed.
import {el, api, notice, relabel} from "../core.js";
import {href} from "../route.js";
import {checkLine, wrongLine, noSearch} from "../damaged-model.js";

export function render(root) {
  let gone = false, timer = null, shown = null, running = false;
  const line = el("div", {class: "muted small pad", "aria-live": "off"});
  const list = el("div", {class: "fcards"}, el("div", {class: "empty", text: "Loading…"}));
  const go = el("button", {icon: "play", type: "button", class: "small right", text: "Start the check", disabled: true, onclick: async () => {
    go.disabled = true;
    try { say(await api("/api/damaged/run", {run: !running})); } catch (e) { notice(e.message, "error"); }
    go.disabled = false;
  }});
  root.append(el("section", {class: "panel"}, el("div", {class: "bar"}, el("strong", {text: "Damaged comics"}),
    el("span", {class: "muted small", text: "· comics with bad or missing pages. Checking only reads them."}), go), el("div", {class: "work cn-page"}, line, list)));
  load();
  return () => { gone = true; clearTimeout(timer); };

  function say(s) {
    running = s.running;
    line.textContent = checkLine(s);
    relabel(go, running ? "Pause the check" : "Start the check", running ? "pause" : "play");
  }

  async function load() {
    try {
      const r = await api("/api/damaged");
      if (gone) return;
      say(r);
      go.disabled = false;
      const now = JSON.stringify(r.files);
      if (now !== shown) { shown = now; draw(r); }  // only when it changed, so a button isn't redrawn under a finger
    } catch (e) { if (!gone) line.textContent = e.message; }
    if (!gone) timer = setTimeout(load, 10000);
  }

  function draw(r) {
    const open = r.files.filter((f) => !f.left), left = r.files.filter((f) => f.left);
    list.replaceChildren(...(open.length ? open.map(card) : [el("div", {class: "empty", text: r.checked ? "No damaged comics found" + (r.checked < r.total ? " so far." : ".") : "Nothing checked yet."})]),
      ...(left.length ? [el("details", {class: "group"}, el("summary", {text: "Left as they are (" + left.length + ")"}), ...left.map(card))] : []));
  }

  function card(f) {
    const why = noSearch(f);
    const leave = el("button", {icon: f.left ? "undo" : "hide", type: "button", text: f.left ? "Back on the list" : "Leave it as it is", title: f.left ? null : "Take it off the list. The comic isn't touched.", onclick: async () => {
      leave.disabled = true;
      try { await api("/api/damaged/leave", {key: f.key, left: !f.left}); clearTimeout(timer); load(); }
      catch (e) { notice(e.message, "error"); leave.disabled = false; }
    }});
    return el("div", {class: "fcard"},
      el("div", {class: "bar"}, f.series ? el("a", {href: href("series", {id: f.comic_id}), text: f.series + (f.year ? " (" + f.year + ")" : "")}) : el("strong", {text: "Not matched"}),
        f.number ? el("strong", {text: (f.annual ? "Annual #" : "#") + f.number}) : null, el("span", {class: "bad small", text: wrongLine(f.wrong)})),
      el("div", {class: "muted small path", text: f.name}),
      el("div", {class: "acts-inline"},
        why ? el("span", {class: "muted small", text: why}) : el("a", {icon: "search", class: "button primary", href: href("better-copies", {series: f.comic_id, issues: f.issue_id}), text: "Search for a better copy"}),
        leave, el("a", {class: "small", href: href("read", {key: f.key}), text: "Look inside"})));
  }
}
