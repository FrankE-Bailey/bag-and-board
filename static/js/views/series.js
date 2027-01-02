// A series: every issue as a cover (or as a list row), with badges, Open / Download / Search, and a lightbox.
import {el, api, store, notice, relabel, on} from "../core.js";
import {icon, stateIcon, BADGE_ICONS} from "../icons.js";
import {href} from "../route.js";
import {countLine, indexNote} from "../shelf.js";
import {FIELD_NAMES, fieldValue, rawValue, badges, SHOWS, showing, visible, isHad, searchable} from "../fields.js";
import {placeholder, initials} from "./library.js";
import {issueKey, pickRange} from "../editing.js";
import {FORMATS, badge, tradesSummary} from "../trades.js";
import {openAddSeries} from "../addseries.js";
import {openSwap} from "../swap.js";
import {addToPile} from "../pile.js";
import {canSwap} from "../swap-model.js";
import {mineBox, tagsOffered} from "../mine.js";
import {starsText} from "../mine-model.js";
import {keyText} from "../keys-model.js";
import {bookName, ranges, held, fill, collectsLine} from "../collected-model.js";
import {tagRows} from "../explore.js";
import {filesLine, keptLine, doneText} from "../removing.js";
import {addToList, onLists} from "../listpick.js";
import {openFranchises} from "../franchise-edit.js";
import {readLabel, continueIssue, readKey, resetAsk, resetSaid} from "../reader-model.js";
import {fileRows, moreRows, dateLine, detailsUrl, EXPLORE_KINDS, seriesAbout} from "../issue-panel.js";

const DEFAULT_DISPLAY = {cards: ["number", "year", "group", "height", "pages"], list: ["number", "year", "cover_date", "group", "height", "size", "tags"]};

function coverUrl(i, size) {
  return "/api/cover/issue/" + encodeURIComponent(i.comic_id) + "/" + encodeURIComponent(i.issue_id) +
    "?annual=" + (i.annual ? 1 : 0) + "&size=" + size + (i.own_cover ? "&own=" + i.own_cover : "");
}

async function openFile(path) {
  try { await api("/api/open", {path}); } catch (e) { notice(e.message); }
}

