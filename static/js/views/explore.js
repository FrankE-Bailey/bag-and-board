// Explore: look up comics by creator, character, team, story arc or first appearance, from the ComicVine data the app keeps,
// sorted into what the library has, wants, skips, and doesn't have in the catalogue.
import {pictureUrl} from "../images.js";
import {el, api, agoEl, notice} from "../core.js";
import {wantResult} from "../lists-model.js";
import {href} from "../route.js";
import {TABS, ROLE_CHIPS, statusLines, roleText, newViewState, setOpen, roleMatches, rolesNote, truncatedNote, countText, bySeries, missingBySeries, pressText, MORE_TEXT, stubLabel}
  from "../explore.js";
import {GROUP_ICONS} from "../icons.js";
import {openAddSeries} from "../addseries.js";
import {franchiseList, franchisePage} from "./franchise-pages.js";

const GROUP_NAMES = {have: "Have", wanted: "Wanted", skipped: "Skipped", missing: "Not in catalogue"};
const KIND_NAMES = {person: "creator", character: "character", team: "team", arc: "story arc"};
const TAB_ICONS = {creators: "edit", characters: "person", teams: "team", arcs: "lists", franchises: "franchise", firsts: "best"};
const https = (u) => typeof u === "string" && /^https:\/\//.test(u);
const plural = (n, w) => n + " " + w + (n === 1 ? "" : "s");

