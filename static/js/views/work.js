// The work pages: Dead ends, Unmatched files, Duplicates, Variants, Rename files and Filing history.
import {el, api, notice, agoEl, store, seriesButton} from "../core.js";
import {BADGE_ICONS} from "../icons.js";
import {describeBatch, undoLines, opLabel, entryText} from "../filing.js";
import {describeEdit} from "../editing.js";
import {href} from "../route.js";
import {size, day} from "../format.js";
import {groupBySeries, baseName, folderOf, isVariantFolder, collectSummary,
        actionLabel, progressText, skipToEnd, previewRows, keyAction, filesMatched, numberRange, yearClash, volumeYearClash, dropSummary, missingSeries, dropGroups} from "../work.js";
import {FORMATS} from "../trades.js";
import {openAddSeries} from "../addseries.js";
import {guessChip, sureCount, candidateLabel, otherName} from "../importing.js";

let forms = 0;
const TITLES = {"dead-ends": "Dead ends", unmatched: "Import", duplicates: "Duplicates", variants: "Variants",
                rename: "Rename files", history: "Filing history"};
const num = (i) => (i.annual ? "Annual #" : "#") + i.number;
const open = async (path) => { try { await api("/api/open", {path}); } catch (e) { notice(e.message); } };
const openBtn = (path) => el("button", {icon: "open", type: "button", text: "Open", onclick: () => open(path)});
// for a "no series called X" reason: a button opening Add series over this page, searching ComicVine for X
const addSeriesLink = (reason) => {
  const name = missingSeries(reason);
  return name ? el("button", {icon: "add", type: "button", class: "small", text: "Add series", "aria-label": "Add series " + name, onclick: () => openAddSeries(name)}) : null;
};
const seriesLink = (cid, name) => el("a", {href: href("series", {id: cid}), text: name || "(series " + cid + ")"});

