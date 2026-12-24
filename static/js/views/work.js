// The work pages: Dead ends, Unmatched files, Duplicates, Variants, Rename files and Filing history.
import {el, api, notice, agoEl} from "../core.js";
import {describeBatch, undoLines, opLabel} from "../filing.js";
import {describeEdit} from "../editing.js";
import {href} from "../route.js";
import {size, day} from "../format.js";
import {groupByFolder, groupBySeries, baseName, folderOf, isVariantFolder, collectSummary} from "../work.js";
import {openAddSeries} from "../addseries.js";

let forms = 0;
// the series a folder is for: "Doom Patrol" for ...\Doom Patrol\V1964, with a trailing "(1964)" dropped
const seriesName = (folder) => {
  const name = /^v\d{4}$/i.test(baseName(folder)) ? baseName(folderOf(folder)) : baseName(folder);
  return name.replace(/\s*\(\d{4}\)\s*$/, "");
};
const TITLES = {"dead-ends": "Dead ends", unmatched: "Unmatched files", duplicates: "Duplicates", variants: "Variants",
                rename: "Rename files", history: "Filing history"};
const num = (i) => (i.annual ? "Annual #" : "#") + i.number;
const open = async (path) => { try { await api("/api/open", {path}); } catch (e) { notice(e.message); } };
const openBtn = (path) => el("button", {type: "button", text: "Open", onclick: () => open(path)});
const seriesLink = (cid, name) => el("a", {href: href("series", {id: cid}), text: name || "(series " + cid + ")"});