export function render(root, params) {
  const id = params.id;
  const V = {view: store.get("mad.gview", "grid"), show: showing(store.get("mad.gshow", null), store.get("mad.gmissing", null)),
             size: Number(store.get("mad.gsize", "180")) || 180, sort: "number", dir: 1,
             series: null, issues: [], mine: {series: null, issues: {}}, display: DEFAULT_DISPLAY, gone: false,
             detail: null, picked: new Set(), last: null};
  const head = el("div", {class: "bar gallery-head"});
  const pickBar = el("div", {class: "bar pickbar", hidden: true});
  const strip = el("div", {class: "trades-strip", hidden: true});
  const inBooks = el("div", {class: "trades-strip", hidden: true});
  const credits = el("div", {class: "trades-strip credits-strip", hidden: true});
  const mineHead = el("details", {class: "mine-head"});  // the stars, tags and note of the series itself
  const aboutBox = el("div", {class: "series-about", hidden: true});  // ComicVine's blurb and description
  function drawAbout() {
    const a = seriesAbout(V.about);
    aboutBox.hidden = !a;
    if (!a) return aboutBox.replaceChildren();
    const text = el("div", {class: "about-text"}, ...a.summary.map((t) => el("p", {text: t})));
    const kids = [];
    if (a.deck) kids.push(el("div", {class: "about-deck", text: a.deck}));
    if (a.summary.length) kids.push(text);
    if (a.long) {
      text.classList.add("clamped");
      const more = el("button", {type: "button", class: "linkish small", text: "More", "aria-expanded": "false"});
      more.onclick = () => {
        const open = text.classList.toggle("clamped") === false;
        more.textContent = open ? "Less" : "More";
        more.setAttribute("aria-expanded", open ? "true" : "false");
      };
      kids.push(more);
    }
    aboutBox.replaceChildren(...kids);
  }
  const body = el("div", {class: "gallery-body"});
  root.append(el("section", {class: "panel"}, head, strip, inBooks, credits, pickBar, body));
  body.append(el("div", {class: "empty", text: "Loading…"}));

  /* ---------- the header ---------- */
  function drawHead() {
    const s = V.series;
    const cover = el("img", {class: "head-cover", src: "/api/cover/series/" + encodeURIComponent(id) + (s.own_cover ? "?size=thumb&own=" + s.own_cover : ""), alt: ""});
    cover.addEventListener("error", () => cover.replaceWith(placeholder(initials(s.name), "head-cover")));
    const viewBtn = (v, text) => el("button", {type: "button", icon: v === "grid" ? "dashboard" : "lists", class: V.view === v ? "on" : "", text,
      onclick: () => { V.view = v; store.set("mad.gview", v); drawHead(); draw(); }});
    const show = el("select", {"aria-label": "Which issues to show", onchange: (e) => setShow(e.target.value)},
      ...Object.entries(SHOWS).map(([v, t]) => el("option", {value: v, text: t + " (" + visible(V.issues, v, V.reading || {}).length + ")"})));
    show.value = V.show;
    const slider = el("input", {type: "range", min: 120, max: 320, step: 10, value: V.size, "aria-label": "Cover size",
      oninput: (e) => { V.size = +e.target.value; store.set("mad.gsize", String(V.size)); body.style.setProperty("--cover", V.size + "px"); }});
    const d = V.detail || {};
    const wanted = d.paused ? 0 : V.issues.filter(searchable).length;
    const skipAnn = el("input", {type: "checkbox",
      onchange: (e) => editSeries({skip_annuals: e.target.checked})});
    skipAnn.checked = !!d.skip_annuals;
    const tradesSel = el("select", {"aria-label": "Trades",
      onchange: (e) => editSeries({trades: e.target.value})},
      ...[["off", "Off"], ["show", "Show"], ["collect", "Collect"]].map(([v, t]) => el("option", {value: v, text: t})));
    tradesSel.value = d.trades || "show";
    const missing = editableIssues();
    head.replaceChildren(cover, el("div", {class: "head-main"},
      el("div", {class: "head-text"},
        el("div", {}, el("strong", {class: "big", text: s.name}), " ", el("span", {class: "muted", text: s.year ? "(" + s.year + ")" : ""}),
          badge(d.format) ? el("span", {class: "badge fmt", icon: "trade", title: FORMATS[d.format], text: badge(d.format)}) : null,
          d.paused ? el("span", {class: "badge warn", icon: "pause", text: "Paused"}) : null),
        el("div", {class: "muted small", text: [s.publisher, countLine(s), wanted ? wanted + " to search for" : "", d.paused ? "paused: not searched" : ""].filter(Boolean).join(" · ")}),
        el("div", {class: "badges franchises"},
          ...(s.franchises || []).map((f) => el("a", {class: "badge", icon: "franchise", href: href("explore", {kind: "franchise", id: f.id}), text: f.name,
            title: "Everything in " + f.name})),
          el("button", {type: "button", class: "linkish small", text: (s.franchises || []).length ? "Edit franchises" : "Add to a franchise",
            onclick: editFranchises}))),
      el("div", {class: "head-tools"},
        el("div", {class: "toggle", role: "group", "aria-label": "Grid or list"}, viewBtn("grid", "Covers"), viewBtn("list", "List")),
        el("label", {class: "small"}, "Show ", show),
        V.view === "grid" ? el("label", {class: "small"}, "Size ", slider) : null),
      el("div", {class: "head-text head-rest"},
        aboutBox, mineHead,
        indexNote(V.library) ? el("div", {class: "small warn", text: indexNote(V.library)}) : null,
        el("div", {class: "small"}, el("a", {href: href("wanted", {series: id}), text: "Open in Wanted"}),
          ...(s.scans > 0 ? [" · ", el("a", {href: href("upgrade", {series: id}), text: "Upgrade to digital",
            title: "Search for digital releases of the " + s.scans + " " + (s.scans === 1 ? "issue" : "issues") + " you have only as scans"})] : []),
          ...(s.have > 0 ? [" · ", el("a", {href: href("find-variants", {series: id}), text: "Find variant covers",
            title: "Search for variant covers of the issues you have that aren't in the library yet"})] : [])),
        el("div", {class: "acts-inline small"},
          ...(() => {
            const c = continueIssue(V.issues, V.reading || {});
            return c ? [el("a", {class: "button primary", href: href("read", {key: c.best.key, issue: c.issue_id}),
              icon: "read", text: "Continue reading: " + fieldValue(c, "number"), title: "Open the reader where you left off"})] : [];
          })(),
          editBtn({icon: d.paused ? "play" : "pause", text: d.paused ? "Resume" : "Pause", title: d.paused ? "Put this series back in Wanted and searches" : "Take this series out of Wanted and searches",
                   onclick: () => editSeries({paused: !d.paused})}),
          el("label", {title: "Annuals of this series aren't wanted"}, skipAnn, " Skip annuals"),
          (d.format || "issues") === "issues" ? el("label", {title: "Off: no Trades strip. Show: list this series' trades. Collect: also add new ones as Wanted"},
            "Trades ", tradesSel) : null,
          editBtn({icon: "edit", text: "Edit details", title: "Name, start year, publisher, folder and format", onclick: editDetails}),
          editBtn({icon: "skip", text: "Skip all missing", disabled: !missing.some(searchable), onclick: () => setIssues(missing, "Skipped")}),
          editBtn({icon: "wanted", text: "Want all missing", disabled: !missing.some(i => !searchable(i)), onclick: () => setIssues(missing, "Wanted")}),
          ...(Object.keys(V.reading || {}).length ? [editBtn({icon: "unread", text: "Reset reading…",
            title: "Start this series afresh: nothing read, no page remembered", onclick: resetReading})] : []),
          editBtn({icon: "remove", text: "Remove series…", class: "danger", title: "Take this series out of Bag & Board, and its files to the Recycle Bin if you like",
                   onclick: removeSeries})))));
  }

  /* ---------- buttons shared by cards, rows and the lightbox ---------- */
  // compact (a cover card): Read, Download and + List; rows and the big view add Open, Mark read and Reset reading
  let listed = null;  // what's on a reading list (lists-model.js's listedBy), once heard
  async function colourLists() {
    try { listed = await onLists(); } catch (e) { return; }
    document.querySelectorAll(".to-list").forEach((b) => b.recolour && b.recolour());
  }
  function actions(i, compact) {
    const out = [];
    const st = (V.reading || {})[readKey(i)];
    if (isHad(i) && i.best && i.best.key) {
      out.push(el("a", {class: "button primary", href: href("read", {key: i.best.key, issue: i.issue_id}), icon: "read", text: readLabel(st),
                        onclick: (e) => e.stopPropagation()}));
    }
    if (isHad(i) && i.best && !compact) {
      out.push(el("button", {icon: "open", type: "button", text: "Open", title: "Open in its default program", onclick: (e) => { e.stopPropagation(); openFile(i.best.path); }}));
      out.push(el("a", {icon: "get", class: "button", href: "/api/file?path=" + encodeURIComponent(i.best.path), text: "Download",
                        onclick: (e) => e.stopPropagation()}));
    }
    if (searchable(i) && !(V.detail && V.detail.paused)) {
      out.push(el("a", {icon: "search", class: "button primary", href: href("wanted", {series: i.comic_id, issues: i.issue_id}), text: "Search",
                        onclick: (e) => e.stopPropagation()}));
    }
    if (isHad(i) && i.best && i.best.key && !compact) {
      out.push(el("button", {type: "button", icon: "bundle", text: i.best.bundle ? "Bundle…" : "Covers issues…",
        title: "This file holds several issues (a release group's own collection): say which, and they count as had",
        onclick: (e) => { e.stopPropagation(); editBundle(i.best.key); }}));
    }
    if (isHad(i) && i.best && i.best.key && !compact) {
      out.push(el("a", {icon: "extra", class: "button", href: href("extra-covers", {key: i.best.key}), text: "Extra covers…",
        title: "Pick pages of this comic that are other covers, and save them as variants", onclick: (e) => e.stopPropagation()}));
    }
    if (!compact) {
      out.push(el("a", {icon: "variant", class: "button", href: href("variants-of", {id, issue: i.issue_id, annual: i.annual ? "1" : "0"}), text: "Variant covers",
        title: "This issue's variant covers: the ones you have, and the ones you don't", onclick: (e) => e.stopPropagation()}));
    }
    if (isHad(i) && i.best && i.best.key && !compact) {
      out.push(el("button", {type: "button", icon: "pages", text: "Read next", title: "Put it on your Read next pile", onclick: (e) => { e.stopPropagation(); addToPile([i]); }}));
    }
    if (isHad(i) && i.best && !compact) {
      if (!(st && st.finished)) out.push(el("button", {type: "button", icon: "check", text: "Mark read",
        onclick: (e) => { e.stopPropagation(); markRead(i, true); }}));
      if (st) out.push(el("button", {type: "button", icon: "unread", text: "Reset reading",
        title: "Forget that you read this issue, and the page you were on",
        onclick: (e) => { e.stopPropagation(); markRead(i, false); }}));
    }
    const listBtn = el("button", {type: "button", class: "to-list", icon: "lists", text: compact ? null : "List",
      onclick: (e) => { e.stopPropagation(); addToList(e.currentTarget, [i.issue_id]); }});
    listBtn.recolour = () => {  // green once it's on a list
      const yes = !!listed && listed.has(id) && listed.get(id).any.has(i.issue_id), says = yes ? "On a reading list" : "Not on a reading list";
      listBtn.dataset.listed = yes ? "all" : "none";
      listBtn.title = says + ". Add to a reading list";
      listBtn.setAttribute("aria-label", "#" + (i.number ?? "?") + ": " + says.toLowerCase() + ". Add to a reading list");
    };
    listBtn.recolour();
    out.push(listBtn);
    if (isHad(i) && typeof i.own_cover === "number") {
      const on = i.own_cover > 0, says = on ? "Use ComicVine's cover" : "Use the comic's own cover";
      out.push(el("button", {type: "button", icon: "page", class: "own-cover", "aria-pressed": on ? "true" : "false",
        text: compact ? null : says, "aria-label": says + " for " + fieldValue(i, "number"),
        title: on ? "Showing the first page of your comic. Click for ComicVine's picture again" : "Show the first page of your comic instead of ComicVine's picture",
        onclick: (e) => { e.stopPropagation(); ownCover(i, !on, e.currentTarget); }}));
    }
    if (canToggle(i)) {
      const annualsOff = i.annual && V.detail && V.detail.skip_annuals;
      out.push(editBtn({icon: searchable(i) ? "skip" : "wanted", text: searchable(i) ? "Skip" : "Want", disabled: annualsOff,
        title: annualsOff ? "Annuals of this series are skipped: untick Skip annuals first" : searchable(i) ? "Don't want this issue" : "Want this issue",
        onclick: (e) => { e.stopPropagation(); setIssues([i], searchable(i) ? "Skipped" : "Wanted"); }}));
    }
    return out.length ? el("div", {class: "acts"}, ...out) : null;
  }

  /* ---------- editing ---------- */
  function canToggle(i) { return !isHad(i) && i.status !== "Not out yet"; }
  function editableIssues() { return V.issues.filter(canToggle); }
  function editBtn(attrs) {
    return el("button", {type: "button", ...attrs});
  }
  function picker(i) {
    if (!canToggle(i)) return null;
    const k = issueKey(i);
    const box = el("input", {type: "checkbox", class: "pick", "data-key": k, "aria-label": "Pick " + fieldValue(i, "number"),
      onclick: (e) => {
        e.stopPropagation();
        V.picked = pickRange(shownIssues().filter(canToggle).map(issueKey), V.picked, V.last, k, e.shiftKey);
        V.last = k;
        drawPicks();
      }});
    box.checked = V.picked.has(k);
    return box;
  }
  function drawPicks() {
    body.querySelectorAll("input.pick").forEach(b => { b.checked = V.picked.has(b.dataset.key); });
    const chosen = V.issues.filter(i => V.picked.has(issueKey(i)));
    pickBar.hidden = !chosen.length;
    pickBar.replaceChildren(el("span", {text: chosen.length + " picked (shift-click picks a range)"}),
      el("button", {type: "button", icon: "skip", text: "Skip " + chosen.length, onclick: () => setIssues(chosen, "Skipped")}),
      el("button", {type: "button", icon: "wanted", text: "Want " + chosen.length, onclick: () => setIssues(chosen, "Wanted")}),
      el("button", {type: "button", icon: "add", text: "Add " + chosen.length + " to list", onclick: (e) => addToList(e.currentTarget, chosen.map((i) => i.issue_id))}),
      el("button", {icon: "close", type: "button", text: "Clear", onclick: () => { V.picked.clear(); V.last = null; drawPicks(); }}));
  }
  async function setIssues(list, status) {
    try {
      const r = await api("/api/series/" + encodeURIComponent(id) + "/issues/status",
        {issues: list.map(i => ({issue_id: i.issue_id, annual: !!i.annual})), status});
      notice(r.changed ? status + " " + r.changed + " issue" + (r.changed === 1 ? "" : "s") + ". Undo it in Filing history." : "Nothing to change.");
    } catch (e) { return notice(e.message); }
    reload();
  }
  async function ownCover(i, own, btn) {
    btn.disabled = true;
    const plain = {...i, own_cover: 0};
    try {
      const r = await api("/api/series/" + encodeURIComponent(id) + "/issues/cover", {issues: [{issue_id: i.issue_id, annual: !!i.annual}], own});
      if (r.failed.length) { btn.disabled = false; return notice("Couldn't read a cover from that comic, so it keeps ComicVine's."); }
    } catch (e) { btn.disabled = false; return notice(e.message); }
    // other pages ask for it without the "own" part: have the browser replace what it kept
    await Promise.all(["thumb", "small"].map((size) => fetch(coverUrl(plain, size), {cache: "reload"}).catch(() => {})));
    let g;
    try { g = await api("/api/series/" + encodeURIComponent(id) + "/gallery"); } catch (e) { btn.disabled = false; return notice(e.message); }
    if (V.gone) return;
    const now = g.issues.find((x) => issueKey(x) === issueKey(i));
    if (now) i.own_cover = now.own_cover;  // only this: the big view stays open, and picked issues stay picked
    V.series = g.series;
    drawHead(); draw();
    if (V.redrawBig) V.redrawBig(i);
  }
  async function editSeries(body) {
    try {
      const r = await api("/api/series/" + encodeURIComponent(id) + "/edit", body);
      notice(r.batch ? "Saved. Undo it in Filing history." : "Nothing to change.");
    } catch (e) { notice(e.message); }
    reload();
  }
  function editFranchises() {
    openFranchises({comicId: id, name: V.series.name, current: V.series.franchises || [], onSaved: (n) => {
      notice(n ? "Saved. Undo it in Filing history." : "Nothing to change.");
      reload();
    }}).catch((e) => notice(e.message));
  }
  function editDetails() {
    const d = V.detail;
    const input = (label, value, attrs) => {
      const box = el("input", {type: "text", value: value || "", ...attrs});
      return [box, el("label", {class: "field"}, el("span", {class: "small muted", text: label}), box)];
    };
    const [name, nameRow] = input("Name", d.name, {maxlength: 200, required: true});
    const [alt, altRow] = input("Other names it's released under, separated by ; (searched too, and matched)", (d.alt_names || []).join("; "));
    const [year, yearRow] = input("Start year", d.year, {maxlength: 4, inputmode: "numeric", pattern: "\\d{4}"});
    const [pub, pubRow] = input("Publisher", d.publisher, {maxlength: 100});
    const [loc, locRow] = input("Folder (an existing folder inside the library; no files are moved)", d.location, {class: "path"});
    const fmt = el("select", {}, ...Object.entries(FORMATS).map(([v, t]) => el("option", {value: v, text: t})));
    fmt.value = d.format || "issues";
    const fmtRow = el("label", {class: "field"}, el("span", {class: "small muted", text: "Format"}), fmt);
    const lang = el("select", {}, el("option", {value: "", text: "Same as Settings"}));
    const langRow = el("label", {class: "field"}, el("span", {class: "small muted", text: "Language its releases must be in"}), lang);
    const listed = api("/api/settings").then((S) => { lang.append(...S.all_languages.map((t) => el("option", {value: t, text: t}))); lang.value = d.language || ""; })
      .catch(() => { langRow.hidden = true; });
    const err = el("div", {class: "small warn"});
    const dlg = el("dialog", {class: "panel popover", "aria-label": "Edit details"},
      el("div", {class: "bar"}, el("strong", {text: "Edit details"}),
        el("button", {icon: "close", type: "button", class: "right", text: "Cancel", onclick: () => dlg.close()})),
      el("div", {class: "pad form"}, nameRow, altRow, yearRow, pubRow, locRow, fmtRow, langRow, err,
        el("div", {class: "acts-inline"}, el("button", {icon: "save", type: "button", class: "primary", text: "Save", onclick: save}))));
    async function save() {
      await listed;
      const body = {};
      if (!langRow.hidden && lang.value !== (d.language || "")) body.language = lang.value;
      if (name.value.trim() !== (d.name || "")) body.name = name.value;
      const names = alt.value.split(";").map((n) => n.trim()).filter(Boolean);
      if (names.join(";") !== (d.alt_names || []).join(";")) body.alt_names = names;
      if (year.value.trim() !== (d.year || "")) body.year = year.value.trim();
      if (pub.value.trim() !== (d.publisher || "")) body.publisher = pub.value;
      if (loc.value.trim() !== (d.location || "")) body.location = loc.value.trim();
      if (fmt.value !== (d.format || "issues")) body.format = fmt.value;
      if (!Object.keys(body).length) return dlg.close();
      try { await api("/api/series/" + encodeURIComponent(id) + "/edit", body); }
      catch (e) { err.textContent = e.message; return; }
      dlg.close();
      notice("Saved." + (body.location ? " The library is re-checked for the new folder." : "") + " Undo it in Filing history.");
      reload();
    }
    dlg.addEventListener("close", () => dlg.remove());
    document.body.append(dlg);
    dlg.showModal();
  }
  async function removeSeries() {
    let p;
    try { p = await api("/api/series/" + encodeURIComponent(id) + "/remove"); }
    catch (e) { return notice(e.message); }
    const del = el("input", {type: "checkbox"});
    del.checked = !!p.files;
    const err = el("div", {class: "small warn"});
    const go = el("button", {icon: "remove", type: "button", class: "danger", text: "Remove series", disabled: p.busy, onclick: run});
    const label = p.name + (p.year ? " (" + p.year + ")" : "");
    const dlg = el("dialog", {class: "panel popover", "aria-label": "Remove series"},
      el("div", {class: "bar"}, el("strong", {text: "Remove " + label + "?"}),
        el("button", {icon: "close", type: "button", class: "right", text: "Cancel", onclick: () => dlg.close()})),
      el("div", {class: "pad form"},
        el("div", {class: "small muted", text: "It leaves the Library, Wanted and Releases. Add it again with Add series if you change your mind."}),
        p.folder ? el("div", {class: "small"}, "Folder: ", el("span", {class: "path", text: p.folder})) : null,
        filesLine(p) ? el("label", {}, del, " " + filesLine(p)) : el("div", {class: "small muted", text: "The library has no files for it."}),
        keptLine(p) ? el("div", {class: "small muted", text: keptLine(p)}) : null,
        p.busy ? el("div", {class: "small warn", text: "A download for this series hasn't been filed yet; cancel it or let it finish first."}) : null,
        err, el("div", {class: "acts-inline"}, go)));
    async function run() {
      const deleting = del.checked && !!p.files;
      go.disabled = true;
      let r;
      try { r = await api("/api/series/" + encodeURIComponent(id) + "/remove", {delete_files: deleting}); }
      catch (e) { err.textContent = e.message; go.disabled = false; return; }
      if (!r.removed) { err.textContent = doneText(r, deleting); go.disabled = false; return; }
      dlg.close();
      notice(doneText(r, deleting));
      location.hash = href("library");
    }
    dlg.addEventListener("close", () => dlg.remove());
    document.body.append(dlg);
    dlg.showModal();
  }
  // a file holding several issues: which ones it covers ("1-4"), so they count as had; the file isn't touched
  async function editBundle(key) {
    let b;
    try { b = await api("/api/read/bundle?key=" + encodeURIComponent(key)); } catch (e) { return notice(e.message); }
    const hint = b.suggest && !b.spec ? "\n\nIts pages look like issues " + b.suggest + "." : "";
    const spec = prompt("Which issues does " + b.label + "'s file hold? A range like 1-4, or 1-4, 6. Leave it empty for just its own issue." + hint,
      b.spec || b.suggest || "");
    if (spec === null) return;
    let r;
    try { r = await api("/api/read/bundle", {key, spec}); } catch (e) { return notice(e.message); }
    notice(r.covers.length ? "It now counts for #" + r.covers.join(", #") : "It counts for its own issue only");
    reload();
  }
  function markRead(i, read) {
    return changeReading(() => api("/api/read/mark", {comic_id: i.comic_id, issue_id: i.issue_id, annual: !!i.annual, read}));
  }
  function resetReading() {
    if (!confirm(resetAsk(V.series.name, Object.keys(V.reading).length))) return;
    return changeReading(async () => notice(resetSaid((await api("/api/read/reset", {comic_id: id})).reset)));
  }
  async function changeReading(change) {
    try {
      await change();
      V.reading = (await api("/api/read/series/" + encodeURIComponent(id))).reading;
    } catch (e) { return notice(e.message); }
    if (V.gone) return;
    document.querySelectorAll("dialog.lightbox").forEach(d => d.close());
    drawHead(); draw();
  }
  async function reload() {
    let g;
    try {
      [g, V.reading] = await Promise.all([api("/api/series/" + encodeURIComponent(id) + "/gallery"),
        api("/api/read/series/" + encodeURIComponent(id)).then((r) => r.reading).catch(() => ({}))]);
    }
    catch (e) { return notice(e.message); }
    if (V.gone) return;
    V.series = g.series; V.issues = g.issues; V.library = g.library; V.detail = g.detail;
    V.picked.clear(); V.last = null;
    document.querySelectorAll("dialog.lightbox").forEach(d => d.close());
    drawHead(); draw(); drawPicks(); loadTrades(); loadCollected(); loadKeys(); loadMine(); loadCredits();
  }

  /* ---------- the tag bar: creators, characters, teams, arcs and first appearances (ComicVine's data kept in the app) ---------- */
  const TAG_TOP = 8;
  const tagsOpen = new Set();  // rows showing all their tags
  async function loadCredits() {
    let t;
    try { t = await api("/api/explore/series/" + encodeURIComponent(id)); }
    catch (e) { credits.hidden = true; return; }
    if (V.gone) return;
    V.tags = tagRows(t); V.tagsFetched = !!(t && t.fetched); V.details = (t && t.details) || null;
    V.about = (t && t.about) || null;
    drawTags(); drawAbout();
    // while its issues' details come in (a minute or two), refresh so roles and arcs appear
    if (V.rolesWatch && V.details && V.details.have < V.details.total) {
      const was = V.rolesWatch.have, now = V.details.have;
      V.rolesWatch = {have: now, idle: now > was ? 0 : V.rolesWatch.idle + 1};
      if (V.rolesWatch.idle < 24) setTimeout(() => { if (!V.gone) loadCredits(); }, 5000);
      else V.rolesWatch = null;
    } else V.rolesWatch = null;
  }
  // one request for the series' credits, and its issues queued for details (roles, arcs); then watch them arrive
  async function fetchTags(btn, line) {
    btn.disabled = true; line.textContent = "Asking ComicVine…";
    let job;
    try { job = (await api("/api/explore/series/" + encodeURIComponent(id) + "/fetch", {})).job; }
    catch (e) { line.textContent = e.message; btn.disabled = false; return; }
    const tick = async () => {
      let j;
      try { j = await api("/api/jobs/" + encodeURIComponent(job)); }
      catch (e) { line.textContent = e.message; btn.disabled = false; return; }
      if (V.gone) return;
      if (j.state === "done") { V.rolesWatch = {have: -1, idle: 0}; return loadCredits(); }
      if (j.state === "failed") { line.textContent = j.message || "That didn't work."; btn.disabled = false; return; }
      line.textContent = j.state === "waiting" && j.message ? j.message : "Asking ComicVine…";
      setTimeout(tick, 2000);
    };
    tick();
  }
  function rolesRow() {
    const d = V.details;
    if (!d || !d.total || d.have >= d.total) return null;
    const line = el("span", {class: "muted small", text: V.rolesWatch
      ? `Fetching roles and arcs: ${d.have} of ${d.total} issues so far…`
      : `Roles and arcs from ${d.have} of ${d.total} issues.`});
    if (V.rolesWatch) return el("div", {class: "credit-row"}, el("span", {class: "muted small tag-head", text: ""}), line);
    const btn = el("button", {icon: "get", type: "button", class: "link small", text: "Fetch the rest",
      title: "One ComicVine request per issue, in the background: who did what on each, and its story arcs"});
    btn.onclick = () => fetchTags(btn, line);
    return el("div", {class: "credit-row"}, el("span", {class: "muted small tag-head", text: ""}), line, btn);
  }
  // no tags yet and ComicVine not asked for this series: one request fetches its credits now
  function fetchTagsRow() {
    const line = el("span", {class: "muted small", text: "No ComicVine credits kept for this series yet."});
    const btn = el("button", {icon: "get", type: "button", text: "Get tags from ComicVine", title: "One ComicVine request: who wrote, drew and appears in this series"});
    btn.onclick = () => fetchTags(btn, line);
    return el("div", {class: "credit-row"}, el("span", {class: "muted small tag-head", text: "Tags"}), btn, line);
  }
  function drawTags() {
    const rows = V.tags || [];
    if (!rows.length) {
      credits.hidden = false;
      credits.replaceChildren(V.tagsFetched
        ? el("div", {class: "credit-row muted small", text: "ComicVine lists no credits for this series."})
        : fetchTagsRow());
      return;
    }
    credits.hidden = false;
    credits.replaceChildren(...rows.map((r) => {
      const all = tagsOpen.has(r.title), shown = all ? r.items : r.items.slice(0, TAG_TOP), more = r.items.length - TAG_TOP;
      const toggle = more > 0 ? el("button", {type: "button", class: "link small", text: all ? "fewer" : "+" + more + " more",
        onclick: () => { all ? tagsOpen.delete(r.title) : tagsOpen.add(r.title); drawTags(); }}) : null;
      return el("div", {class: "credit-row"}, el("span", {class: "muted small tag-head", text: r.title}),
        ...shown.map((x) => el("a", {class: "badge", href: href("explore", {kind: x.kind, id: x.id}), title: x.title, text: x.text})),
        toggle);
    }), ...[rolesRow()].filter(Boolean));
  }

  /* ---------- the Trades strip ---------- */
  async function loadTrades() {
    const d = V.detail || {};
    if ((d.format || "issues") !== "issues" || d.trades === "off") { strip.hidden = true; return; }
    let t;
    try { t = await api("/api/series/" + encodeURIComponent(id) + "/trades"); }
    catch (e) { strip.hidden = true; return; }
    if (V.gone) return;
    V.trades = t;
    drawTrades();
  }
  function drawTrades() {
    const t = V.trades;
    const items = [];
    for (const s of t.in_catalogue) {
      const state = s.have ? "have" : s.wanted ? "wanted" : "skipped";
      items.push(el("a", {class: "trade " + state, href: href("series", {id: s.comic_id}), title: s.name},
        el("span", {class: "tname", text: s.name}), " ",
        el("span", {class: "muted small", text: [s.year, s.trade_volume ? "Vol. " + s.trade_volume : "", state].filter(Boolean).join(" · ")})));
    }
    for (const v of t.on_comicvine) items.push(cvTrade(v, false));
    if (V.showHidden) for (const v of t.hidden_trades || []) items.push(cvTrade(v, true));
    const more = t.hidden ? el("button", {type: "button", class: "linkish small",
      text: V.showHidden ? "hide them again" : "show " + t.hidden + " hidden",
      onclick: () => { V.showHidden = !V.showHidden; drawTrades(); }}) : null;
    strip.replaceChildren(el("div", {class: "bar"}, el("strong", {text: "Trades"}),
      el("span", {class: "muted small", text: tradesSummary(t)}), more),
      ...(items.length ? [el("div", {class: "trades"}, ...items)] : []));
    strip.hidden = false;
  }
  function cvTrade(v, hidden) {
    const add = el("button", {icon: "add", type: "button", class: "small", text: "Add", title: "Add it as a series, format Trade, Wanted",
      onclick: async () => {
        add.disabled = true;
        try { notice((await api("/api/series/add", {volume_id: v.volume_id, format: "trade"})).message || "Added"); }
        catch (e) { add.disabled = false; return notice(e.message); }
        loadTrades();
      }});
    const hide = el("button", {type: "button", class: "small", icon: hidden ? "details" : "hide", text: hidden ? "Unhide" : "Hide",
      title: hidden ? "Show it in this strip again" : "Not this series' trade: keep it out of this strip",
      onclick: async () => {
        try { await api("/api/series/" + encodeURIComponent(id) + "/trades/hide", {volume_id: v.volume_id, hidden: !hidden}); }
        catch (e) { return notice(e.message); }
        loadTrades();
      }});
    return el("div", {class: "trade cv" + (hidden ? " faded" : "")},
      el("span", {class: "tname", text: v.name}), " ",
      el("span", {class: "muted small", text: [v.start_year, "on ComicVine"].filter(Boolean).join(" · ")}),
      el("span", {class: "acts-inline"}, hidden ? null : add, hide));
  }
  // who first appears in which issue, for the Key badges
  async function loadKeys() {
    try { V.keys = (await api("/api/series/" + encodeURIComponent(id) + "/keys")).keys; } catch (e) { return; }
    if (!V.gone && Object.keys(V.keys).length) draw();
  }
  async function loadMine() {
    try { [V.mine] = await Promise.all([api("/api/mine/series/" + encodeURIComponent(id)), api("/api/mine/tags").then((r) => tagsOffered(r.tags))]); } catch (e) { return; }
    if (V.gone) return;
    if (Object.keys(V.mine.issues).length) draw();
    const own = V.mine.series, title = el("summary", {class: "small"}), say = (now) => {
      title.textContent = now ? ["Yours: " + starsText(now.stars), ...now.tags, now.note].filter(Boolean).join(" · ") : "Rate, tag or note this series";
    };
    say(own);
    mineHead.replaceChildren(title, mineBox({comic_id: id, issue_id: "", annual: false}, own, (now) => { V.mine.series = now; say(now); }));
  }
  /* ---------- Collected in: the books that hold the missing issues, by the Grand Comics Database ---------- */
  async function loadCollected() {
    let c;
    try { c = await api("/api/series/" + encodeURIComponent(id) + "/collected"); }
    catch (e) { inBooks.hidden = true; return; }
    if (V.gone) return;
    V.collected = c;
    const was = V.inside ? V.inside.size : 0;
    V.inside = held(c.books, V.issues);
    if (V.inside.size || was) draw();  // the cards say which book they're in
    drawCollected();
  }
  function drawCollected() {
    const c = V.collected, f = fill(c.books, V.issues), inside = V.issues.filter((i) => V.inside.has(i.issue_id));
    inBooks.hidden = !(canSwap(c, V.issues) || inside.length || f.books.length || c.collects.length);
    if (inBooks.hidden) return;
    const says = [], cards = [], swap = canSwap(c, V.issues);
    if (inside.length) says.push(inside.length + " missing " + (inside.length === 1 ? "issue is" : "issues are") + " in a book you have");
    if (f.books.length) says.push((f.books.length === 1 ? "1 book" : f.books.length + " books") + " would fill " + f.filled + " of the " + f.missing + (inside.length ? " other" : "") + (f.missing === 1 ? " gap" : " gaps"));
    for (const x of c.collects) cards.push(el("a", {class: "trade have", href: href("series", {id: x.comic_id})},
      el("span", {class: "tname", text: "Collects " + x.name + (x.year ? " (" + x.year + ")" : "")}), el("span", {class: "muted small", text: collectsLine(x)})));
    for (const [key, h] of new Map([...V.inside.values()].map((h) => [h.key, h]))) cards.push(el("a", {class: "trade have", href: href("series", {id: h.comic_id})},
      el("span", {class: "tname", text: h.text}), el("span", {class: "muted small",
        text: "you have it · " + ranges(inside.filter((i) => V.inside.get(i.issue_id).key === key).map((i) => String(i.number)))})));
    const FEW = 6, all = [...f.books, ...f.others], shown = V.allBooks ? all : f.books.slice(0, FEW);
    cards.push(...shown.map(bookCard));
    const more = all.length > Math.min(f.books.length, FEW) ? el("button", {type: "button", class: "linkish small", "aria-expanded": V.allBooks ? "true" : "false",
      text: V.allBooks ? "show fewer" : "show all " + all.length + " books", onclick: () => { V.allBooks = !V.allBooks; drawCollected(); }}) : null;
    inBooks.replaceChildren(el("div", {class: "bar"}, el("strong", {text: "Collected in"}), el("span", {class: "muted small", text: says.join(" · ")}), more,
      swap ? el("button", {type: "button", class: "small", icon: swap === "trades" ? "trade" : "library", text: swap === "trades" ? "Replace with trades…" : "Replace with issues…",
        title: swap === "trades" ? "Swap single issues for the trade that holds them" : "Swap this for the single issues inside it", onclick: () => openSwap(id, c.books, V.issues, reload)}) : null,
      el("span", {class: "muted small right"}, "From the ", el("a", {href: "https://www.comics.org/", target: "_blank", rel: "noreferrer", text: "Grand Comics Database"}), ", ",
        el("a", {href: "https://creativecommons.org/licenses/by-sa/4.0/", target: "_blank", rel: "noreferrer", text: "CC BY-SA 4.0"}))),
      el("div", {class: "trades"}, ...cards));
  }
  function bookCard(b) {
    const name = bookName(b);
    return el("div", {class: "trade cv"},
      el("a", {class: "tname", href: "https://www.comics.org/issue/" + b.id + "/", target: "_blank", rel: "noreferrer", title: "Look at it on comics.org", text: name}),
      el("span", {class: "muted small", text: [b.year, b.pages ? b.pages + " pages" : "", ranges(b.fills)].filter(Boolean).join(" · ")}),
      el("span", {class: "acts-inline"}, el("button", {icon: "search", type: "button", class: "small", text: "Find it…", "aria-label": "Find " + name + " on ComicVine",
        title: "Look for it on ComicVine, to add it as a series", onclick: () => openAddSeries(b.title && !name.startsWith(b.title) ? b.name + " " + b.title : b.name)})));
  }

  function badgeRow(i) {
    const row = el("div", {class: "badges"});
    const book = V.inside && V.inside.get(i.issue_id);
    if (book && !isHad(i)) row.append(el("a", {class: "badge have", icon: "trade", text: "In " + book.text, title: "You have this issue inside " + book.text,
      href: href("series", {id: book.comic_id}), onclick: (e) => e.stopPropagation()}));
    const who = !i.annual && V.keys && V.keys[i.issue_id];
    if (who) row.append(el("span", {class: "badge key", icon: "key", text: "Key", title: keyText(who)}));
    const own = V.mine.issues[readKey(i)];
    if (own && own.stars) row.append(el("span", {class: "badge stars", icon: "star", text: String(own.stars), title: "You gave it " + starsText(own.stars)}));
    if (own) for (const t of own.tags.slice(0, 3)) row.append(el("span", {class: "badge", text: t}));
    if (own && own.note) row.append(el("span", {class: "badge", icon: "edit", text: "Note", title: own.note}));
    const st = (V.reading || {})[readKey(i)];
    if (st && st.finished) row.append(el("span", {class: "badge read", icon: "check", text: st.times > 1 ? "Read " + st.times + " times" : "Read"}));
    if (i.best && i.best.bundle) row.append(el("span", {class: "badge", icon: "bundle", text: "In bundle", title: "Held in a file with other issues: " + i.best.path}));
    for (const b of badges(i)) {
      row.append(b.variants
        ? el("a", {class: "badge " + b.cls, icon: BADGE_ICONS[b.cls], text: b.text, title: "See this issue's variant covers",
            href: href("variants-of", {id, issue: i.issue_id, annual: i.annual ? "1" : "0"}), onclick: (e) => e.stopPropagation()})
        : el("span", {class: "badge " + b.cls, icon: BADGE_ICONS[b.cls], text: b.text}));
    }
    return row;
  }

  /* ---------- grid ---------- */
  function card(i, n) {
    const img = el("img", {src: coverUrl(i, "thumb"), alt: "", loading: "lazy", decoding: "async"});
    img.addEventListener("error", () => img.replaceWith(placeholder(fieldValue(i, "number"))));
    const fields = V.display.cards.map(f => fieldValue(i, f)).filter(Boolean);
    return el("div", {class: "icard" + (isHad(i) ? "" : " faded"), tabindex: 0, role: "button",
                      "aria-label": fieldValue(i, "number") + " — " + i.status,
                      onclick: () => lightbox(n), onkeydown: (e) => { if (e.key === "Enter") lightbox(n); }},
      el("div", {class: "cover"}, img),
      el("div", {class: "cap"}, el("div", {class: "small"}, picker(i), fields.join(" · ")), badgeRow(i), actions(i, true)));
  }

  /* ---------- list ---------- */
  function table(shown) {
    const cols = V.display.list;
    const th = (f) => el("th", {"data-sort": f, class: V.sort === f ? "sorted" : null, icon: V.sort === f ? (V.dir > 0 ? "up" : "down") : null, text: FIELD_NAMES[f],
      onclick: () => { if (V.sort === f) V.dir = -V.dir; else { V.sort = f; V.dir = 1; } draw(); }});
    const order = shown.map((i, n) => [i, n]);
    if (V.sort !== "number") {
      order.sort(([a, x], [b, y]) => {
        const p = rawValue(a, V.sort), q = rawValue(b, V.sort);
        const c = typeof p === "number" ? p - q : String(p).localeCompare(String(q));
        return c * V.dir || x - y;
      });
    } else if (V.dir < 0) order.reverse();
    return el("div", {class: "scroll list"}, el("table", {},
      el("thead", {}, el("tr", {}, el("th", {}), ...cols.map(th), el("th", {text: "Status"}), el("th", {}))),
      el("tbody", {}, ...order.map(([i, n]) => el("tr", {class: isHad(i) ? "" : "faded", onclick: () => lightbox(n)},
        el("td", {class: "pick-cell"}, picker(i), icon(...stateIcon(i))),
        ...cols.map(f => el("td", {class: f === "height" || f === "size" || f === "pages" ? "n" : null, text: fieldValue(i, f)})),
        el("td", {}, badgeRow(i)), el("td", {}, actions(i)))))));
  }

  function shownIssues() { return visible(V.issues, V.show, V.reading || {}); }
  function setShow(show) {
    V.show = show;
    store.set("mad.gshow", show);
    draw();
  }
  function draw() {
    const shown = shownIssues();
    const keys = new Set(shown.map(issueKey));
    V.picked = new Set([...V.picked].filter((k) => keys.has(k)));  // Skip and Want never touch an issue that's out of sight
    drawPicks();
    body.style.setProperty("--cover", V.size + "px");
    if (!shown.length) {
      if (!V.issues.length) return body.replaceChildren(el("div", {class: "empty", text: "No issues in the catalogue for this series."}));
      const none = {have: "You have none of these yet. ", missing: "Nothing is missing from this series. ", wanted: "Nothing is wanted in this series. ", unread: "You've read all the ones you have. "}[V.show];
      return body.replaceChildren(el("div", {class: "empty"}, none, el("button", {type: "button", text: "Show everything", onclick: () => { setShow("all"); drawHead(); }})));
    }
    body.replaceChildren(V.view === "list" ? table(shown) : el("div", {class: "igrid"}, ...shown.map(card)));
  }

  /* ---------- lightbox ---------- */
  const cvDetails = new Map();  // issue id -> its ComicVine details (a promise), kept while the page is open
  function cvFor(iid, fresh) {
    if (fresh || !cvDetails.has(iid)) cvDetails.set(iid, api(detailsUrl(iid)).catch((e) => ({error: e.message})));
    return cvDetails.get(iid);
  }
  function nameLink(x) {
    return EXPLORE_KINDS.has(x.kind) && x.id
      ? el("a", {href: href("explore", {kind: x.kind, id: x.id}), text: x.name, onclick: () => document.querySelectorAll("dialog.lightbox").forEach(d => d.close())})
      : el("span", {text: x.name});
  }
  function nameList(items) {
    const out = [];
    items.forEach((x, k) => { if (k) out.push(document.createTextNode(", ")); out.push(nameLink(x)); });
    return el("div", {class: "lbp-names"}, ...out);
  }
  function section(title, ...kids) {
    return el("section", {class: "lbp-sec"}, el("h4", {text: title}), ...kids);
  }
  // the panel beside the cover: the library's copy now, ComicVine's details once they come
  function panelFor(i, panel, isCurrent) {
    const more = el("div", {});  // Metron's: asked only when the person stays on an issue, as Metron allows few questions
    setTimeout(async () => {
      if (!isCurrent()) return;
      let r;
      try { r = await api("/api/issue/" + encodeURIComponent(i.issue_id) + "/more"); } catch (e) { return; }
      const now = new Date(), day = [now.getFullYear(), now.getMonth() + 1, now.getDate()].map((x) => String(x).padStart(2, "0")).join("-");
      const rows = moreRows(r.facts, day);
      if (!isCurrent() || !rows.length) return;
      more.replaceChildren(section("In the shops", el("dl", {class: "lbp-rows"}, ...rows.flatMap(([k, v]) => [el("dt", {text: k}), el("dd", {text: v})])),
        el("div", {class: "muted small"}, "From ", el("a", {href: r.facts.url || "https://metron.cloud/", target: "_blank", rel: "noopener noreferrer", text: "Metron"}), " (CC BY-SA 4.0)")));
    }, 1200);
    const cv = el("div", {class: "lbp-cv"}, el("div", {class: "muted small", text: "Loading ComicVine details…"}));
    const title = el("h3", {class: "lbp-title", text: V.series.name + " " + fieldValue(i, "number")});
    const sub = el("div", {class: "muted small"});
    panel.replaceChildren(title, sub,
      section("Yours", mineBox({comic_id: i.comic_id, issue_id: i.issue_id, annual: !!i.annual}, V.mine.issues[readKey(i)], (now) => {
        if (now) V.mine.issues[readKey(i)] = now; else delete V.mine.issues[readKey(i)];
        draw();
      })),
      section("Your copy", el("dl", {class: "lbp-rows"}, ...fileRows(i).flatMap(([k, v]) =>
        [el("dt", {text: k}), el("dd", {class: k === "File" ? "path" : "", text: v})]))),
      more, cv);
    const show = (d, tries) => {
      if (!isCurrent()) return;
      if (d.error) return cv.replaceChildren(el("div", {class: "muted small", text: "ComicVine details: " + d.error}));
      if (!d.fetched) {
        const kids = [el("div", {class: "muted small", text: "No ComicVine details for this issue yet."})];
        if (d.comicvine) {
          const btn = el("button", {icon: "get", type: "button", class: "small", text: "Fetch from ComicVine"});
          btn.onclick = async () => {
            btn.disabled = true;
            try { await api(detailsUrl(i.issue_id) + "/fetch", {}); }
            catch (e) { btn.disabled = false; return notice(e.message); }
            relabel(btn, "Asked — they arrive in a minute or two");
            const again = (n) => setTimeout(async () => {
              if (!isCurrent()) return;
              const got = await cvFor(i.issue_id, true);
              if (got.fetched || n <= 0) show(got, 0); else again(n - 1);
            }, 5000);
            again(24);
          };
          kids.push(btn);
        }
        return cv.replaceChildren(...kids);
      }
      if (d.title) title.textContent = V.series.name + " " + fieldValue(i, "number") + ": " + d.title;
      sub.textContent = dateLine(d);
      const parts = [];
      if (d.summary.length) parts.push(section("Summary", ...d.summary.map((t) => el("p", {class: "lbp-text", text: t}))));
      if (d.credits.length) parts.push(section("Credits", el("dl", {class: "lbp-rows"}, ...d.credits.flatMap((c) =>
        [el("dt", {text: c.role}), el("dd", {}, nameList(c.people))]))));
      d.groups.forEach((g) => parts.push(section(g.label, nameList(g.items))));
      if (d.url) parts.push(el("a", {class: "small", href: d.url, target: "_blank", rel: "noopener noreferrer", class: "small icon-last", icon: "external", text: "View on ComicVine"}));
      cv.replaceChildren(...parts);
    };
    cvFor(i.issue_id).then((d) => show(d, 0));
  }

  function lightbox(start) {
    const shown = shownIssues();
    let n = start, seq = 0;
    const img = el("img", {alt: ""});
    const info = el("div", {class: "lb-info"});
    const panel = el("aside", {class: "lb-panel", "aria-label": "Issue details"});
    const toggle = el("button", {icon: "details", type: "button", class: "lb-toggle", "aria-pressed": "true", text: "Details",
      title: "Show or hide the details (i)", onclick: () => setPanel(dlg.classList.contains("no-panel"))});
    const dlg = el("dialog", {class: "lightbox", "aria-label": "Cover"},
      el("button", {type: "button", class: "lb-nav lb-prev", "aria-label": "Previous", icon: "left", onclick: () => go(n - 1)}),
      el("div", {class: "lb-body"}, el("div", {class: "lb-main"}, img, info), panel),
      el("button", {type: "button", class: "lb-nav lb-next", "aria-label": "Next", icon: "right", onclick: () => go(n + 1)}),
      toggle,
      el("button", {type: "button", class: "lb-close", "aria-label": "Close", icon: "close", onclick: () => dlg.close()}));
    function setPanel(on) {
      dlg.classList.toggle("no-panel", !on);
      toggle.setAttribute("aria-pressed", on ? "true" : "false");
      store.set("mad.lbdetails", on ? "1" : "0");
    }
    function go(k) {
      n = Math.max(0, Math.min(shown.length - 1, k));
      const i = shown[n], mine = ++seq;
      img.src = coverUrl(i, "large");
      img.onerror = () => { img.removeAttribute("src"); img.alt = fieldValue(i, "number") + " has no cover"; };
      info.replaceChildren(...[
        el("div", {}, el("strong", {text: V.series.name + " " + fieldValue(i, "number")}),
          el("span", {class: "muted", text: "  " + (n + 1) + " of " + shown.length})),
        el("div", {class: "small", text: V.display.cards.filter(f => f !== "number").map(f => fieldValue(i, f)).filter(Boolean).join(" · ")}),
        badgeRow(i), actions(i)].filter(Boolean));
      panelFor(i, panel, () => mine === seq && dlg.open);
      panel.scrollTop = 0;
    }
    dlg.addEventListener("keydown", (e) => {
      if (e.key === "i" && !e.ctrlKey && !e.metaKey && !e.altKey) { e.preventDefault(); return setPanel(dlg.classList.contains("no-panel")); }
      const k = {ArrowLeft: n - 1, ArrowRight: n + 1, Home: 0, End: shown.length - 1}[e.key];
      if (k !== undefined) { e.preventDefault(); go(k); }
    });
    dlg.addEventListener("click", (e) => { if (e.target === dlg) dlg.close(); });
    V.redrawBig = (i) => { if (issueKey(shown[n]) === issueKey(i)) go(n); };
    dlg.addEventListener("close", () => { V.redrawBig = null; dlg.remove(); });
    document.body.append(dlg);
    setPanel(store.get("mad.lbdetails", "1") === "1");
    dlg.showModal();
    go(n);
  }

  (async () => {
    let g;
    try {
      let st;
      [g, st, V.reading] = await Promise.all([api("/api/series/" + encodeURIComponent(id) + "/gallery"),
        api("/api/settings").catch(() => ({display: DEFAULT_DISPLAY})),
        api("/api/read/series/" + encodeURIComponent(id)).then((r) => r.reading).catch(() => ({}))]);
      V.display = st.display || DEFAULT_DISPLAY;
    } catch (e) { return body.replaceChildren(el("div", {class: "empty", text: e.message})); }
    if (V.gone) return;
    V.series = g.series; V.issues = g.issues; V.library = g.library; V.detail = g.detail;
    document.title = g.series.name + " — Bag & Board";
    drawHead(); draw(); loadTrades(); loadCollected(); loadKeys(); loadMine(); loadCredits();
  })();
  const off = on("listed", colourLists);
  colourLists();
  return () => { V.gone = true; off(); document.title = "Bag & Board"; document.querySelectorAll("dialog.lightbox, dialog.popover").forEach(d => d.close()); };
}