export function render(root, params) {
  const view = params.view;
  const note = el("span", {class: "muted small"});
  const body = el("div", {class: "work"}, el("div", {class: "empty", text: "Loading…"}));
  root.append(el("section", {class: "panel"}, el("div", {class: "bar"}, el("strong", {text: TITLES[view]}), note), body));
  let gone = false, off = null;
  const show = (...kids) => { if (!gone) body.replaceChildren(...kids.filter(Boolean)); };
  const fail = (e) => show(el("div", {class: "empty", text: e.message}));
  ({"dead-ends": deadEnds, unmatched, duplicates, variants, rename, history})[view]().catch(fail);
  return () => { gone = true; if (off) off(); };

  /* ---------- dead ends ---------- */
  async function deadEnds() {
    const rows = (await api("/api/dead-ends")).issues;
    note.textContent = "· issues whose last two searches found nothing: series searches skip them until the retry date";
    if (!rows.length) return show(el("div", {class: "empty", text: "No dead ends."}));
    show(...groupBySeries(rows).map(g => el("div", {class: "group"},
      el("div", {class: "group-head"}, seriesLink(g.comic_id, g.series),
        el("span", {class: "muted small", text: g.items.length + " dead end" + (g.items.length === 1 ? "" : "s")}),
        el("a", {class: "button right", href: href("wanted", {series: g.comic_id, issues: g.items.map(i => i.issue_id).join(",")}),
                 icon: "search", text: "Search all now"})),
      el("table", {}, el("tbody", {}, ...g.items.map(i => el("tr", {},
        el("td", {text: num(i)}), el("td", {class: "muted", text: i.year || ""}),
        el("td", {class: "muted small", text: "searched " + i.searched + " times"}),
        el("td", {class: "muted small", text: "retry from " + day(i.retry_after)}),
        el("td", {class: "n"}, el("a", {icon: "search", class: "button", href: href("wanted", {series: i.comic_id, issues: i.issue_id}), text: "Search now"})))))))));
  }

  /* ---------- unmatched ---------- */
  async function unmatched() {
    const [plans, dropped] = await Promise.all([api("/api/library/folders").then((r) => r.folders),
      api("/api/drop").catch(() => null)]);
    if (gone) return;
    let shelf = null;
    const total = plans.length;
    let resolved = 0, filesLeft = plans.reduce((n, p) => n + p.count, 0);
    const tally = () => { note.textContent = "· " + progressText(total, resolved, filesLeft); };
    tally();
    const top = importPanel(plans);
    const closed = new Set(["duplicate", "damaged"]);  // the drop folder's groups folded away: what needs you comes first
    // the drop folder's files that couldn't be filed by themselves, above the library's own
    function dropPanel(d) {
      const line = dropSummary(d);
      if (!line) return null;
      const scan = el("button", {icon: "search", type: "button", text: "Look now", title: "Look in the drop folder now (new files are filed once they've sat unchanged for a minute)",
        onclick: async () => {
          scan.disabled = true;
          try {
            const r = await api("/api/drop/scan", {});
            notice(r.filed ? "Filed " + r.filed + " from the drop folder." : "Nothing new to file from the drop folder.");
            const fresh = await api("/api/drop");
            if (!gone) panel.replaceWith(dropPanel(fresh) || el("div"));
          } catch (e) { notice(e.message); scan.disabled = false; }
        }});
      const redraw = async () => {
        const fresh = await api("/api/drop");
        if (!gone && panel.isConnected) panel.replaceWith(dropPanel(fresh) || el("div"));
      };
      const paths = (files) => files.map((f) => f.path);
      const act = (text, pic, title, url, files, said) => {
        const b = el("button", {type: "button", class: "small", icon: pic, text, title, onclick: async () => {
          b.disabled = true;
          try { notice(said(await api(url, {paths: paths(files)}))); await redraw(); }
          catch (e) { notice(e.message); b.disabled = false; }
        }});
        return b;
      };
      const again = (files, text) => act(text, "retry", "Look this up and check it again now, in the background", "/api/drop/retry", files,
        (r) => "Trying " + r.trying + " again in the background.");
      const aside = (files, text) => act(text, "ban", "Move to the _Unmatchable folder in the drop folder, which is never looked at. Undo it in Filing history", "/api/drop/aside", files,
        (r) => r.problems.length ? r.problems.join(" ") : "Set " + r.moved + " aside. Undo it in Filing history.");
      const dropRow = (f) => {
        const row = el("div", {class: "frow"});
        row.append(el("div", {}, el("span", {text: f.name}), " ", el("span", {class: "muted small", text: "· " + (f.trying ? "trying again…" : f.reason)}), " ", openBtn(f.path),
          " ", addSeriesLink(f.reason), " ", f.trying ? null : again([f], "Try again"), " ", aside([f], "Set aside")),
          matchForm(f, row, null, "/api/drop/assign"));
        return row;
      };
      const dropGroup = (g) => el("details", {class: "drop-group", open: !closed.has(g.id),
          ontoggle: (e) => { if (e.target.open) closed.delete(g.id); else closed.add(g.id); }},
        el("summary", {}, el("strong", {text: g.title + " (" + g.files.length + ")"}), " ", el("span", {class: "muted small", text: g.hint})),
        g.files.length > 1 ? el("div", {class: "acts-inline small"}, again(g.files, "Try all " + g.files.length + " again"),
          aside(g.files, "Set all " + g.files.length + " aside")) : null,
        ...g.files.map(dropRow));
      // files being tried again: look for their results, unless a match is being typed
      if (d.waiting.some((f) => f.trying)) {
        const poll = () => setTimeout(() => {
          if (gone || !panel.isConnected) return;
          if (panel.querySelector(".match :focus")) return poll();
          redraw().catch(() => {});
        }, 4000);
        poll();
      }
      const panel = el("div", {class: "fcard drop-panel"},
        el("div", {class: "bar"}, el("strong", {icon: "import", text: "Drop folder"}), el("span", {class: "muted small", text: line}), d.ready ? scan : null),
        ...dropGroups(d.waiting).map(dropGroup));
      return panel;
    }
    const drops = dropPanel(dropped);
    if (!plans.length) return show(drops, top, el("div", {class: "empty", text: "Every file in the library is matched."}));
    async function seriesList() {
      if (!shelf) shelf = (await api("/api/shelf")).series;
      return shelf;
    }
    function matchForm(f, row, onDone, url = "/api/library/assign") {
      const lid = "mad-series-" + (++forms);
      const pick = el("input", {type: "search", placeholder: "Series", "aria-label": "Series", list: lid});
      const list = el("datalist", {id: lid});
      const issue = el("select", {"aria-label": "Issue", disabled: true}, el("option", {text: "Pick a series first"}));
      const go = el("button", {icon: "link", type: "button", class: "primary", text: "Match", disabled: true});
      const msg = el("span", {class: "muted small"});
      let chosen = null;
      seriesList().then(rows => list.replaceChildren(...rows.map(s => el("option", {value: s.name + " (" + (s.year || "?") + ") · " + s.comic_id}))));
      pick.addEventListener("change", async () => {
        const m = /· (\S+)$/.exec(pick.value);
        chosen = m && shelf && shelf.find(s => s.comic_id === m[1]);
        if (!chosen) { issue.disabled = go.disabled = true; return; }
        msg.textContent = "Loading issues…";
        try {
          const g = await api("/api/series/" + encodeURIComponent(chosen.comic_id) + "/gallery");
          issue.replaceChildren(...g.issues.map(i => el("option", {value: i.issue_id + "|" + (i.annual ? 1 : 0), text: num(i) + (i.year ? " (" + i.year + ")" : "") + " · " + i.status})));
          issue.disabled = go.disabled = false; msg.textContent = "";
        } catch (e) { msg.textContent = e.message; }
      });
      go.addEventListener("click", async () => {
        const [iid, a] = issue.value.split("|");
        go.disabled = true;
        try {
          await api(url, {path: f.path, comic_id: chosen.comic_id, issue_id: iid, annual: a === "1"});
          row.replaceWith(el("div", {class: "frow st-finished small"},
            el("span", {text: baseName(f.path) + " → " + chosen.name + " " + issue.selectedOptions[0].text.split(" · ")[0] + " "}),
            seriesButton(chosen.comic_id)));
          if (onDone) onDone();
        } catch (e) { msg.textContent = e.message; go.disabled = false; }
      });
      return el("div", {class: "match"}, pick, list, issue, go, msg);
    }

    // a card per folder, in the server's order; `cur` is the one the keys act on
    const list = el("div", {class: "fcards"});
    let cards = plans.map(plan => ({folder: plan.folder, plan, node: el("div", {class: "fcard"}), done: false}));
    let cur = null, lookTimer = 0;
    const cvSeen = new Set();
    const needsCv = (p) => p.action === "add" || p.confidence !== "high";
    const label = (s) => s.name + (s.year ? " (" + s.year + ")" : "");
    const volLabel = (v) => v.name + (v.start_year ? " (" + v.start_year + ")" : "");
    const plural = (n, w) => n + " " + w + (n === 1 ? "" : "s");
    // "Providence V2015" for ...\Providence\V2015; the last 3 folders for "stay matched"
    const folderLabel = (f) => /^v\d{4}$/i.test(baseName(f)) ? baseName(folderOf(f)) + " " + baseName(f) : baseName(f);
    const tail = (f) => f.split(/[\\/]/).filter(Boolean).slice(-3).join("\\");
    const target = (c) => c.plan.action === "add" ? volLabel(c.chosen) : label(c.plan.suggestion);

    function setCurrent(c, scroll) {
      if (cur && cur !== c) { cur.node.classList.remove("current"); cur.node.removeAttribute("aria-current"); }
      cur = c;
      if (!c) return;
      c.node.classList.add("current");
      c.node.setAttribute("aria-current", "true");
      if (scroll) c.node.scrollIntoView({block: "nearest"});
      // looked up once it stays current a moment, so holding j doesn't ask ComicVine for every card passed
      clearTimeout(lookTimer);
      lookTimer = setTimeout(() => { if (!gone && cur === c) lookup(c); }, 300);
    }
    // the next card not done, `step` cards along (falling back the other way); none leaves no card current
    function move(step, fallback) {
      const i = cards.indexOf(cur);
      for (let j = i + step; j >= 0 && j < cards.length; j += step) if (!cards[j].done) return setCurrent(cards[j], true);
      if (fallback) for (let j = i - step; j >= 0 && j < cards.length; j -= step) if (!cards[j].done) return setCurrent(cards[j], true);
      if (cur && cur.done) setCurrent(null);
    }
    function skip(c) {
      const i = cards.indexOf(c);
      cards = skipToEnd(cards, c.folder);
      list.replaceChildren(...cards.map(x => x.node));
      if (c !== cur) return;
      const next = cards.slice(i).find(x => !x.done && x !== c) || cards.find(x => !x.done);
      setCurrent(next || c, true);
    }

    // ComicVine for this folder, once per visit (a failure is remembered too)
    async function lookup(c) {
      if (c.done || cvSeen.has(c.folder) || !needsCv(c.plan)) return;
      cvSeen.add(c.folder);
      c.cvBusy = true;
      draw(c);
      let r;
      try { r = await api("/api/library/folders/cv?path=" + encodeURIComponent(c.folder)); }
      catch (e) { r = {error: e.message}; }
      c.cv = r; c.cvBusy = false;
      if (gone || c.done) return;
      const best = bestOf(r);
      if (c.plan.action === "add" && best && best.in_catalogue && !c.handPicked) return replan(c, best.volume_id);
      // a catalogue series of another year: ComicVine's volume of the folder's year is the likelier match
      const clash = ["link", "files"].includes(c.plan.action) && yearClash(c.plan);
      if (clash && !c.handPicked && best && !best.in_catalogue && sameYear(c.plan, best)) {
        const was = c.plan.suggestion;
        pickVolume(c, best);
        c.note = "Switched to ComicVine's " + volLabel(best) + ": the catalogue's " + label(was) + " is another volume.";
      } else if (c.plan.action === "add" && !c.chosen) preselect(c);
      draw(c);
    }
    const bestOf = (r) => (r && !r.error && r.results.find(v => v.volume_id === r.best)) || null;
    // the folder names a year and the volume started in it
    const sameYear = (p, v) => p.year != null && v.start_year != null && !volumeYearClash(p, v);
    function choose(c, v) { c.chosen = v; c.fmt = v.format || "issues"; }
    // an add card's volume: ComicVine's likeliest only when it started in the folder's year; else Frank picks
    function preselect(c) {
      const b = bestOf(c.cv);
      if (b && !b.in_catalogue && sameYear(c.plan, b)) choose(c, b);
      else c.chosen = null;
    }
    // ComicVine searched for another name (Enter or the button); the volume list shows what it found
    async function searchCv(c, name) {
      name = (name || "").trim();
      if (name.length < 2 || c.searching) return;
      c.searching = true; c.cvSaid = "Searching ComicVine…"; draw(c);
      try {
        c.cv = await api("/api/library/folders/cv?path=" + encodeURIComponent(c.folder) + "&name=" + encodeURIComponent(name));
        c.cvSaid = c.cv.results.length ? "" : "ComicVine found nothing for " + name;
        if (c.plan.action === "add" && !c.busy) preselect(c);
      } catch (e) { c.cvSaid = e.message; }
      c.searching = false;
      if (!gone && !c.done) draw(c);
    }
    async function replan(c, cid, hand) {
      if (c.busy) return;
      if (hand) { c.handPicked = true; c.note = ""; }
      c.msg = "Loading…"; draw(c);
      try {
        c.plan = await api("/api/library/folders/plan?path=" + encodeURIComponent(c.folder) + "&comic_id=" + encodeURIComponent(cid));
        c.msg = ""; c.open = false; c.all = false; c.chosen = null;
      } catch (e) { c.msg = e.message; }
      if (!gone) draw(c);
    }
    // a ComicVine volume picked from the list: a catalogue series re-plans, any other is added
    function pickVolume(c, v, hand) {
      if (c.busy) return;
      if (hand) { c.handPicked = true; c.note = ""; }
      if (v.in_catalogue) return replan(c, v.volume_id, hand);
      if (c.plan.action !== "add") {
        c.plan = {...c.plan, action: "add", suggestion: null, pinned_from: null, paired: 0,
                  pairs: c.plan.pairs.map(p => ({path: p.path, size: p.size, number: p.number == null ? null : p.number}))};
      }
      choose(c, v); c.open = false; c.all = false;
      draw(c);
    }

    async function apply(c) {
      if (c.busy || c.done) return;
      const p = c.plan, body = {path: p.folder, action: p.action};
      if (p.action === "link") body.comic_id = p.suggestion.comic_id;
      if (p.action === "add") { body.volume_id = c.chosen.volume_id; body.format = c.fmt; body.want_missing = wantMissing(); }
      if (p.action === "files") {
        body.issues = p.pairs.filter(x => x.issue_id).map(x => ({path: x.path, comic_id: p.suggestion.comic_id, issue_id: x.issue_id, annual: !!x.annual}));
      }
      c.busy = true; c.msg = "";
      draw(c);
      let r;
      try { r = await api("/api/library/folders/apply", body); }
      catch (e) { c.busy = false; c.msg = e.message; if (!gone) draw(c); return; }
      const other = p.action === "add" && c.alsoName ? otherName(p.name, c.chosen.name) : null;
      if (other) {
        try { await api("/api/series/" + encodeURIComponent(r.comic_id || c.chosen.volume_id) + "/edit", {alt_names: [other]}); }
        catch (e) { notice("The series was added, but its other name wasn't saved: " + e.message); }
      }
      c.busy = false;
      if (gone || c.done) return;  // finished meanwhile (its last file matched by hand)
      filesLeft -= filesMatched(p.count, handled(p), r.left.length);
      finish(c, folderLabel(p.folder) + " → " + target(c) + ": " + r.matched + " matched" + (r.left.length ? ", " + r.left.length + " left" : ""),
             r.left, r.batch, r.comic_id);
    }
    const handled = (p) => p.pairs.filter(x => x.handled).length;
    // the card collapses to its done line (with any files still left); resolved once nothing is left
    function finish(c, line, left, batch, comicId) {
      c.done = true; c.msg = ""; c.comicId = comicId || (p => p && p.suggestion && p.suggestion.comic_id)(c.plan);
      c.line = line; c.batch = batch || null; c.left = left; c.leftN = left.length;
      if (!left.length) resolved += 1;
      tally();
      draw(c);
      if (c === cur) move(1, true);
    }
    // a file of the card matched by hand; the last one resolves the card
    function handMatched(c) {
      filesLeft -= 1;
      if (!c.done) {
        const p = c.plan, n = handled(p);
        if (n >= p.count) return finish(c, folderLabel(p.folder) + " → " + (p.suggestion ? label(p.suggestion) : "by hand") + ": " + n + " matched by hand", []);
      } else if (--c.leftN === 0) {
        resolved += 1;
        if (c === cur) move(1, true);
      }
      tally();
    }

    function previewTable(c) {
      const p = c.plan, {rows, more} = previewRows(p.pairs, c.all ? Infinity : 8);
      const lines = rows.map(x => {
        const tr = el("tr", {class: x.conflict ? "conflict" : ""});
        let what;
        if (x.handled) what = el("td", {class: "st-finished small", text: "matched by hand"});
        else if (x.issue_id) what = el("td", {text: (x.annual ? "Annual #" : "#") + (x.number == null ? "?" : x.number) + (x.conflict ? " · two files for one issue" : "")});
        else if (x.reason) what = el("td", {class: "st-failed", text: x.reason});
        else what = el("td", {class: x.number == null ? "muted" : "", text: x.number == null ? "no issue number" : "#" + x.number});
        const acts = el("td", {class: "n"});
        if (x.reason || x.conflict) acts.append(openBtn(x.path));
        if (x.reason && !x.handled && p.action !== "add") {
          // the form's "done" line takes the whole row
          const slot = {replaceWith: (d) => tr.replaceChildren(el("td", {colspan: "3"}, d))};
          const btn = el("button", {icon: "link", type: "button", text: "Match to…", onclick: () => btn.replaceWith(matchForm(x, slot, () => {
            x.handled = true; handMatched(c);
          }))});
          acts.append(btn);
        }
        tr.append(el("td", {class: "small path", text: baseName(x.path)}), what, acts);
        return tr;
      });
      const table = el("table", {class: "pairs"}, el("tbody", {}, ...lines));
      if (!more && !c.all) return table;
      const toggle = el("button", {type: "button", class: "linkish small", text: c.all ? "first 8" : "all " + p.count,
                                   onclick: () => { c.all = !c.all; draw(c); }});
      return el("div", {}, table, toggle);
    }

    function suggestion(c) {
      const p = c.plan;
      if (p.action !== "add") {
        const s = p.suggestion;
        return el("div", {class: "small"}, seriesLink(s.comic_id, label(s)),
          (s.publisher ? " · " + s.publisher : "") + " · " + p.paired + " of " + plural(p.count, "file") + " pair");
      }
      if (c.chosen) {
        const v = c.chosen;
        const other = otherName(p.name, v.name);
        const tick = el("input", {type: "checkbox", checked: !!c.alsoName, onchange: (e) => { c.alsoName = e.target.checked; }});
        return el("div", {class: "small"}, el("div", {text: volLabel(v) + (v.publisher ? " · " + v.publisher : "") + " · " +
          plural(v.issues || 0, "issue") + " on ComicVine" +
          (numberRange(c.plan.pairs) ? " · your " + plural(c.plan.count, "file") + (c.plan.count === 1 ? " runs " : " run ") + numberRange(c.plan.pairs) : "")}),
          other ? el("label", {}, tick, " Also search for it as “" + other + "”") : null);
      }
      if (c.cvBusy) return el("div", {class: "muted small", text: "Looking up ComicVine…"});
      if (c.cv && !c.cv.error) return el("div", {class: "muted small", text: c.cv.results.length ? "Pick the ComicVine volume below" : "ComicVine found nothing by this name"});
      return c.cv ? null : el("div", {class: "muted small", text: "Not in your catalogue"});
    }

    // "Different series…": a catalogue series (re-plans), or one of ComicVine's volumes when looked up
    function seriesPanel(c) {
      const lid = "mad-series-" + (++forms), said = el("span", {class: "muted small"});
      const box = el("input", {type: "search", placeholder: "Series in your catalogue", "aria-label": "Series", list: lid});
      const dl = el("datalist", {id: lid});
      seriesList().then(rows => dl.replaceChildren(...rows.map(s => el("option", {value: s.name + " (" + (s.year || "?") + ") · " + s.comic_id}))))
        .catch(e => { said.textContent = e.message; });
      box.addEventListener("change", () => {
        const m = /· (\S+)$/.exec(box.value);
        if (m && shelf && shelf.some(s => s.comic_id === m[1])) replan(c, m[1], true);
      });
      c.box = box;
      return el("div", {class: "match"}, box, dl, said, c.plan.action === "add" ? null : cvPicker(c));
    }
    // ComicVine's volumes as a pick list, and a box to search it for another name
    function cvPicker(c) {
      const kids = [];
      const res = c.cv && !c.cv.error ? c.cv.results : [];
      if (res.length) {
        const ordered = [...res].sort((a, b) => (b.volume_id === c.cv.best) - (a.volume_id === c.cv.best));
        const sel = el("select", {"aria-label": "ComicVine volume"}, el("option", {value: "", text: "ComicVine: pick a volume…"}),
          ...ordered.map(v => el("option", {value: v.volume_id, text: volLabel(v) + (v.publisher ? " · " + v.publisher : "") + " · " +
            plural(v.issues || 0, "issue") + (v.in_catalogue ? " · in your catalogue" : "") + (v.volume_id === c.cv.best ? " · likeliest" : "")})));
        sel.value = c.chosen ? c.chosen.volume_id : "";
        sel.addEventListener("change", () => { const v = res.find(x => x.volume_id === sel.value); if (v) pickVolume(c, v, true); });
        kids.push(sel);
      }
      const q = el("input", {type: "search", placeholder: "Search ComicVine for…", "aria-label": "Search ComicVine for", value: c.cvName || ""});
      q.addEventListener("input", () => { c.cvName = q.value; });
      q.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); searchCv(c, q.value); } });
      c.cvBox = q;
      kids.push(q, el("button", {icon: "search", type: "button", text: "Search", disabled: !!c.searching, onclick: () => searchCv(c, q.value)}),
                el("span", {class: "muted small", text: c.cvSaid || ""}));
      return el("div", {class: "match cvpick"}, ...kids);
    }

    function draw(c) {
      const p = c.plan, n = c.node;
      const focused = c.box && document.activeElement === c.box ? c.box.value : null;
      const cvFocused = c.cvBox && document.activeElement === c.cvBox;
      c.box = null; c.cvBox = null; c.primary = null;
      if (c.done) {
        n.className = "fcard done" + (c === cur ? " current" : "");
        const line = el("div", {class: "st-finished small", text: c.line + " "},
          seriesButton(c.comicId), c.comicId && c.batch ? " " : null,
          c.batch ? el("a", {href: href("history"), text: "Undo in Filing history"}) : null);
        n.replaceChildren(line, ...(c.left || []).map(f => {
          const row = el("div", {class: "frow"});
          const btn = el("button", {icon: "link", type: "button", text: "Match to…", onclick: () => btn.replaceWith(matchForm(f, row, () => {
            handMatched(c);
          }))});
          row.append(el("span", {class: "small path", text: baseName(f.path)}), el("span", {class: "muted small", text: f.reason || ""}), openBtn(f.path), btn);
          return row;
        }));
        return;
      }
      const chip = p.action === "add" ? guessChip(p.guess) : null;
      const head = el("div", {class: "group-head"}, el("strong", {text: folderLabel(p.folder)}),
        el("span", {class: "muted small path", text: p.folder}), el("span", {class: "muted small", text: plural(p.count, "file")}),
        chip ? el("span", {class: "badge " + chip.cls, icon: BADGE_ICONS[chip.cls], text: chip.text}) : null);
      const pinned = p.action === "link" && p.pinned_from
        ? el("div", {class: "muted small", text: "Its files in " + tail(p.pinned_from) + " stay matched"}) : null;
      const cvErr = c.cv && c.cv.error ? el("div", {class: "small st-failed", text: c.cv.error}) : null;
      const acts = el("div", {class: "acts"});
      if (p.action !== "add" || !(c.cv && c.cv.error)) {
        if (p.action === "add" && c.chosen) {
          const fmt = el("select", {"aria-label": "Format"}, ...Object.entries(FORMATS).map(([k, t]) => el("option", {value: k, text: t})));
          fmt.value = c.fmt;
          fmt.addEventListener("change", () => { c.fmt = fmt.value; });
          acts.append(fmt);
        }
        const go = el("button", {type: "button", class: "primary", icon: "link", text: actionLabel(p),
          disabled: c.busy || (p.action === "add" ? !c.chosen : (p.action === "files" && !p.pairs.some(x => x.issue_id)))});
        go.addEventListener("click", () => apply(c));
        c.primary = go;
        acts.append(go);
        if (c.busy) acts.append(el("span", {class: "muted small", text: "Working…"}));
      }
      acts.append(el("button", {icon: "link", type: "button", text: "Different series…", "aria-expanded": c.open ? "true" : "false",
                                onclick: () => { c.open = !c.open; setCurrent(c); draw(c); if (c.open && c.box) c.box.focus(); }}),
                  el("button", {icon: "skip", type: "button", text: "Skip", onclick: () => skip(c)}));
      n.className = "fcard" + (c === cur ? " current" : "");
      const clash = p.action !== "add" && yearClash(p), vclash = p.action === "add" && c.chosen && volumeYearClash(p, c.chosen);
      const warn = clash ? el("div", {class: "small st-failed", text: "This folder says " + clash.folder + "; " + label(p.suggestion) +
        " started in " + clash.series + "."})
        : vclash ? el("div", {class: "small st-failed", text: "This folder says " + vclash.folder + "; ComicVine's " + c.chosen.name +
        " started in " + vclash.volume + "."}) : null;
      const note = c.note ? el("div", {class: "muted small", text: c.note}) : null;
      const picker = p.action === "add" && c.cv ? cvPicker(c) : null;
      n.replaceChildren(...[head, suggestion(c), warn, note, pinned, cvErr, previewTable(c), picker, acts, c.open ? seriesPanel(c) : null,
                            c.msg ? el("div", {class: "small", text: c.msg}) : null].filter(Boolean));
      if (focused != null && c.box) { c.box.value = focused; c.box.focus(); }
      if (cvFocused && c.cvBox) c.cvBox.focus();
    }

    for (const c of cards) {
      c.node.addEventListener("click", (e) => { if (!c.done && cur !== c && !e.target.closest("a, button, input, select")) setCurrent(c); });
      draw(c);
    }
    list.append(...cards.map(c => c.node));
    show(drops, top, list);
    setCurrent(cards[0]);
    const onKey = (e) => {
      const a = keyAction(e);
      if (gone || !a || !cur) return;
      if (a === "apply" && e.target && e.target.closest && e.target.closest("button, a, summary")) return;  // Enter on a button clicks it
      e.preventDefault();
      if (a === "next") move(1);
      else if (a === "prev") move(-1);
      else if (a === "skip") skip(cur);
      else if (a === "apply") { if (cur.primary && !cur.primary.disabled) cur.primary.click(); }
      else if (a === "search" && !cur.done) { cur.open = true; draw(cur); if (cur.box) cur.box.focus(); }
    };
    document.addEventListener("keydown", onKey);
    const timers = off;  // the import panel's polling
    off = () => { document.removeEventListener("keydown", onKey); if (timers) timers(); };
  }

  /* ---------- import: the background guesser, Import all sure, recent imports, Import from... ---------- */
  function wantMissing() { return store.get("mad.import.want", "0") === "1"; }

  function importPanel(plans) {
    const status = el("div", {class: "muted small"});
    const recent = el("div", {});
    const n = sureCount(plans);
    const want = el("input", {type: "checkbox", checked: wantMissing(),
      onchange: () => store.set("mad.import.want", want.checked ? "1" : "0")});
    const sureBtn = el("button", {type: "button", class: "primary", icon: "import", text: "Import all sure (" + n + ")", disabled: !n,
      onclick: async () => {
        sureBtn.disabled = true;
        try {
          const r = await api("/api/import/sure", {want_missing: wantMissing()});
          notice(r.imported ? "Imported " + r.imported + " folder" + (r.imported === 1 ? "" : "s") + (r.errors.length ? "; " + r.errors.length + " failed" : "")
                            : (r.errors[0] || "Nothing to import"));
          reload();
        } catch (e) { notice(e.message); sureBtn.disabled = false; }
      }});
    let polls = 0, timer = 0;
    async function refresh() {
      let s;
      try { s = await api("/api/import"); } catch (e) { status.textContent = e.message; return; }
      if (gone) return;
      const bits = [];
      if (s.no_key) bits.push("Add a ComicVine key (Settings → Library) to look folders up");
      else if (s.busy) bits.push("ComicVine is busy; looking up again in a few minutes");
      else if (s.checking || s.queue) bits.push("Looking up " + (s.queue + (s.checking ? 1 : 0)) + " folder" + (s.queue + (s.checking ? 1 : 0) === 1 ? "" : "s") + " on ComicVine…");
      bits.push(s.auto ? "Sure matches are added by themselves (Settings → Library)" : "Sure matches wait for you (Settings → Library)");
      status.textContent = bits.join(" · ");
      const live = s.recent.filter(b => !b.undone_at).slice(0, 5);
      recent.replaceChildren(...live.map(b => {
        const row = el("div", {class: "frow small"}, el("span", {text: b.title + " "}), agoEl(b.at, "muted small"));
        const undo = el("button", {icon: "undo", type: "button", text: "Undo", onclick: async () => {
          undo.disabled = true;
          try {
            const r = await api("/api/journal/" + encodeURIComponent(b.id) + "/undo", {});
            row.replaceChildren(el("span", {class: "st-finished", text: "Undone: " + b.title}),
              ...r.problems.map(p => el("div", {class: "st-failed", text: p})));
          } catch (e) { notice(e.message); undo.disabled = false; }
        }});
        row.append(undo);
        return row;
      }));
      if ((s.queue || s.checking) && polls++ < 120) timer = setTimeout(refresh, 5000);
    }
    refresh();
    const prev = off;
    off = () => { clearTimeout(timer); if (prev) prev(); };
    return el("div", {class: "pad import-panel"},
      el("div", {class: "acts"}, sureBtn, el("label", {class: "small"}, want, " Want missing issues"), status),
      recent, importFrom());
  }

  function reload() { if (off) off(); off = null; unmatched().catch(fail); }

  function importFrom() {
    const box = el("input", {type: "text", placeholder: "Another folder, e.g. D:\\Old comics", "aria-label": "Folder to import from",
                             value: store.get("mad.import.from", "")});
    const out = el("div", {});
    let timer = 0, polls = 0;
    const look = el("button", {icon: "search", type: "button", text: "Look through", onclick: async () => {
      const path = box.value.trim();
      if (!path) return;
      store.set("mad.import.from", path);
      look.disabled = true; polls = 0;
      try { drawScan(await api("/api/import/scan", {path})); }
      catch (e) { out.replaceChildren(el("div", {class: "small st-failed", text: e.message})); }
      look.disabled = false;
    }});
    box.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); look.click(); } });
    function drawScan(r) {
      clearTimeout(timer);
      if (gone) return;
      if (!r.folders.length) { out.replaceChildren(el("div", {class: "muted small", text: "No comics in " + r.root})); return; }
      out.replaceChildren(el("div", {class: "muted small", text: r.folders.length + " folder" + (r.folders.length === 1 ? "" : "s") + " in " + r.root +
        (r.queue ? " · looking them up on ComicVine…" : "")}), ...r.folders.map(f => scanRow(f)));
      const pending = r.queue || r.folders.some(f => !f.guess);
      if (pending && polls++ < 60) timer = setTimeout(async () => {
        try { drawScan(await api("/api/import/scan?path=" + encodeURIComponent(r.root))); } catch (e) { /* keep what's shown */ }
      }, 4000);
    }
    function scanRow(f) {
      const g = f.guess, chip = guessChip(g);
      const row = el("div", {class: "fcard"});
      const head = el("div", {class: "group-head"}, el("strong", {text: baseName(f.folder)}),
        el("span", {class: "muted small path", text: f.folder}), el("span", {class: "muted small", text: f.count + " file" + (f.count === 1 ? "" : "s")}),
        chip ? el("span", {class: "badge " + chip.cls, icon: BADGE_ICONS[chip.cls], text: chip.text}) : el("span", {class: "muted small", text: "looking up…"}));
      const names = el("div", {class: "muted small path", text: f.names.join(" · ")});
      if (f.copied) {
        row.append(head, names, copiedLine(f.copied));
        return row;
      }
      const cands = (g && g.candidates) || [];
      if (!cands.length) {
        row.append(head, names);
        return row;
      }
      const sel = el("select", {"aria-label": "ComicVine volume"},
        ...cands.map(v => el("option", {value: v.volume_id, text: candidateLabel(v) + (v.volume_id === g.best ? " · likeliest" : "")})));
      sel.value = g.best || cands[0].volume_id;
      const msg = el("div", {class: "small"});
      const go = el("button", {icon: "library", type: "button", class: "primary", text: "Copy into the library", onclick: async () => {
        go.disabled = true; msg.textContent = "Copying…";
        try {
          const r = await api("/api/import/copy", {folder: f.folder, volume_id: sel.value, want_missing: wantMissing()});
          msg.replaceChildren(copiedLine({batch: r.batch, complete: !r.skipped.length}, r.message),
            ...r.skipped.map(x => el("div", {class: "st-failed", text: x})));
          sel.disabled = true;
        } catch (e) { msg.textContent = e.message; go.disabled = false; }
      }});
      row.append(head, names, el("div", {class: "acts"}, sel, go), msg);
      return row;
    }
    function copiedLine(c, text) {
      const line = el("div", {class: "small st-finished", text: (text || "Copied into the library") + " "},
        el("a", {href: href("history"), text: "Undo in Filing history"}));
      if (!c.complete) return line;
      const bin = el("button", {icon: "remove", type: "button", text: "Send originals to Recycle Bin", onclick: async () => {
        bin.disabled = true;
        try { const r = await api("/api/import/originals", {batch: c.batch}); bin.replaceWith(el("span", {class: "small", text: r.recycled + " originals sent to the Recycle Bin"})); }
        catch (e) { notice(e.message); bin.disabled = false; }
      }});
      line.append(" ", bin);
      return line;
    }
    const prev = off;
    off = () => { clearTimeout(timer); if (prev) prev(); };
    return el("details", {class: "import-from"}, el("summary", {text: "Import from another folder…"}),
      el("div", {class: "acts"}, box, look), out);
  }

  /* ---------- duplicates ---------- */
  async function duplicates() {
    const issues = (await api("/api/library/duplicates")).issues;
    note.textContent = "· " + issues.length + " issues or variant covers with more than one copy. " +
      "Keep this sends the other copies to the Recycle Bin (undo it in Filing history). " +
      "Identical copies are removed by themselves after each scan (Settings → Library).";
    const keepBtn = (f, box) => el("button", {icon: "check", type: "button", text: "Keep this", onclick: async (ev) => {
      ev.target.disabled = true;
      try {
        const r = await api("/api/duplicates/keep", {key: f.key});
        box.replaceChildren(el("div", {class: "small st-finished", text: "Kept " + baseName(f.path) + "; " + r.recycled +
          " other cop" + (r.recycled === 1 ? "y" : "ies") + " sent to the Recycle Bin"}),
          ...r.problems.map(p => el("div", {class: "small st-failed", text: p})));
      } catch (e) { notice(e.message); ev.target.disabled = false; }
    }});
    const said = el("span", {class: "small"});
    const sweep = el("button", {icon: "sweep", type: "button", text: "Remove identical copies", title: "Copies that are byte for byte the same file: the best-named stays", onclick: async () => {
      sweep.disabled = true;
      said.textContent = " Comparing files…";
      try {
        const r = await api("/api/duplicates/identical", {});
        said.replaceChildren(el("span", {text: " " + (r.recycled ? "Sent " + r.recycled + " identical cop" + (r.recycled === 1 ? "y" : "ies") + " to the Recycle Bin. " : "No identical copies. ")}),
          r.batch ? el("a", {href: href("history"), text: "Undo in Filing history"}) : "", ...r.problems.map(p => el("div", {class: "st-failed", text: p})));
        if (r.recycled) setTimeout(() => location.reload(), 1500);
      } catch (e) { said.textContent = " " + e.message; sweep.disabled = false; }
    }});
    note.append(" ", sweep, said);
    if (!issues.length) return show(el("div", {class: "empty", text: "No issue has two copies."}));
    const fileBox = (i, f, box) => el("div", {class: "dup-file" + (f.path === i.best ? " keep" : "")},
      f.path === i.best ? el("div", {class: "badge digital", icon: "check", text: "would keep"}) : null,
      el("div", {class: "path small", text: baseName(f.path)}),
      el("div", {class: "muted small", text: [f.kind, f.height ? f.height + " px" : "", f.grp, size(f.size), "score " + f.score].filter(Boolean).join(" · ")}),
      f.tags && f.tags.length ? el("div", {class: "muted small", text: f.tags.join(", ")}) : null,
      el("div", {class: "acts"}, openBtn(f.path), keepBtn(f, box)));
    const issueBox = (i) => {
      const box = el("div", {class: "dup-files"});
      box.append(...i.files.map(f => fileBox(i, f, box)));
      return el("div", {class: "dup"}, el("div", {class: "small", text: num(i) + (i.variant ? " · variant cover: " + i.variant : "")}), box);
    };
    show(...groupBySeries(issues).map(g => el("div", {class: "group"},
      el("div", {class: "group-head"}, seriesLink(g.comic_id, g.series)), ...g.items.map(issueBox))));
  }

  /* ---------- variants ---------- */
  async function variants() {
    const [files, shelf] = await Promise.all([api("/api/library/variants").then(r => r.files),
                                              api("/api/shelf").then(r => r.series)]);
    const inVariants = (p) => isVariantFolder(baseName(folderOf(p)));
    const moveBtn = (v) => inVariants(v.path) ? null : el("button", {icon: "variant", type: "button", text: "Move to Variants", onclick: async (ev) => {
      ev.target.disabled = true;
      try { const r = await api("/api/variants/move", {key: v.key}); ev.target.replaceWith(el("span", {class: "small st-finished", text: "moved to " + folderOf(r.path)})); }
      catch (e) { notice(e.message); ev.target.disabled = false; }
    }});
    const names = new Map(shelf.map(s => [s.comic_id, s.name + (s.year ? " (" + s.year + ")" : "")]));
    note.textContent = "· " + files.length + " variant cover files, kept apart from the issues they belong to";
    const inside = el("div", {class: "group"}, el("div", {class: "group-head"}, el("strong", {text: "Extra covers"}),
      el("span", {class: "muted small", text: " · comics that hold more than one cover "}),
      el("a", {icon: "extra", class: "button", href: href("extra-covers"), text: "Review them"})),
      el("div", {class: "group-head"}, el("strong", {text: "Connecting covers"}),
        el("span", {class: "muted small", text: " · variants that join edge to edge into one picture "}),
        el("a", {icon: "connecting", class: "button", href: href("connecting"), text: "See the pictures"})));
    const collect = el("div", {}, inside, collectPanel());
    if (!files.length) return show(collect, el("div", {class: "empty", text: "No variant covers found in the library."}));
    const rows = files.map(f => ({...f, series: names.get(f.comic_id)}));
    show(collect, ...groupBySeries(rows).map(g => el("div", {class: "group"},
      el("div", {class: "group-head"}, seriesLink(g.comic_id, g.series)),
      el("table", {}, el("tbody", {}, ...g.items.map(v => el("tr", {},
        el("td", {text: "#" + (v.number || "?")}), el("td", {text: v.label || "Variant"}),
        el("td", {class: "muted small path", text: baseName(v.path)}), el("td", {class: "n"}, openBtn(v.path), moveBtn(v)))))))));
  }

  /* ---------- collect variants from outside their series ---------- */
  function collectPanel() {
    const out = el("div", {class: "pad"});
    const preview = el("button", {icon: "search", type: "button", text: "Look for variants", onclick: async () => {
      preview.disabled = true;
      out.replaceChildren(el("div", {class: "muted small", text: "Looking through the collect folders… (Settings → Library)"}));
      try { drawFound(await api("/api/variants/collect")); }
      catch (e) { out.replaceChildren(el("div", {class: "err small", text: e.message})); }
      preview.disabled = false;
    }});
    function drawFound(r) {
      const ticks = r.matched.map(() => el("input", {type: "checkbox", checked: true}));
      const all = el("input", {type: "checkbox", checked: true, "aria-label": "Tick all"});
      all.addEventListener("change", () => ticks.forEach(t => { t.checked = all.checked; }));
      const said = el("div", {class: "small"});
      const go = el("button", {icon: "variant", type: "button", class: "primary", text: "Move ticked", onclick: async () => {
        const keys = r.matched.filter((_, n) => ticks[n].checked).map(m => m.key);
        if (!keys.length) return;
        go.disabled = true;
        try {
          const done = await api("/api/variants/collect", {keys});
          said.replaceChildren(el("span", {text: "Moved " + done.moved + (done.recycled ? ", " + done.recycled + " already there (sent to the Recycle Bin)" : "") +
            (done.skipped.length ? ", " + done.skipped.length + " skipped: " + done.skipped.map(s => baseName(s.path) + " (" + s.reason + ")").join("; ") : "") + ". "}),
            done.batch ? el("a", {href: href("history"), text: "Undo in Filing history"}) : "");
        } catch (e) { said.textContent = e.message; go.disabled = false; }
      }});
      out.replaceChildren(...[el("div", {class: "small", text: collectSummary(r)}),
        r.matched.length ? el("table", {}, el("thead", {}, el("tr", {}, el("th", {}, all), el("th", {text: "File"}), el("th", {text: "Issue"}), el("th", {text: "Moves to"}))),
          el("tbody", {}, ...r.matched.map((m, n) => el("tr", {},
            el("td", {}, ticks[n]), el("td", {class: "small path", text: baseName(m.path)}),
            el("td", {}, seriesLink(m.comic_id, m.series), el("span", {text: " #" + (m.number || "?")})),
            el("td", {class: "muted small path", text: folderOf(m.target)}))))) : null,
        r.matched.length ? el("div", {class: "acts"}, go) : null, said,
        r.unmatched.length ? el("details", {}, el("summary", {class: "small", text: r.unmatched.length + " left where they are"}),
          el("table", {}, el("tbody", {}, ...r.unmatched.map(u => el("tr", {},
            el("td", {class: "small path", text: u.path}), el("td", {class: "muted small", text: u.reason}),
            el("td", {}, addSeriesLink(u.reason))))))) : null].filter(Boolean));
    }
    return el("div", {class: "group"}, el("div", {class: "group-head"}, el("strong", {text: "Collect variants"}),
      el("span", {class: "muted small", text: " · variant covers outside their series, moved into its Variants folder (undoable)"}), " ", preview), out);
  }

  /* ---------- rename files ---------- */
  async function rename(done) {
    const items = (await api("/api/rename" + (params.comic_id ? "?comic_id=" + encodeURIComponent(params.comic_id) : ""))).items;
    note.textContent = "· " + (params.comic_id ? "this series" : "the whole library") + ": files whose name differs from the naming template. They stay in their folders.";
    if (!items.length) return show(done, el("div", {class: "empty", text: "Every file already has its template name."}));
    const ticks = items.map(() => el("input", {type: "checkbox", checked: true}));
    const all = el("input", {type: "checkbox", checked: true, "aria-label": "Tick all"});
    all.addEventListener("change", () => ticks.forEach(t => { t.checked = all.checked; }));
    const out = el("div", {class: "small pad"});
    const go = el("button", {icon: "check", type: "button", class: "primary", text: "Apply ticked", onclick: async () => {
      const keys = items.filter((_, n) => ticks[n].checked).map(i => i.key);
      if (!keys.length) return;
      go.disabled = true;
      try {
        const r = await api("/api/rename", {keys});
        out.replaceChildren(el("div", {class: "st-finished", text: "Renamed " + r.renamed + " file" + (r.renamed === 1 ? "" : "s") + (r.batch ? " — undo it in Filing history" : "")}),
          ...r.problems.map(p => el("div", {class: "st-failed", text: p})));
        rename(out).catch(fail);
      } catch (e) { out.textContent = e.message; go.disabled = false; }
    }});
    show(done, el("div", {class: "acts-inline pad"}, el("label", {class: "small"}, all, " all"), go,
           el("span", {class: "muted small", text: items.length + " to rename"})), out,
      el("table", {}, el("tbody", {}, ...items.map((i, n) => el("tr", {},
        el("td", {}, ticks[n]),
        el("td", {class: "small path", text: baseName(i.path)}), el("td", {class: "muted", text: "→"}),
        el("td", {class: "small path", text: i.new_name}), el("td", {class: "muted small path", text: folderOf(i.path)}))))));
  }

  /* ---------- filing history ---------- */
  async function history() {
    const batches = (await api("/api/journal")).batches;
    note.textContent = "· every folder made, file moved, file sent to the Recycle Bin and catalogue edit, newest first";
    if (!batches.length) return show(el("div", {class: "empty", text: "Nothing filed, renamed, moved or edited yet."}));
    show(...batches.map(b => {
      const msg = el("div", {class: "small"});
      const undo = b.undone_at ? null : el("button", {icon: "undo", type: "button", class: "right", text: "Undo", onclick: async () => {
        undo.disabled = true;
        try {
          const lines = undoLines((await api("/api/journal/" + encodeURIComponent(b.id) + "/undo", {})).problems);
          msg.replaceChildren(...lines.map((t, n) => el("div", {class: n ? "st-failed" : "st-finished", text: t})));
          box.open = true;  // so what's left to do by hand shows
          head.querySelector(".desc").textContent = describeBatch({...b, undone_at: Date.now() / 1000});
          undo.remove();
        } catch (e) { msg.textContent = e.message; undo.disabled = false; }
      }});
      const head = el("div", {class: "group-head"}, el("strong", {class: "desc", text: describeBatch(b)}), agoEl(b.at, "muted small"), undo);
      const box = el("details", {class: "group"}, el("summary", {}, head), msg,
        ...b.entries.map(e => el("div", {class: "frow small"}, el("span", {class: "muted", text: opLabel(e.op)}),
          el("span", {class: e.op === "edit" ? null : "path",
                      text: e.op === "edit" ? describeEdit(e.change) : entryText(e)}))));
      return box;
    }));
  }
}
