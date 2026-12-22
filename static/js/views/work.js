// The work pages: Dead ends, Unmatched files, Duplicates and Variants.
import {el, api, notice} from "../core.js";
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
const TITLES = {"dead-ends": "Dead ends", unmatched: "Unmatched files", duplicates: "Duplicates", variants: "Variants"};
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
  ({"dead-ends": deadEnds, unmatched, duplicates, variants})[view]().catch(fail);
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
    note.textContent = "· " + issues.length + " issues with more than one copy. Report only — nothing is deleted while Mylar runs alongside.";
    if (!issues.length) return show(el("div", {class: "empty", text: "No issue has two copies."}));
    show(...groupBySeries(issues).map(g => el("div", {class: "group"},
      el("div", {class: "group-head"}, seriesLink(g.comic_id, g.series)),
      ...g.items.map(i => el("div", {class: "dup"},
        el("div", {class: "small", text: num(i)}),
        el("div", {class: "dup-files"}, ...i.files.map(f => el("div", {class: "dup-file" + (f.path === i.best ? " keep" : "")},
          f.path === i.best ? el("div", {class: "badge digital", text: "would keep"}) : null,
          el("div", {class: "path small", text: baseName(f.path)}),
          el("div", {class: "muted small", text: [f.kind, f.height ? f.height + " px" : "", f.grp, size(f.size), "score " + f.score].filter(Boolean).join(" · ")}),
          f.tags && f.tags.length ? el("div", {class: "muted small", text: f.tags.join(", ")}) : null,
          el("div", {class: "acts"}, openBtn(f.path))))))))));
  }

  /* ---------- variants ---------- */
  async function variants() {
    const [files, shelf] = await Promise.all([api("/api/library/variants").then(r => r.files), api("/api/shelf").then(r => r.series)]);
    const names = new Map(shelf.map(s => [s.comic_id, s.name + (s.year ? " (" + s.year + ")" : "")]));
    note.textContent = "· " + files.length + " variant cover files, kept apart from the issues they belong to";
    if (!files.length) return show(el("div", {class: "empty", text: "No variant covers found in the library."}));
    const rows = files.map(f => ({...f, series: names.get(f.comic_id), annual: false}));
    show(...groupBySeries(rows).map(g => el("div", {class: "group"},
      el("div", {class: "group-head"}, seriesLink(g.comic_id, g.series)),
      el("table", {}, el("tbody", {}, ...g.items.map(v => el("tr", {},
        el("td", {text: "#" + (v.number || "?")}), el("td", {text: v.label || "Variant"}),
        el("td", {class: "muted small path", text: baseName(v.path)}), el("td", {class: "n"}, openBtn(v.path)))))))));
  }
}
