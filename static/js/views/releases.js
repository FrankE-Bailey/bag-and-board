// Releases: one week at a time — this week's issues of your series, and everything else new on ComicVine.
import {el, api, notice} from "../core.js";
import {href} from "../route.js";
import {isHad, searchable} from "../fields.js";
import {openAddSeries} from "../addseries.js";
import {shiftWeek, weekLabel, fetchedNote} from "../releases.js";

const POLL_MS = 5000, POLL_MAX = 24;

export function render(root, params) {
  let week = params.week || null, timer = null, polls = 0, gone = false;
  const head = el("div", {class: "bar"});
  const note = el("div", {class: "muted small"});
  const yours = el("div", {});
  const fresh = el("div", {});
  root.append(el("div", {class: "panel"}, head, el("div", {class: "pad"}, note)),
    el("div", {class: "panel"}, el("div", {class: "bar"}, el("strong", {text: "Your series"})), yours),
    el("div", {class: "panel"}, el("div", {class: "bar"}, el("strong", {text: "New on ComicVine"})), fresh));

  const cover = (url) => url && /^https:\/\//.test(url) ? el("img", {src: url, alt: "", loading: "lazy"}) : el("div", {class: "noimg", text: "?"});

  function go(w) { location.hash = href("releases", w ? {week: w} : {}); }

  async function load() {
    clearTimeout(timer);
    let v;
    try { v = await api("/api/releases" + (week ? "?week=" + encodeURIComponent(week) : "")); }
    catch (e) { note.textContent = e.message; return; }
    if (gone) return;
    week = v.week;
    const gaveUp = v.fetching && polls >= POLL_MAX;  // stop waiting: say so and let Refresh be pressed
    head.replaceChildren(
      el("button", {type: "button", text: "‹ Previous", onclick: () => go(shiftWeek(v.week, -1))}),
      el("button", {type: "button", text: "This week", disabled: v.week === v.this_week, onclick: () => go(null)}),
      el("button", {type: "button", text: "Next ›", onclick: () => go(shiftWeek(v.week, 1))}),
      el("strong", {text: weekLabel(v.week, v.end, v.this_week)}),
      el("button", {type: "button", class: "right", text: "Refresh", disabled: v.fetching && !gaveUp, onclick: refresh}));
    note.textContent = (gaveUp ? "Still fetching from ComicVine — press Refresh to check again"
      : fetchedNote(v.fetched_at, v.fetching, v.truncated, new Date(), v.error)) +
      (v.hidden.length ? " · hiding " + v.hidden.join(", ") : "");
    drawYours(v.yours);
    drawNew(v.new, v);
    if (v.fetching && !gaveUp) { polls++; timer = setTimeout(load, POLL_MS); }
  }

  async function refresh() {
    try {
      const r = await api("/api/releases/refresh?week=" + encodeURIComponent(week), {});
      if (!r.started) notice("Already fetching this week.");
    } catch (e) { return notice(e.message); }
    polls = 0;
    load();
  }

  function drawYours(groups) {
    if (!groups.length) { yours.replaceChildren(el("div", {class: "empty", text: "None of your series has an issue out this week."})); return; }
    yours.replaceChildren(...groups.map(g => el("div", {class: "group"},
      el("div", {class: "group-head"}, el("strong", {text: g.publisher})),
      ...g.items.map(issueRow))));
  }

  function issueRow(i) {
    const label = i.series + " " + (i.annual ? "Annual " : "") + "#" + i.number;
    const acts = [];
    if (searchable(i)) {
      acts.push(el("button", {type: "button", class: "primary small", text: "Search", onclick: async (e) => {
        e.target.disabled = true;
        try {
          await api("/api/series/" + encodeURIComponent(i.comic_id) + "/search", {auto: true, smart: true, issue_ids: [i.issue_id]});
          notice("Searching for " + label + ".");
        } catch (err) { e.target.disabled = false; notice(err.message); }
      }}));
    }
    if (!isHad(i) && i.status !== "Not out yet") {
      const to = i.status === "Skipped" ? "Wanted" : "Skipped";
      acts.push(el("button", {type: "button", class: "small", text: to === "Wanted" ? "Want" : "Skip", onclick: async () => {
        try {
          await api("/api/series/" + encodeURIComponent(i.comic_id) + "/issues/status",
            {issues: [{issue_id: i.issue_id, annual: !!i.annual}], status: to});
        } catch (err) { return notice(err.message); }
        load();
      }}));
    }
    return el("div", {class: "cv-row"}, cover(i.cover_url),
      el("div", {}, el("a", {href: href("series", {id: i.comic_id}), text: label}),
        el("div", {class: "muted small", text: [i.status, i.date].filter(Boolean).join(" · ")})),
      el("div", {class: "acts-inline"}, ...acts));
  }

  function drawNew(groups, v) {
    if (!groups.length) {
      fresh.replaceChildren(el("div", {class: "empty", text: v.fetched_at == null ? "Nothing listed yet." : "Nothing else new this week."}));
      return;
    }
    fresh.replaceChildren(...groups.map(g => el("div", {class: "group"},
      el("div", {class: "group-head"}, el("strong", {text: g.publisher}), el("span", {class: "muted small", text: g.items.length + " issue" + (g.items.length === 1 ? "" : "s")}),
        g.publisher === "Unknown publisher" ? "" : el("button", {type: "button", class: "small right", text: "Hide", onclick: () => hide(g.publisher, v.hidden)})),
      ...g.items.map(newRow))));
  }

  function newRow(i) {
    const vol = i.volume;
    return el("div", {class: "cv-row"}, cover(i.cover_url),
      el("div", {}, el("strong", {text: (vol.name || "?") + " #" + (i.number || "?")}),
        el("div", {class: "muted small", text: [vol.start_year ? "(" + vol.start_year + ")" : "", i.store_date].filter(Boolean).join(" · ")})),
      el("button", {type: "button", class: "small", text: "Add series", onclick: () => openAddSeries(vol.name || "", vol)}));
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