export function render(root, params) {
  const view = params.view;
  const note = el("span", {class: "muted small"});
  const body = el("div", {class: "work"}, el("div", {class: "empty", text: "Loading…"}));
  root.append(el("section", {class: "panel"}, el("div", {class: "bar"}, el("strong", {text: TITLES[view]}), note), body));
  let gone = false;
  const show = (...kids) => { if (!gone) body.replaceChildren(...kids.filter(Boolean)); };
  const fail = (e) => show(el("div", {class: "empty", text: e.message}));
  ({"dead-ends": deadEnds, unmatched, duplicates, variants, rename, history})[view]().catch(fail);
  return () => { gone = true; };

  /* ---------- dead ends ---------- */
  async function deadEnds() {
    const rows = (await api("/api/dead-ends")).issues;
    note.textContent = "· issues whose last two searches found nothing: series searches skip them until the retry date";
    if (!rows.length) return show(el("div", {class: "empty", text: "No dead ends."}));
    show(...groupBySeries(rows).map(g => el("div", {class: "group"},
      el("div", {class: "group-head"}, seriesLink(g.comic_id, g.series),
        el("span", {class: "muted small", text: g.items.length + " dead end" + (g.items.length === 1 ? "" : "s")}),
        el("a", {class: "button right", href: href("wanted", {series: g.comic_id, issues: g.items.map(i => i.issue_id).join(",")}),
                 text: "Search all now"})),
      el("table", {}, el("tbody", {}, ...g.items.map(i => el("tr", {},
        el("td", {text: num(i)}), el("td", {class: "muted", text: i.year || ""}),
        el("td", {class: "muted small", text: "searched " + i.searched + " times"}),
        el("td", {class: "muted small", text: "retry from " + day(i.retry_after)}),
        el("td", {class: "n"}, el("a", {class: "button", href: href("wanted", {series: i.comic_id, issues: i.issue_id}), text: "Search now"})))))))));
  }

  /* ---------- unmatched ---------- */
  async function unmatched() {
    const files = (await api("/api/library/unmatched")).files;
    let shelf = null;
    const groups = groupByFolder(files);
    note.textContent = "· " + files.length + " files in " + groups.length + " folders the index couldn't match to an issue";
    if (!files.length) return show(el("div", {class: "empty", text: "Every file is matched."}));
    async function seriesList() {
      if (!shelf) shelf = (await api("/api/shelf")).series;
      return shelf;
    }
    function matchForm(f, row) {
      const lid = "mad-series-" + (++forms);
      const pick = el("input", {type: "search", placeholder: "Series", "aria-label": "Series", list: lid});
      const list = el("datalist", {id: lid});
      const issue = el("select", {"aria-label": "Issue", disabled: true}, el("option", {text: "Pick a series first"}));
      const go = el("button", {type: "button", class: "primary", text: "Match", disabled: true});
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
          await api("/api/library/assign", {path: f.path, comic_id: chosen.comic_id, issue_id: iid, annual: a === "1"});
          row.replaceWith(el("div", {class: "frow st-finished small", text: baseName(f.path) + " → " + chosen.name + " " + issue.selectedOptions[0].text.split(" · ")[0]}));
        } catch (e) { msg.textContent = e.message; go.disabled = false; }
      });
      return el("div", {class: "match"}, pick, list, issue, go, msg);
    }
    show(...groups.map(g => {
      const head = el("div", {class: "group-head"}, el("strong", {text: g.name || g.folder}),
        el("span", {class: "muted small path", text: g.folder}),
        el("span", {class: "muted small", text: g.files.length + " file" + (g.files.length === 1 ? "" : "s") + " · " + g.reasons.join("; ")}));
      if (g.reasons.includes("folder isn't a series")) {
        head.append(el("button", {type: "button", class: "right", text: "Add series", title: "Search ComicVine for this folder's series",
                                  onclick: () => openAddSeries(seriesName(g.folder))}));
      }
      const box = el("details", {class: "group"}, el("summary", {}, head));
      box.addEventListener("toggle", () => {
        if (!box.open || box.dataset.drawn) return;
        box.dataset.drawn = "1";
        for (const f of g.files) {
          const row = el("div", {class: "frow"});
          const btn = el("button", {type: "button", text: "Match to…", onclick: () => { btn.replaceWith(matchForm(f, row)); }});
          row.append(el("span", {text: baseName(f.path)}), el("span", {class: "muted small", text: size(f.size) + (g.reasons.length > 1 ? " · " + f.reason : "")}), openBtn(f.path), btn);
          box.append(row);
        }
      });
      return box;
    }));
  }

  /* ---------- duplicates ---------- */
  async function duplicates() {
    const issues = (await api("/api/library/duplicates")).issues;
    note.textContent = "· " + issues.length + " issues with more than one copy. " +
      "Keep this sends the issue's other copies to the Recycle Bin (undo it in Filing history).";
    const keepBtn = (f, box) => el("button", {type: "button", text: "Keep this", onclick: async (ev) => {
      ev.target.disabled = true;
      try {
        const r = await api("/api/duplicates/keep", {key: f.key});
        box.replaceChildren(el("div", {class: "small st-finished", text: "Kept " + baseName(f.path) + "; " + r.recycled +
          " other cop" + (r.recycled === 1 ? "y" : "ies") + " sent to the Recycle Bin"}),
          ...r.problems.map(p => el("div", {class: "small st-failed", text: p})));
      } catch (e) { notice(e.message); ev.target.disabled = false; }
    }});
    if (!issues.length) return show(el("div", {class: "empty", text: "No issue has two copies."}));
    const fileBox = (i, f, box) => el("div", {class: "dup-file" + (f.path === i.best ? " keep" : "")},
      f.path === i.best ? el("div", {class: "badge digital", text: "would keep"}) : null,
      el("div", {class: "path small", text: baseName(f.path)}),
      el("div", {class: "muted small", text: [f.kind, f.height ? f.height + " px" : "", f.grp, size(f.size), "score " + f.score].filter(Boolean).join(" · ")}),
      f.tags && f.tags.length ? el("div", {class: "muted small", text: f.tags.join(", ")}) : null,
      el("div", {class: "acts"}, openBtn(f.path), keepBtn(f, box)));
    const issueBox = (i) => {
      const box = el("div", {class: "dup-files"});
      box.append(...i.files.map(f => fileBox(i, f, box)));
      return el("div", {class: "dup"}, el("div", {class: "small", text: num(i)}), box);
    };
    show(...groupBySeries(issues).map(g => el("div", {class: "group"},
      el("div", {class: "group-head"}, seriesLink(g.comic_id, g.series)), ...g.items.map(issueBox))));
  }

  /* ---------- variants ---------- */
  async function variants() {
    const [files, shelf] = await Promise.all([api("/api/library/variants").then(r => r.files),
                                              api("/api/shelf").then(r => r.series)]);
    const inVariants = (p) => isVariantFolder(baseName(folderOf(p)));
    const moveBtn = (v) => inVariants(v.path) ? null : el("button", {type: "button", text: "Move to Variants", onclick: async (ev) => {
      ev.target.disabled = true;
      try { const r = await api("/api/variants/move", {key: v.key}); ev.target.replaceWith(el("span", {class: "small st-finished", text: "moved to " + folderOf(r.path)})); }
      catch (e) { notice(e.message); ev.target.disabled = false; }
    }});
    const names = new Map(shelf.map(s => [s.comic_id, s.name + (s.year ? " (" + s.year + ")" : "")]));
    note.textContent = "· " + files.length + " variant cover files, kept apart from the issues they belong to";
    const collect = collectPanel();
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
    const preview = el("button", {type: "button", text: "Look for variants", onclick: async () => {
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
      const go = el("button", {type: "button", class: "primary", text: "Move ticked", onclick: async () => {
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
            el("td", {class: "small path", text: u.path}), el("td", {class: "muted small", text: u.reason})))))) : null].filter(Boolean));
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
    const go = el("button", {type: "button", class: "primary", text: "Apply ticked", onclick: async () => {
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
      const undo = b.undone_at ? null : el("button", {type: "button", class: "right", text: "Undo", onclick: async () => {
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
                      text: e.op === "edit" ? describeEdit(e.change) : e.op === "move" ? e.src + "  →  " + e.dst : e.src}))));
      return box;
    }));
  }
}
