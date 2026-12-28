// Possible bundles: files that look like they hold several issues, to confirm. Marking one makes it count for each issue
// it holds; the file itself is never changed.
import {el, api, notice} from "../core.js";
import {href} from "../route.js";

export function render(root) {
  let gone = false;
  const body = el("div", {class: "work"});
  root.append(el("section", {class: "panel"}, el("div", {class: "bar"}, el("strong", {text: "Possible bundles"}),
    el("span", {class: "muted small", text: "· files that look like they hold several issues. Mark one and it counts for each of them; the file isn't changed."})), body));
  body.append(el("div", {class: "empty", text: "Loading…"}));
  api("/api/bundles").then((r) => { if (!gone) draw(r); }).catch((e) => body.replaceChildren(el("div", {class: "empty", text: e.message})));
  return () => { gone = true; };

  function draw(r) {
    const looking = r.checked < r.total
      ? el("div", {class: "muted small pad", text: "Still looking: " + r.checked.toLocaleString("en-US") + " of " + r.total.toLocaleString("en-US") + " files checked so far."}) : null;
    body.replaceChildren(...[looking, ...(r.files.length ? r.files.map(card)
      : [el("div", {class: "empty", text: looking ? "Nothing found yet." : "No possible bundles to confirm."})])].filter(Boolean));
  }

  function card(f) {
    const said = el("div", {class: "small"});
    const spec = el("input", {type: "text", value: f.spec, "aria-label": "Issues it holds", size: 10});
    const yes = el("button", {icon: "bundle", type: "button", class: "primary", text: "Mark as a bundle"});
    const no = el("button", {icon: "close", type: "button", text: "It isn't one"});
    const acts = el("div", {class: "acts-inline"}, el("label", {class: "small"}, "Holds issues ", spec), yes, no,
      el("a", {class: "small", href: href("read", {key: f.key}), text: "Look inside"}));
    const done = async (fn) => {
      yes.disabled = no.disabled = true; said.textContent = "";
      try { const t = await fn(); acts.remove(); said.textContent = t; }
      catch (e) { said.textContent = e.message; yes.disabled = no.disabled = false; }
    };
    yes.onclick = () => {
      if (!spec.value.trim()) return notice("Which issues does it hold? A range like 1-4.");
      done(async () => "It now counts for #" + (await api("/api/read/bundle", {key: f.key, spec: spec.value})).covers.join(", #"));
    };
    no.onclick = () => done(async () => { await api("/api/bundles/dismiss", {key: f.key}); return "Taken off the list."; });
    return el("div", {class: "fcard"},
      el("div", {class: "bar"}, el("a", {href: href("series", {id: f.comic_id}), text: f.series + (f.year ? " (" + f.year + ")" : "")}), el("strong", {text: "#" + f.number}),
        el("span", {class: "muted small", text: "you don't have #" + f.new.join(", #") + " by itself"})),
      el("div", {class: "muted small path", text: f.name}), acts, said);
  }
}
