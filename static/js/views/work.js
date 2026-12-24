// The work pages: Dead ends, Unmatched files, Duplicates, Variants, Rename files, Convert & tag and Filing history.
import {el, api, notice, agoEl} from "../core.js";
import {describeBatch, undoLines, estimateText, opLabel} from "../filing.js";
import {describeEdit} from "../editing.js";
import {href} from "../route.js";
import {size, day} from "../format.js";
import {groupByFolder, groupBySeries, baseName, folderOf} from "../work.js";
import {openAddSeries} from "../addseries.js";

let forms = 0;
// the series a folder is for: "Doom Patrol" for ...\Doom Patrol\V1964, with a trailing "(1964)" dropped
const seriesName = (folder) => {
  const name = /^v\d{4}$/i.test(baseName(folder)) ? baseName(folderOf(folder)) : baseName(folder);
  return name.replace(/\s*\(\d{4}\)\s*$/, "");
};
const TITLES = {"dead-ends": "Dead ends", unmatched: "Unmatched files", duplicates: "Duplicates", variants: "Variants",
                rename: "Rename files", convert: "Convert & tag", history: "Filing history"};
// the switchover position: the library tools that move files need 2 or 3
const position = () => api("/api/settings").then(s => s.switchover).catch(() => 1);
const NEEDS_2 = "Needs switchover position 2 or 3 (Settings → Switchover): while Mylar files, it owns the library.";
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
  ({"dead-ends": deadEnds, unmatched, duplicates, variants, rename, convert, history})[view]().catch(fail);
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
    const [issues, pos] = await Promise.all([api("/api/library/duplicates").then(r => r.issues), position()]);
    note.textContent = "· " + issues.length + " issues with more than one copy. " + (pos >= 2
      ? "Keep this sends the issue's other copies to the Recycle Bin (undo it in Filing history)."
      : "Report only — nothing is deleted while Mylar files.");
    const keepBtn = (f, box) => pos < 2 ? null : el("button", {type: "button", text: "Keep this", onclick: async (ev) => {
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
    const [files, shelf, pos] = await Promise.all([api("/api/library/variants").then(r => r.files),
                                                   api("/api/shelf").then(r => r.series), position()]);
    const inVariants = (p) => baseName(folderOf(p)).toLowerCase() === "variants";
    const moveBtn = (v) => pos < 2 || inVariants(v.path) ? null : el("button", {type: "button", text: "Move to Variants", onclick: async (ev) => {
      ev.target.disabled = true;
      try { const r = await api("/api/variants/move", {key: v.key}); ev.target.replaceWith(el("span", {class: "small st-finished", text: "moved to " + folderOf(r.path)})); }
      catch (e) { notice(e.message); ev.target.disabled = false; }
    }});
    const names = new Map(shelf.map(s => [s.comic_id, s.name + (s.year ? " (" + s.year + ")" : "")]));
    note.textContent = "· " + files.length + " variant cover files, kept apart from the issues they belong to";
    if (!files.length) return show(el("div", {class: "empty", text: "No variant covers found in the library."}));
    const rows = files.map(f => ({...f, series: names.get(f.comic_id), annual: false}));
    show(...groupBySeries(rows).map(g => el("div", {class: "group"},
      el("div", {class: "group-head"}, seriesLink(g.comic_id, g.series)),
      el("table", {}, el("tbody", {}, ...g.items.map(v => el("tr", {},
        el("td", {text: "#" + (v.number || "?")}), el("td", {text: v.label || "Variant"}),
        el("td", {class: "muted small path", text: baseName(v.path)}), el("td", {class: "n"}, openBtn(v.path), moveBtn(v)))))))));
  }

  /* ---------- rename files ---------- */
  async function rename(done) {
    if (await position() < 2) return show(el("div", {class: "empty", text: NEEDS_2}));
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
  /* ---------- convert & tag ---------- */
  async function convert() {
    if (await position() < 3) {
      note.textContent = "";
      return show(el("div", {class: "empty", text: "Needs switchover position 3 (Settings → Switchover)."}));
    }
    const s = await api("/api/tools");
    note.textContent = `· CBRs made into CBZs and CBZs given a full ComicInfo.xml, a batch at a time; every batch can be undone from Filing history. Converted originals are kept ${s.keep_days} days in .bagboard-originals in each library folder.`;
    const msg = el("div", {class: "small"});
    const start = async (kind, comicId, btn) => {
      btn.disabled = true;
      try {
        const r = await api("/api/tools/" + kind, {comic_id: comicId, limit: 50});
        msg.textContent = r.started ? "Started." : "Another run is going: wait for it to finish.";
      } catch (e) { msg.textContent = e.message; }
      setTimeout(() => { if (!gone) convert().catch(fail); }, 1500);
    };
    const table = (kind, rows, verb, empty) => {
      if (!rows.length) return el("div", {class: "muted small", text: empty});
      const total = rows.reduce((n, r) => n + r.count, 0);
      const all = el("button", {type: "button", text: `${verb} next 50 of ${total}`});
      all.onclick = () => start(kind, null, all);
      return el("div", {},
        el("div", {class: "acts"}, all),
        ...rows.map(r => {
          const b = el("button", {type: "button", class: "right", text: r.count > 50 ? `${verb} 50` : verb});
          b.onclick = () => start(kind, r.comic_id, b);
          return el("div", {class: "frow small"}, seriesLink(r.comic_id, r.series),
                    el("span", {class: "muted", text: `${r.count} file${r.count === 1 ? "" : "s"}`}), b);
        }));
    };
    const run = s.running;
    const state = run ? el("div", {class: "st-downloading small", text: `${run.kind === "convert" ? "Converting" : "Tagging"}: ${run.done} of ${run.total}…`})
      : s.last ? el("div", {class: s.last.problems.length && !s.last.done ? "st-failed small" : "st-finished small",
                            text: `Last run: ${s.last.done} done${s.last.stopped ? "; stopped: " + s.last.stopped : ""}${s.last.problems.length ? "; " + s.last.problems.length + " skipped" : ""}`},
                    ...s.last.problems.slice(0, 20).map(p => el("div", {class: "muted", text: p})))
      : null;
    show(state, msg,
      el("h3", {text: "CBR files to convert"}),
      table("convert", s.convert, "Convert", "No CBR files in the library."),
      el("h3", {text: "CBZ files without a full ComicInfo.xml"}),
      s.surveying ? el("div", {class: "st-downloading small", text: "Checking which CBZ files already have a full ComicInfo.xml… (the list grows as it goes)"}) : null,
      el("div", {class: "muted small", text: `Tagging them all takes ${estimateText(s.estimate_hours)} at the ComicVine allowance it can use.`}),
      table("tag", s.tag, "Tag", "Every CBZ has a ComicInfo.xml from Bag & Board."));
    if (run || s.surveying) setTimeout(() => { if (!gone) convert().catch(fail); }, 3000);
  }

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
