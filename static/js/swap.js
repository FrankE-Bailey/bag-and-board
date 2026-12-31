// Replace with trades / Replace with issues: what would go, what replaces it, and one button that sends it to the Recycle Bin.
import {api, el, notice, relabel} from "./core.js";
import {size} from "./format.js";
import {href} from "./route.js";
import {openAddSeries} from "./addseries.js";
import {bookName, ranges} from "./collected-model.js";
import {couldHold, getLine, goLine, picked, wantFrom} from "./swap-model.js";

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
  // one button that finds what's missing, wants it, searches for it and downloads the best copy; under it, how that goes
  function getting(book, text, label) {
    const says = el("div", {class: "small", role: "status"});
    const btn = el("button", {type: "button", class: "small", icon: "search", text, "aria-label": label, onclick: () => ask()});
    const line = (t, cls) => { const d = el("div", {class: cls || "muted", text: t}); says.append(d); return d; };
    async function ask(choice) {
      btn.disabled = true; says.replaceChildren(el("span", {class: "muted", text: "Looking it up…"}));
      let r;
      try { r = await api("/api/series/" + encodeURIComponent(id) + "/swap/get", choice ? {book, picked: choice} : {book}); }
      catch (e) { says.replaceChildren(); line(e.message, "warn"); btn.disabled = false; return; }
      says.replaceChildren();
      if (r.added.length) line("Added " + r.added.join(", ") + " to your library, with only what's needed wanted.");
      for (const p of r.problems) line(p, "warn");
      for (const s of r.searching) follow(s, line(s.name + " " + ranges(s.numbers) + ": searching…"));
      for (const c of r.choose) says.append(choose(c));
      relabel(btn, r.searching.length ? "Asked for" : text);
      btn.disabled = r.searching.length > 0;
    }
    function choose(c) {
      const box = el("div", {class: "swap-pick"}, el("div", {text: c.options.length ? "Which one is " + c.name + (c.year ? " (" + c.year + ")" : "") + (c.numbers.length ? " " + ranges(c.numbers) : "") + "?" : "ComicVine has nothing called " + c.name + "."}));
      for (const v of c.options) box.append(el("button", {type: "button", class: "small", text: v.name + (v.start_year ? " (" + v.start_year + ")" : "") + " · " + [v.publisher, v.issues + (v.issues === 1 ? " issue" : " issues")].filter(Boolean).join(" · "),
        onclick: () => ask({[c.key]: v.volume_id})}));
      box.append(el("button", {type: "button", class: "linkish small", text: "Search ComicVine myself", onclick: () => { dlg.close(); openAddSeries(c.name); }}));
      return box;
    }
    async function follow(s, row) {
      for (;;) {
        await new Promise((r) => setTimeout(r, 2000));
        if (!dlg.isConnected) return;
        let j;
        try { j = await api("/api/jobs/" + encodeURIComponent(s.job)); } catch (e) { row.textContent = s.name + ": " + e.message; return; }
        row.textContent = getLine(s.name, s.numbers, j);
        if (j.state !== "queued" && j.state !== "running") return;
      }
    }
    return {btn, says};
  }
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
    const m = wantFrom(b.issues), here = b.issues.filter((i) => i.here).length, n = b.issues.length - here;
    const g = n ? getting(b.id, n === 1 ? "Get the missing one" : "Get the " + n + " missing", "Get the issues of this trade that are missing") : null;
    return el("div", {}, el("div", {class: "small muted", text: "Its stories come from " + b.issues.length + (b.issues.length === 1 ? " issue" : " issues") + "; you have " + here}),
      ...m.want.map((s) => el("div", {class: "swap-row small"}, el("span", {}, el("a", {href: href("series", {id: s.comic_id}), text: s.name}), " ", el("span", {class: "muted", text: ranges(s.numbers)})),
)),
      ...m.add.map((s) => el("div", {class: "swap-row small"}, el("span", {}, s.name + " ", el("span", {class: "muted", text: ranges(s.numbers) + " · not in your library"})))),
      g ? el("div", {class: "acts-inline"}, g.btn) : null, g && g.says);
  }
  function bookToGet(b) {
    const name = bookName(b), g = getting(b.id, "Get it", "Get " + name);
    return el("div", {}, el("div", {class: "swap-row small"}, el("span", {}, name, " ", el("span", {class: "muted", text: ranges(b.fills) + (b.listed ? " · in your library, without a file" : "")})), g.btn), g.says);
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
        ...more.map(bookToGet)) : null,
      plan.busy ? el("div", {class: "small warn", text: "A download for this series hasn't been filed yet; let it finish first."}) : null,
      more.length || plan.books.some((b) => (b.issues || []).some((i) => !i.here)) ? el("div", {class: "small muted", text: "What you get is searched for and downloaded right away. Your dashboard says when the swap can go ahead."}) : null,
      el("div", {class: "small muted", text: "What goes is marked Skipped, so it isn't fetched again. Get a file back from the Recycle Bin."}),
      err, el("div", {class: "acts-inline"}, go)));
  count();
  dlg.addEventListener("close", () => dlg.remove());
  document.body.append(dlg);
  dlg.showModal();
}