export function render(root, params) {
  let gone = false;
  const timers = new Set();
  const later = (fn, ms) => { const t = setTimeout(() => { timers.delete(t); if (!gone) fn(); }, ms); timers.add(t); return t; };
  const kind = params.kind, id = params.id;
  const tab = kind === "franchise" ? "franchises" : kind ? (TABS.find((t) => t[2] === kind) || TABS[0])[0] : (TABS.some((t) => t[0] === params.tab) ? params.tab : "creators");
  const tabBar = el("div", {class: "bar ex-tabs"}, ...TABS.map(([key, label]) =>
    el("a", {href: href("explore", {tab: key}), class: "ex-tab" + (key === tab ? " on" : ""), icon: TAB_ICONS[key], text: label})));
  const body = el("div", {class: "pad ex-body"}, el("div", {class: "muted", text: "Loading…"}));
  const foot = el("div", {class: "pad small muted ex-foot"});
  root.append(el("section", {class: "panel explore"}, tabBar, body, foot));

  // follow a background job: show what it says while it runs or waits, then call done
  function follow(job, line, done) {
    const tick = async () => {
      let j;
      try { j = await api("/api/jobs/" + encodeURIComponent(job)); }
      catch (e) { line.textContent = e.message; return; }
      if (gone) return;
      if (j.state === "done") return done(j);
      if (j.state === "failed") { line.textContent = j.message || "That didn't work."; return; }
      line.textContent = j.state === "waiting" && j.message ? j.message : "Fetching from ComicVine…";
      later(tick, 2000);
    };
    tick();
  }
  async function startJob(path, line, done) {
    line.textContent = "Starting…";
    try { follow((await api(path, {})).job, line, done); }
    catch (e) { line.textContent = e.message; }
  }
  const put = (...kids) => body.replaceChildren(...kids.filter((k) => k != null));

  /* ---------- the tabs: find something ---------- */
  function entityLink(r) { return el("a", {href: href("explore", {kind: r.kind, id: r.entity_id}), text: r.name || ("ComicVine " + r.entity_id)}); }

  function searchTab() {
    const k = TABS.find((t) => t[0] === tab)[2];
    const box = el("input", {type: "search", placeholder: "Search " + TABS.find((t) => t[0] === tab)[1].toLowerCase() + " by name",
                             "aria-label": "Search by name", class: "wide"});
    const out = el("div", {class: "ex-results"});
    const status = el("div", {class: "muted small"});
    const cvBtn = el("button", {icon: "search", type: "button", text: "Search ComicVine (1 request)", disabled: true, onclick: async () => {
      cvBtn.disabled = true; status.textContent = "Searching ComicVine…";
      try {
        const r = await api("/api/explore/search-cv", {q: box.value.trim(), kind: k});
        status.textContent = r.results.length ? plural(r.results.length, "result") + " from ComicVine" : "ComicVine found nothing by that name.";
        out.replaceChildren(...r.results.map((x) => el("div", {class: "ex-row"},
          pictureUrl(x.image_url) ? el("img", {class: "ex-thumb", src: pictureUrl(x.image_url), alt: "", loading: "lazy", decoding: "async"}) : null,
          el("div", {}, entityLink(x), " ", el("span", {class: "badge", text: KIND_NAMES[x.kind] || x.kind}),
            el("div", {class: "muted small", text: [countText(x.issue_count), x.deck].filter(Boolean).join(" · ")})))));
      } catch (e) { status.textContent = e.message; }
      cvBtn.disabled = box.value.trim().length < 2;
    }});
    let seq = 0, timer = null;
    box.addEventListener("input", () => {
      const q = box.value.trim();
      cvBtn.disabled = q.length < 2;
      clearTimeout(timer);
      if (q.length < 2) { out.replaceChildren(); status.textContent = q.length ? "Type at least 2 letters." : ""; return; }
      const mine = ++seq;
      timer = setTimeout(async () => {
        try {
          const r = await api("/api/explore/search?kind=" + encodeURIComponent(k) + "&q=" + encodeURIComponent(q));
          if (gone || mine !== seq) return;
          status.textContent = r.results.length ? "" : "Nothing known here by that name yet. Search ComicVine to find it.";
          out.replaceChildren(...r.results.map((x) => el("div", {class: "ex-row"},
            el("div", {}, entityLink(x),
              el("div", {class: "muted small", text: [x.issue_count ? plural(x.issue_count, "issue") : "", x.library_count ? x.library_count + " in your library" : "",
                                                      x.fetched ? "" : "not fetched yet"].filter(Boolean).join(" · ")})))));
        } catch (e) { if (mine === seq) status.textContent = e.message; }
      }, 200);
    });
    cleanups.push(() => clearTimeout(timer));
    put(el("div", {class: "bar flush"}, box, cvBtn), status, out);
    box.focus();
  }

  async function firstsTab() {
    const sel = el("select", {"aria-label": "Show first appearances of", onchange: () => load(sel.value)},
      ...[["", "Everyone"], ...TABS.filter((t) => t[2]).map((t) => [t[2], t[1]])].map(([v, t]) => el("option", {value: v, text: t})));
    const list = el("div", {});
    put(el("div", {class: "bar flush"}, el("span", {class: "muted small", text: "Characters, teams and more, by the issue they first appeared in:"}), sel), list);
    async function load(k) {
      list.replaceChildren(el("div", {class: "muted", text: "Loading…"}));
      let r;
      try { r = await api("/api/explore/firsts" + (k ? "?kind=" + encodeURIComponent(k) : "")); }
      catch (e) { list.replaceChildren(el("div", {class: "empty", text: e.message})); return; }
      if (gone) return;
      if (!r.firsts.length) { list.replaceChildren(el("div", {class: "empty", text: "No first appearances known yet. They fill in as ComicVine's details are fetched."})); return; }
      list.replaceChildren(...["have", "wanted", "skipped"].map((g) => {
        const rows = r.firsts.filter((f) => f.group === g);
        if (!rows.length) return null;
        return el("details", {class: "ex-group " + g, open: g !== "skipped"},
          el("summary", {text: GROUP_NAMES[g] + " (" + rows.length + ")"}),
          el("div", {class: "ex-cols"}, ...rows.map((f) => el("div", {class: "ex-row"},
            entityLink(f), " ", el("span", {class: "badge", text: KIND_NAMES[f.kind] || f.kind}),
            el("span", {class: "muted small", text: " first appeared in "}),
            f.comic_id ? el("a", {href: href("series", {id: f.comic_id}), text: (f.series || "?") + " #" + (f.number == null ? "?" : f.number)})
                       : el("span", {text: (f.series || "?") + " #" + (f.number == null ? "?" : f.number)})))));
      }).filter((x) => x != null));
    }
    load("");
  }

  /* ---------- an entity: a creator, character or team ---------- */
  function notKnown(path, label, reload) {
    const line = el("div", {class: "muted small"});
    const b = el("button", {icon: "get", type: "button", class: "primary", text: "Fetch from ComicVine (1 request)", onclick: () => {
      b.disabled = true;
      startJob(path, line, () => reload(true));
    }});
    put(el("h2", {text: "Not known here yet"}), el("p", {class: "muted", text: "This " + label + " isn't in the app's database yet."}),
        el("div", {class: "acts-inline"}, b), line);
  }

  function header(e, fallback) {
    return el("div", {class: "ex-head"},
      pictureUrl(e.image_url) ? el("img", {class: "ex-img", src: pictureUrl(e.image_url), alt: "", loading: "lazy", decoding: "async"}) : null,
      el("div", {},
        el("h2", {text: e.name || fallback}),
        https(e.site_url) ? el("a", {href: e.site_url, target: "_blank", rel: "noopener noreferrer", text: "On ComicVine"}) : null));
  }

  const viewState = newViewState();  // kept across rebuilds: the chip, which groups are open
  async function entityPage(fetchedNow) {
    let v;
    try { v = await api("/api/explore/entity/" + encodeURIComponent(kind) + "/" + encodeURIComponent(id)); }
    catch (e) {
      if (gone) return;
      if (e.status === 404) return notKnown("/api/explore/entity/" + encodeURIComponent(kind) + "/" + encodeURIComponent(id) + "/fetch", KIND_NAMES[kind] || "entry", entityPage);
      return put(el("div", {class: "empty", text: e.message}));
    }
    if (gone) return;
    const e = v.entity;
    const line = el("div", {class: "muted small ex-job"});
    const refresh = () => {
      refreshBtn.disabled = true;
      startJob("/api/explore/entity/" + encodeURIComponent(kind) + "/" + encodeURIComponent(id) + "/fetch", line, () => entityPage(true));
    };
    const refreshBtn = el("button", {icon: "retry", type: "button", class: "small", text: "Refresh", onclick: refresh});
    const trunc = truncatedNote(e, v.truncated);
    const info = el("div", {class: "muted small"},
      e.issue_count != null ? "ComicVine lists " + plural(e.issue_count, "issue") : "Not fetched from ComicVine yet",
      e.fetched_at ? " · fetched " : null, e.fetched_at ? agoEl(e.fetched_at) : null, " · ", refreshBtn,
      trunc ? el("div", {text: trunc}) : null,
      e.cv_error ? el("div", {class: "st-failed", text: "Last fetch failed: " + e.cv_error}) : null);

    const VS = viewState;
    const groupsBox = el("div", {class: "ex-groups"});
    const mline = el("div", {class: "muted small"});  // the stubs job's progress: kept when the groups are redrawn
    const chipBar = kind === "person" ? el("div", {class: "ex-chips"}) : null;
    const note = kind === "person" ? rolesNote(v.groups) : "";

    const seriesBox = el("div", {class: "ex-series"},
      el("h3", {text: "Series in your library"}),
      v.series.length ? el("div", {class: "ex-serieslist"}, ...v.series.map((s) =>
        el("a", {class: "badge", href: href("series", {id: s.comic_id}),
                 text: (s.name || "?") + (s.year ? " (" + s.year + ")" : "") + " · " + plural(s.count, "issue")})))
        : el("div", {class: "muted small", text: "None yet."}),
      el("div", {class: "muted small", text: "This is a count per series. Roles and the issue list come from the groups below."}));

    function drawChips() {
      if (!chipBar) return;
      chipBar.replaceChildren(...ROLE_CHIPS.map(([key, label]) => el("button", {type: "button", class: "chip" + (key === VS.chip ? " on" : ""), text: label,
        onclick: () => { VS.chip = key; drawChips(); drawGroups(); }})));
    }
    function seriesBlock(sg) {
      return el("div", {class: "ex-sgroup"},
        el("a", {href: href("series", {id: sg.comic_id}), text: (sg.series || "?") + (sg.year ? " (" + sg.year + ")" : "")}),
        el("span", {class: "muted small", text: " · " + plural(sg.rows.length, "issue")}),
        el("div", {class: "ex-nums"}, ...sg.rows.map((r) =>
          el("a", {class: "badge" + (kind === "person" && r.roles == null ? " norole" : ""), href: href("series", {id: r.comic_id}),
                   title: kind === "person" ? roleText(r.roles) : "",
                   text: (r.annual ? "Annual " : "#") + (r.number == null ? "?" : r.number)}))));
    }
    function drawGroups() {
      const shown = {};
      for (const g of ["have", "wanted", "skipped"]) shown[g] = v.groups[g].filter((r) => roleMatches(r.roles, VS.chip));
      const parts = ["have", "wanted", "skipped"].map((g) => el("details", {class: "ex-group " + g, open: VS.open[g],
        ontoggle: (ev) => setOpen(VS, g, ev.target.open)},
        el("summary", {text: GROUP_NAMES[g] + " (" + shown[g].length + ")"}),
        shown[g].length ? el("div", {class: "ex-cols"}, ...bySeries(shown[g]).map(seriesBlock)) : el("div", {class: "muted small", text: "None."})));
      parts.push(missingGroup());
      groupsBox.replaceChildren(...parts.flat().filter((x) => x != null));
    }
    function missingGroup() {
      const missing = v.groups.missing, n = missing.length;
      const m = missingBySeries(missing);
      const open = el("details", {class: "ex-group missing", open: VS.showMissing},
        el("summary", {text: GROUP_NAMES.missing + " (" + n + ")"}));
      if (VS.chip !== "any") { open.append(el("div", {class: "muted small", text: "Issues outside your catalogue have no roles yet. Choose Any to see them."})); return open; }
      if (!n) { open.append(el("div", {class: "muted small", text: "None."})); return open; }
      const stubs = () => startJob("/api/explore/entity/" + encodeURIComponent(kind) + "/" + encodeURIComponent(id) + "/stubs", mline, () => entityPage(true));
      if (!VS.showMissing) {
        open.append(el("div", {class: "muted small"}, plural(n, "issue") + " · ",
          el("button", {type: "button", class: "small", icon: "details", text: m.unfetched ? "Show (" + pressText(m.unfetched) + ")" : "Show", onclick: () => {
            VS.showMissing = true;
            drawGroups();
            if (m.unfetched) stubs();
          }})), mline);
        return open;
      }
      open.open = true;
      const moreBtn = m.unfetched ? el("button", {type: "button", class: "small", icon: "get", text: MORE_TEXT, onclick: () => { moreBtn.disabled = true; stubs(); }}) : null;
      open.append(mline, el("div", {class: "ex-cols"}, ...m.series.map((s) => el("div", {class: "ex-sgroup"},
        el("strong", {text: s.name || "?"}), el("span", {class: "muted small", text: " · " + plural(s.rows.length, "issue") + " "}),
        s.volume_id != null ? el("button", {icon: "add", type: "button", class: "small", text: "Add series", onclick: () => openAddSeries(s.name || "", {volume_id: s.volume_id, name: s.name || ""})}) : null,
        el("div", {class: "ex-nums"}, ...s.rows.map((r) => el("span", {class: "badge", title: stubLabel(r.stub),
          text: r.stub.number != null ? "#" + r.stub.number : "no number"})))))));
      if (m.unknown && !m.unfetched) open.append(el("div", {class: "muted small", text: plural(m.unknown, "issue") + " ComicVine gave no details for"}));
      if (moreBtn) open.append(el("div", {class: "muted small"}, plural(m.unfetched, "issue") + " not fetched yet · ", moreBtn));
      return open;
    }
    put(header(e, "ComicVine " + id), info, line, note ? el("div", {class: "muted small"}, note) : null, seriesBox, chipBar, groupsBox);
    drawChips(); drawGroups();
    if (!fetchedNow && (e.fetched_at == null || v.stale)) { refreshBtn.disabled = true; startJob("/api/explore/entity/" + encodeURIComponent(kind) + "/" + encodeURIComponent(id) + "/fetch", line, () => entityPage(true)); }
  }

  /* ---------- a story arc ---------- */
  async function arcPage(fetchedNow) {
    let v;
    try { v = await api("/api/explore/arc/" + encodeURIComponent(id)); }
    catch (e) {
      if (gone) return;
      if (e.status === 404) return notKnown("/api/explore/arc/" + encodeURIComponent(id) + "/fetch", "story arc", arcPage);
      return put(el("div", {class: "empty", text: e.message}));
    }
    if (gone) return;
    const a = v.arc || {};
    const line = el("div", {class: "muted small ex-job"});
    const refreshBtn = el("button", {icon: "retry", type: "button", class: "small", text: "Refresh", onclick: () => {
      refreshBtn.disabled = true; startJob("/api/explore/arc/" + encodeURIComponent(id) + "/fetch", line, () => arcPage(true));
    }});
    const counts = {};
    for (const m of v.members) counts[m.group] = (counts[m.group] || 0) + 1;
    const missing = v.members.filter((m) => m.group === "missing" && m.series == null && m.number == null).length;
    const stubsLine = el("div", {class: "muted small"});
    const stubsBtn = missing ? el("button", {type: "button", class: "small", icon: "get", text: "Get details (" + pressText(missing) + ")", onclick: () => {
      stubsBtn.disabled = true;
      startJob("/api/explore/entity/arc/" + encodeURIComponent(id) + "/stubs", stubsLine, () => arcPage(true));
    }}) : null;
    const wantLine = el("span", {class: "muted small"});
    const lacking = (counts.skipped || 0) + (counts.missing || 0);
    const wantBtn = el("button", {icon: "wanted", type: "button", class: "small", text: "Want missing", disabled: !lacking,
      title: "Every issue of the arc you don't have becomes Wanted; a series it needs is added (its other issues Skipped)",
      onclick: () => {
        wantBtn.disabled = true;
        startJob("/api/explore/arc/" + encodeURIComponent(id) + "/want", wantLine, (j) => { notice(wantResult(j.result)); arcPage(true); });
      }});
    const keepBtn = el("button", {icon: "lists", type: "button", class: "small", text: "Keep as a reading list", onclick: async () => {
      keepBtn.disabled = true;
      try { location.hash = href("lists", {id: String((await api("/api/explore/arc/" + encodeURIComponent(id) + "/keep", {})).list_id)}); }
      catch (e) { keepBtn.disabled = false; notice(e.message); }
    }});
    put(header(a, "Story arc " + id),
      el("div", {class: "muted small"}, a.issue_count != null ? "ComicVine lists " + plural(a.issue_count, "issue") : "Not fetched from ComicVine yet",
        a.fetched_at ? " · fetched " : null, a.fetched_at ? agoEl(a.fetched_at) : null, " · ", refreshBtn),
      line,
      el("div", {class: "acts-inline"}, wantBtn, keepBtn, wantLine),
      stubsBtn ? el("div", {class: "acts-inline"}, stubsBtn, stubsLine) : null,
      el("div", {class: "muted small", text: v.order === "comicvine" ? "ComicVine order" : "Ordered by cover date (not fetched from ComicVine yet)"}),
      el("div", {class: "muted small", text: ["have", "wanted", "skipped", "missing"].filter((g) => counts[g]).map((g) => GROUP_NAMES[g] + " " + counts[g]).join(" · ")}),
      el("ol", {class: "ex-arc"}, ...v.members.map((m) => el("li", {class: "ex-member " + m.group},
        el("span", {class: "badge " + (m.group === "wanted" ? "wanted" : ""), icon: GROUP_ICONS[m.group], text: GROUP_NAMES[m.group] || m.group}), " ",
        m.comic_id ? el("a", {href: href("series", {id: m.comic_id}), text: (m.series || "?") + " #" + (m.number == null ? "?" : m.number)})
                   : el("span", {text: m.series || m.number != null ? (m.series || "?") + " #" + (m.number == null ? "?" : m.number) : "no details"}),
        m.cover_date ? el("span", {class: "muted small", text: " · " + m.cover_date}) : null))));
    if (!fetchedNow && (a.fetched_at == null || v.stale)) { refreshBtn.disabled = true; startJob("/api/explore/arc/" + encodeURIComponent(id) + "/fetch", line, () => arcPage(true)); }
  }

  const cleanups = [];
  function loadStatus() {
    api("/api/explore/status").then((s) => { if (!gone) foot.replaceChildren(...statusLines(s).map((t) => el("div", {text: t}))); })
      .catch(() => { if (!gone) foot.replaceChildren(); })
      .finally(() => { if (!gone) later(loadStatus, 30000); });
  }
  loadStatus();
  if (kind === "franchise" && id) franchisePage(body, id, () => gone);
  else if (tab === "franchises") franchiseList(body, () => gone);
  else if (kind && id) (kind === "arc" ? arcPage : entityPage)(false);
  else if (tab === "firsts") firstsTab();
  else searchTab();

  return () => {
    gone = true;
    for (const t of timers) clearTimeout(t);
    for (const c of cleanups) c();
  };
}
