// Replace with trades / Replace with issues: what would go, what replaces it, and one button that sends it to the Recycle Bin.
import {api, el, notice, relabel} from "./core.js";
import {size} from "./format.js";
import {href} from "./route.js";
import {openAddSeries} from "./addseries.js";
import {bookName, ranges} from "./collected-model.js";
import {couldHold, goLine, picked, wantFrom} from "./swap-model.js";

// books: /collected's; issues: the series page's; done: called once something has gone
export async function openSwap(id, books, issues, done) {
  let plan;
  try { plan = await api("/api/series/" + encodeURIComponent(id) + "/swap"); }
  catch (e) { return notice(e.message); }
  const trades = plan.way === "trades", title = trades ? "Replace with trades" : "Replace with issues";
  const chosen = new Set(plan.books.filter((b) => !b.problem && b.files.length).map((b) => b.id));
  const err = el("div", {class: "small warn", role: "alert"});
  const go = el("button", {type: "button", icon: "remove", class: "danger", onclick: run});
  const dlg = el("dialog", {class: "panel popover swap", "aria-label": title});
  function count() {
    const p = picked(plan, chosen);
    relabel(go, goLine(p) + (p.bytes ? " (" + size(p.bytes) + ")" : ""));
    go.disabled = !p.keys.length || plan.busy;
  }
  const find = (name, numbers, search) => el("div", {class: "swap-row small"}, el("span", {}, name, " ", el("span", {class: "muted", text: ranges(numbers)})),
    el("button", {type: "button", class: "small", icon: "search", text: "Find it…", "aria-label": "Find " + name + " on ComicVine", onclick: () => { dlg.close(); openAddSeries(search || name); }}));
  function bookRow(b) {
    const name = trades ? bookName(b) : plan.books.length === 1 ? "This trade" : "Volume " + b.number;
    const box = el("input", {type: "checkbox", checked: chosen.has(b.id), disabled: !!b.problem || !b.files.length,
      onchange: () => { if (box.checked) chosen.add(b.id); else chosen.delete(b.id); count(); }});
    const goes = b.files.length ? (trades ? "holds " + ranges(b.files.map((f) => f.number)) + " of your files" : b.files.map((f) => f.name).join(", ")) + " · " + size(b.bytes)
      : "none of your files are inside it alone";
    return el("div", {class: "swap-book"}, el("label", {}, box, " ", el("strong", {text: name})),
      el("div", {class: "small muted", text: goes}), b.problem ? el("div", {class: "small warn", text: b.problem}) : null, trades ? null : insideRows(b));
  }
  function insideRows(b) {
    const m = wantFrom(b.issues), here = b.issues.filter((i) => i.here).length;
    return el("div", {}, el("div", {class: "small muted", text: "Its stories come from " + b.issues.length + (b.issues.length === 1 ? " issue" : " issues") + "; you have " + here}),
      ...m.want.map((s) => el("div", {class: "swap-row small"}, el("span", {}, el("a", {href: href("series", {id: s.comic_id}), text: s.name}), " ", el("span", {class: "muted", text: ranges(s.numbers)})),
        el("button", {type: "button", class: "small", icon: "wanted", text: "Want " + (s.issues.length === 1 ? "it" : "them"), "aria-label": "Want " + s.name + " " + ranges(s.numbers), onclick: (e) => want(s, e.currentTarget)}))),
      ...m.add.map((s) => find(s.name, s.numbers)));
  }
  async function want(s, btn) {
    btn.disabled = true;
    try {
      await api("/api/series/" + encodeURIComponent(s.comic_id) + "/issues/status", {issues: s.issues, status: "Wanted"});
      relabel(btn, "Wanted");
    } catch (e) { err.textContent = e.message; btn.disabled = false; }
  }
  async function run() {
    go.disabled = true;
    let r;
    try { r = await api("/api/series/" + encodeURIComponent(id) + "/swap", {keys: picked(plan, chosen).keys}); }
    catch (e) { err.textContent = e.message; return count(); }
    dlg.close();
    notice(r.recycled + (r.recycled === 1 ? " file" : " files") + " went to the Recycle Bin (" + size(r.bytes) + ")." + (r.problems.length ? " " + r.problems.join(". ") : ""));
    done();
  }
  const more = trades ? couldHold(books, issues) : [];
  dlg.append(el("div", {class: "bar"}, el("strong", {text: title}), el("button", {icon: "close", type: "button", class: "right", text: "Cancel", onclick: () => dlg.close()})),
    el("div", {class: "pad form"},
      el("div", {class: "small muted", text: trades ? "Single issues that are whole inside a trade you have can go. The trade stays, and so do your variant covers. Letters pages and adverts are usually only in the single issues."
        : "A trade can go once every issue its stories come from is here. Extras printed only in the trade go with it."}),
      ...plan.books.map(bookRow),
      plan.books.length ? null : el("div", {class: "small", text: trades ? "You don't have a trade of these yet." : "The Grand Comics Database doesn't say what's inside it, so there's no telling whether you have it all."}),
      trades && plan.kept.length ? el("div", {class: "small muted", text: "Staying, as no trade here holds them: " + ranges(plan.kept)}) : null,
      more.length ? el("details", {open: !plan.books.length}, el("summary", {class: "small", text: more.length === 1 ? "1 book would replace more" : more.length + " books would replace more"}),
        ...more.map((b) => find(bookName(b), b.fills, b.title && !bookName(b).startsWith(b.title) ? b.name + " " + b.title : b.name))) : null,
      plan.busy ? el("div", {class: "small warn", text: "A download for this series hasn't been filed yet; let it finish first."}) : null,
      el("div", {class: "small muted", text: "What goes is marked Skipped, so it isn't fetched again. Get a file back from the Recycle Bin."}),
      err, el("div", {class: "acts-inline"}, go)));
  count();
  dlg.addEventListener("close", () => dlg.remove());
  document.body.append(dlg);
  dlg.showModal();
}
