// Releases: one week at a time — this week's issues of your series, and everything else new,
// as a shelf of covers (the default) or a list.
import {el, api, notice, store} from "../core.js";
import {BADGE_ICONS} from "../icons.js";
import {href} from "../route.js";
import {isHad, searchable, badges} from "../fields.js";
import {openAddSeries} from "../addseries.js";
import {placeholder} from "./library.js";
import {render as renderComing} from "./coming.js";
import {shiftWeek, weekLabel, fetchedNote, earlyNote, newMeta, issueLabel, viewMode, releaseCover, coverCredit} from "../releases.js";

const POLL_MS = 5000, POLL_MAX = 24;
const MODE_KEY = "mad.releases.view", SIZE_KEY = "mad.releases.size";

function yourCover(i) {
  return "/api/cover/issue/" + encodeURIComponent(i.comic_id) + "/" + encodeURIComponent(i.issue_id) +
    "?annual=" + (i.annual ? 1 : 0) + "&size=thumb";
}

export function render(root, params) {
  if (params.coming) return renderComing(root);
  let week = params.week || null, timer = null, polls = 0, gone = false, last = null, gaveUp = false;
  let mode = viewMode(store.get(MODE_KEY, "shelf"));
  let size = Number(store.get(SIZE_KEY, "160")) || 160;
  const head = el("div", {class: "bar"});
  const note = el("div", {class: "muted small"});
  const yours = el("div", {});
  const fresh = el("div", {});
  const freshTitle = el("strong", {text: "New on ComicVine"});
  const body = el("div", {}, el("div", {class: "panel"}, el("div", {class: "bar"}, el("strong", {text: "Your series"})), yours),
    el("div", {class: "panel"}, el("div", {class: "bar"}, freshTitle), fresh));
  body.style.setProperty("--cover", size + "px");
  root.append(el("div", {class: "panel"}, head, el("div", {class: "pad"}, note)), body);

  // a release's cover, or what stands in for it when there is none or it won't load: "?" in the list, its number on the shelf
  function cover(i, instead) {
    const c = releaseCover(i);
    if (!c) return instead();
    const img = el("img", {src: c.src, title: c.title || null, alt: "", loading: "lazy", decoding: "async"});
    img.addEventListener("error", () => img.replaceWith(instead()));
    return img;
  }
  const thumb = (i) => cover(i, () => el("div", {class: "noimg", text: "?"}));
  const noCover = (i) => placeholder("#" + (i.number || "?"));

  function go(w) { location.hash = href("releases", w ? {week: w} : {}); }

  async function load() {
    clearTimeout(timer);
    let v;
    try { v = await api("/api/releases" + (week ? "?week=" + encodeURIComponent(week) : "")); }
    catch (e) { note.textContent = e.message; return; }
    if (gone) return;
    last = v;
    week = v.week;
    gaveUp = v.fetching && polls >= POLL_MAX;  // stop waiting: say so and let Refresh be pressed
    note.textContent = (gaveUp ? "Still fetching from ComicVine — press Refresh to check again"
      : fetchedNote(v.fetched_at, v.fetching, v.truncated, new Date(), v.error)) + earlyNote(v) + coverCredit(v) +
      (v.hidden.length ? " · hiding " + v.hidden.join(", ") : "");
    draw();
    if (v.fetching && !gaveUp) { polls++; timer = setTimeout(load, POLL_MS); }
  }

  function drawHead() {
    const v = last;
    const pick = (m, text) => el("button", {type: "button", icon: m === "shelf" ? "dashboard" : "lists", text, "aria-pressed": mode === m ? "true" : "false",
      class: mode === m ? "primary" : null, onclick: () => { mode = m; store.set(MODE_KEY, m); draw(); }});
    const slider = mode !== "shelf" ? "" : el("input", {type: "range", min: 110, max: 300, step: 10, value: size, "aria-label": "Cover size",
      oninput: (e) => { size = +e.target.value; store.set(SIZE_KEY, String(size)); body.style.setProperty("--cover", size + "px"); }});
    head.replaceChildren(
      el("button", {type: "button", icon: "left", text: "Previous", onclick: () => go(shiftWeek(v.week, -1))}),
      el("button", {type: "button", icon: "releases", text: "This week", disabled: v.week === v.this_week, onclick: () => go(null)}),
      el("button", {type: "button", class: "icon-last", icon: "right", text: "Next", onclick: () => go(shiftWeek(v.week, 1))}),
      el("a", {class: "button", icon: "history", href: href("releases", {coming: 1}), text: "Coming up", title: "When the next issue of each of your series is due"}),
      el("strong", {text: weekLabel(v.week, v.end, v.this_week)}),
      el("span", {class: "right acts-inline"}, slider, pick("shelf", "Shelf"), pick("list", "List"),
        el("button", {icon: "retry", type: "button", text: "Refresh", disabled: v.fetching && !gaveUp, onclick: refresh})));
  }

  function draw() {
    if (!last) return;
    drawHead();
    drawYours(last.yours);
    drawNew(last.new, last);
  }

  async function refresh() {
    try {
      const r = await api("/api/releases/refresh?week=" + encodeURIComponent(week), {});
      if (!r.started) notice("Already fetching this week.");
    } catch (e) { return notice(e.message); }
    polls = 0;
    load();
  }

  /* ---------- an issue's actions, the same in both layouts ---------- */
  function actions(i) {
    const acts = [];
    if (searchable(i)) {
      acts.push(el("button", {icon: "search", type: "button", class: "primary small", text: "Search", onclick: async (e) => {
        e.stopPropagation();
        e.target.disabled = true;
        try {
          await api("/api/series/" + encodeURIComponent(i.comic_id) + "/search", {auto: true, smart: true, issue_ids: [i.issue_id]});
          notice("Searching for " + issueLabel(i) + ".");
        } catch (err) { e.target.disabled = false; notice(err.message); }
      }}));
    }
    if (!isHad(i) && i.status !== "Not out yet" && i.issue_id) {  // an announced one has no ComicVine issue to mark yet
      const to = i.status === "Skipped" ? "Wanted" : "Skipped";
      acts.push(el("button", {type: "button", class: "small", icon: to === "Wanted" ? "wanted" : "skip", text: to === "Wanted" ? "Want" : "Skip", onclick: async (e) => {
        e.stopPropagation();
        try {
          await api("/api/series/" + encodeURIComponent(i.comic_id) + "/issues/status",
            {issues: [{issue_id: i.issue_id, annual: !!i.annual}], status: to});
        } catch (err) { return notice(err.message); }
        load();
      }}));
    }
    return acts;
  }

  const groupBlock = (g, extra, items) => el("div", {class: "group"},
    el("div", {class: "group-head"}, el("strong", {text: g.publisher}), ...extra), items);
  const layout = (items, card, row) => mode === "shelf" ? el("div", {class: "igrid"}, ...items.map(card)) : el("div", {}, ...items.map(row));

  /* ---------- Your series ---------- */
  function drawYours(groups) {
    if (!groups.length) { yours.replaceChildren(el("div", {class: "empty", text: "None of your series has an issue out this week."})); return; }
    yours.replaceChildren(...groups.map(g => groupBlock(g, [], layout(g.items, yourCard, yourRow))));
  }

  function yourRow(i) {
    return el("div", {class: "cv-row"}, thumb(i),
      el("div", {}, el("a", {href: href("series", {id: i.comic_id}), text: issueLabel(i)}),
        el("div", {class: "muted small", text: [i.status, i.date, i.issue_id ? "" : "not on ComicVine yet"].filter(Boolean).join(" · ")})),
      el("div", {class: "acts-inline"}, ...actions(i)));
  }

  function yourCard(i) {
    let img = i.issue_id ? null : cover(i, () => noCover(i));
    if (i.issue_id) {
      img = el("img", {src: yourCover(i), alt: "", loading: "lazy", decoding: "async"});
      img.addEventListener("error", () => img.replaceWith(noCover(i)));
    }
    const open = () => { location.hash = href("series", {id: i.comic_id}); };
    return el("div", {class: "icard" + (isHad(i) ? "" : " faded"), tabindex: 0, role: "link", "aria-label": issueLabel(i) + " — " + i.status,
                      onclick: open, onkeydown: (e) => { if (e.key === "Enter" && e.target === e.currentTarget) open(); }},
      el("div", {class: "cover"}, img),
      el("div", {class: "cap"}, el("div", {class: "title small", text: issueLabel(i)}),
        el("div", {class: "muted small", text: i.date || ""}),
        el("div", {class: "badges"}, ...badges(i).map(b => el("span", {class: "badge " + b.cls, icon: BADGE_ICONS[b.cls], text: b.text}))),
        el("div", {class: "acts-inline"}, ...actions(i))));
  }

  /* ---------- everything else ---------- */
  function drawNew(groups, v) {
    freshTitle.textContent = v.early ? "Everything else" : "New on ComicVine";
    if (!groups.length) {
      fresh.replaceChildren(el("div", {class: "empty", text: v.fetched_at == null ? "Nothing listed yet." : "Nothing else new this week."}));
      return;
    }
    fresh.replaceChildren(...groups.map(g => groupBlock(g,
      [el("span", {class: "muted small", text: g.items.length + " issue" + (g.items.length === 1 ? "" : "s")}),
       g.publisher === "Unknown publisher" ? "" : el("button", {icon: "hide", type: "button", class: "small right", text: "Hide", onclick: () => hide(g.publisher, v.hidden)})],
      layout(g.items, newCard, newRow))));
  }

  const addBtn = (i) => el("button", {icon: "add", type: "button", class: "small", text: "Add series", onclick: () => openAddSeries(i.volume.name || "", i.volume.volume_id ? i.volume : null)});

  function newRow(i) {
    return el("div", {class: "cv-row"}, thumb(i),
      el("div", {}, el("strong", {text: issueLabel(i)}), el("div", {class: "muted small", text: newMeta(i)})),
      addBtn(i));
  }

  function newCard(i) {
    return el("div", {class: "icard"},
      el("div", {class: "cover"}, cover(i, () => noCover(i))),
      el("div", {class: "cap"}, el("div", {class: "title small", text: issueLabel(i)}),
        el("div", {class: "muted small", text: newMeta(i)}),
        el("div", {class: "acts-inline"}, addBtn(i))));
  }

  async function hide(publisher, hidden) {
    try { await api("/api/settings", {releases_hidden_publishers: [...hidden, publisher]}); }
    catch (e) { return notice(e.message); }
    notice("Hiding " + publisher + ". Show it again in Settings.");
    load();
  }

  load();
  return () => { gone = true; clearTimeout(timer); };
}
