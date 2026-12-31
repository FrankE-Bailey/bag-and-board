// The finder: Wanted, All missing and Upgrade to digital. The series table, a series' search and its results.
// Moved here from the old single page; what it does is unchanged.
import {el, api, store, app, on, emit, notice, relabel} from "./core.js";
import {size, day, nothingFound, hiddenLine, cancelledLine} from "./format.js";
import {href} from "./route.js";
import {formatWhy} from "./rules.js";
import {badge, issueLabel} from "./trades.js";
import {autoLine, previewLines} from "./auto-model.js";

const MODES = ["wanted", "all", "upgrade", "find-variants", "better-copies"];
// the finder's views by the search mode the server knows them as
const API_MODE = {wanted: "wanted", all: "all", upgrade: "upgrade", "find-variants": "variants", "better-copies": "damaged"};
// what the filter box says: each view is drawn afresh, so it's kept here between them (a reload clears it)
const MODE_ICONS = {wanted: "wanted", all: "missing", upgrade: "upgrade", "find-variants": "variant"};
let kept = "";

export function render(root, params) {
  const S = {mode: MODES.includes(params.view) ? params.view : "wanted", series: [], sort: "name", dir: 1, filter: kept,
             current: null, job: null, jobTimer: null, lastJob: null, picks: new Set(), expanded: new Set(),
             auto: store.get("mad.auto", "") === "1", smart: store.get("mad.smart", "1") === "1",
             libTimer: null, libWas: null, libLoaded: 0, gone: false, timers: new Set(), skipped: new Set()};
  const later = (fn, ms) => { const t = setTimeout(() => { S.timers.delete(t); if (!S.gone) fn(); }, ms); S.timers.add(t); return t; };
  store.set("mad.mode", S.mode);
  const V = S.mode === "find-variants", mode = API_MODE[S.mode], D = S.mode === "better-copies", fromLib = S.mode === "upgrade" || V || D;

  /* ---------- the view's markup ---------- */
  const modeBtn = (m, text, title) => el("button", {type: "button", icon: MODE_ICONS[m], class: S.mode === m ? "on" : "", title,
    onclick: () => { location.hash = href(m); }, text});
  const countEl = el("span", {class: "muted small"});
  const libstat = el("span", {class: "muted small", title: "The library index: every comic file in the library, matched to its issue; one page of each is measured (digital pages are about 3056 px tall)"});
  const filter = el("input", {type: "search", placeholder: "Filter series or publisher", "aria-label": "Filter", value: S.filter,
                              oninput: (e) => { S.filter = kept = e.target.value; renderSeries(); }});
  const auto = el("input", {type: "checkbox", onchange: (e) => { S.auto = e.target.checked; store.set("mad.auto", S.auto ? "1" : ""); }});
  auto.checked = S.auto;
  const smart = el("input", {type: "checkbox", onchange: (e) => { S.smart = e.target.checked; store.set("mad.smart", S.smart ? "1" : "0"); }});
  smart.checked = S.smart;
  const th = (key, text, cls) => el("th", {class: cls || null, "data-sort": key || null, text,
    onclick: key ? () => {
      if (S.sort === key) S.dir = -S.dir; else { S.sort = key; S.dir = (key === "missing" || key === "wanted") ? -1 : 1; }
      renderSeries();
    } : null});
  // Wanted only: when automatic search runs next, what its last run did, and what the next would search
  const autoText = el("span", {}), autoList = el("ul", {class: "small"});
  const runNow = el("button", {icon: "bolt", type: "button", class: "small", text: "Run now", title: "Search the issues below now, as an automatic run (downloads within today's limit)",
    onclick: async () => {
      runNow.disabled = true;
      try { showAuto(await api("/api/auto/run", {})); }
      catch (e) { notice(e.message, "error"); }
      runNow.disabled = false;
    }});
  const autoBox = S.mode === "wanted" ? el("div", {class: "auto-line muted small", hidden: true}, autoText, " ", runNow,
    " ", el("a", {class: "button small", icon: "history", href: href("auto-log"), text: "Download log"}),
    el("details", {}, el("summary", {text: "What the next run searches"}), autoList)) : null;
  function showAuto(st) {
    autoBox.hidden = false;
    autoText.textContent = autoLine(st, Date.now());
    runNow.hidden = st.busy;
    const lines = previewLines(st);
    autoList.replaceChildren(...(lines.length ? lines : ["Nothing: every Wanted issue was searched recently, or isn't out yet."])
      .map((t) => el("li", {text: t})));
  }
  async function loadAuto() {
    if (!autoBox) return;
    try { showAuto(await api("/api/auto")); } catch (e) { autoBox.hidden = true; }
    later(loadAuto, 60000);
  }
  const tbody = el("tbody", {});
  const detailBox = el("section", {class: "panel detail"},
    el("div", {class: "empty", icon: V ? "big-variant" : "big-search", text: V ? "Click a series to search for variant covers of the issues you have." : D ? "Click a series to search for better copies of its damaged comics. A sound copy replaces the damaged one, which goes to the Recycle Bin." : "Click a series to search AirDC++ for its missing issues."}));
  root.append(el("div", {class: "finder"},
    el("section", {class: "panel"},
      autoBox,
      el("div", {class: "bar"},
        el("div", {class: "toggle", role: "group", "aria-label": "Which issues count as missing"},
          modeBtn("wanted", "Wanted only"), modeBtn("all", "All missing"),
          modeBtn("upgrade", "Upgrade to digital", "Issues you have as scans (pages under 2000 px tall) that a digital release could replace. The replaced scan goes to the Recycle Bin."),
          modeBtn("find-variants", "Variant covers", "Issues you have: search for their variant covers that aren't in the library yet. They're filed in the series' Variants folder.")),
        filter,
        el("label", {class: "small", title: "When a search finishes, queue each issue's best pick: the highest total of the point rules in Settings, ties to the larger file. Trades are never picked."}, auto, V ? " Auto-download new variants" : " Auto-download best"),
        el("label", {class: "small", title: "Smart Search: when a search's results also match other issues in this search, use them and skip those issues' own searches. Far fewer searches, but an issue filled this way only sees what came back for another issue's search."}, smart, " Smart Search"),
        countEl, libstat),
      el("div", {class: "scroll"},
        el("table", {},
          el("thead", {}, el("tr", {},
            th("name", "Series"), th("publisher", "Publisher"), th(null, "Have", "n"),
            th("missing", S.mode === "upgrade" ? "Scans" : V ? "Issues" : D ? "Damaged" : "Missing", "n"), th("wanted", fromLib ? "" : "Wanted", "n"))),
          tbody))),
    detailBox));

  /* ---------- health ---------- */
  function buttons() {
    root.querySelectorAll("[data-needs-airdc]").forEach(b => { b.disabled = !app.airdcOk || (b.dataset.needsPicks !== undefined && !S.picks.size); });
  }
  const offs = [on("health", buttons), on("restart", () => { if (S.job) loseJob(); }),
                on("filed", () => later(loadSeries, 20000))];  // give the library index time to see the filed file

  /* ---------- series list ---------- */
  function what() { return S.mode === "upgrade" ? "scans to upgrade" : D ? "damaged comics" : V ? "issues to find variant covers of" : "missing issues"; }
  async function libStatus() {
    let wait = 60000;
    try {
      const l = await api("/api/library");
      const n = (x) => Number(x).toLocaleString();
      if (l.state === "running") {
        libstat.textContent = "Library index: " + n(l.done) + " of " + n(l.total) + " files read";
        wait = 5000;
        if (fromLib && Date.now() - (S.libLoaded || 0) > 30000) { S.libLoaded = Date.now(); loadSeries(); }
      } else if (l.state === "done" || (l.state === "idle" && l.files)) {
        libstat.textContent = n(l.files) + " files · " + n(l.unmatched) + " unmatched · " + n(l.upgradable) + " scans could be upgraded";
        if (S.libWas === "running" && fromLib) loadSeries();
      } else {
        libstat.textContent = l.error ? "Library index failed: " + l.error : "";
      }
      S.libWas = l.state;
    } catch (e) { libstat.textContent = ""; }
    S.libTimer = later(libStatus, wait);
  }
  async function loadSeries() {
    try { S.series = (await api("/api/series?mode=" + mode)).series; }
    catch (e) { S.series = []; countEl.textContent = e.message; return renderSeries(e.message); }
    if (!S.gone) renderSeries();
  }
  function renderSeries(err) {
    const f = S.filter.toLowerCase();
    const rows = S.series.filter(s => !f || (s.name || "").toLowerCase().includes(f) || (s.publisher || "").toLowerCase().includes(f));
    const k = S.sort;
    rows.sort((a, b) => {
      const x = a[k], y = b[k];
      const c = typeof x === "number" ? x - y : String(x || "").localeCompare(String(y || ""), undefined, {sensitivity: "base"});
      return c * S.dir || String(a.name).localeCompare(String(b.name));
    });
    tbody.replaceChildren();
    for (const s of rows) {
      tbody.append(el("tr", {class: S.current && S.current.comic_id === s.comic_id ? "cur" : "", onclick: () => openSeries(s)},
        el("td", {}, el("span", {text: s.name}), " ", el("span", {class: "muted small", text: s.year ? "(" + s.year + ")" : ""}),
          badge(s.format) ? el("span", {class: "badge fmt", text: badge(s.format)}) : null),
        el("td", {class: "muted", text: s.publisher || ""}),
        el("td", {class: "n muted", text: s.have + "/" + s.total}),
        el("td", {class: "n", text: s.missing}),
        el("td", {class: "n", text: fromLib ? "" : s.wanted})));
    }
    if (!err) countEl.textContent = rows.length + " series";
  }

  /* ---------- detail / search ---------- */
  function detail(...kids) { detailBox.replaceChildren(...kids); }
  // only: issue ids asked for by name (the gallery's Search button): searched even if they're dead ends
  // look: say what's wanted and wait to be told to search
  async function openSeries(s, only, look) {
    S.current = s; S.picks.clear(); S.expanded.clear(); stopJob(); renderSeries();
    const head = el("div", {class: "bar"}, el("strong", {text: s.name}), el("span", {class: "muted small", text: s.year ? "(" + s.year + ")" : ""}));
    detail(head, el("div", {class: "empty", text: "Loading " + what() + "…"}));
    let issues;
    try { issues = (await api("/api/series/" + encodeURIComponent(s.comic_id) + "/issues?mode=" + mode)).issues; }
    catch (e) { return detail(head, el("div", {class: "empty", text: e.message})); }
    if (S.current !== s || S.gone) return;
    if (only) {
      issues = issues.filter(i => only.includes(i.issue_id));
      if (!issues.length) return detail(head, el("div", {class: "empty", text: V ? "That issue isn't in the library." : D ? "That comic isn't damaged any more." : "That issue isn't missing in this mode."}));
      return issues.length > 40 && !V ? askRange(head, issues) : startSearch(head, issues.map(i => i.issue_id), issues.length);
    }
    if (look && issues.length) {
      return detail(head, el("div", {class: "prompt"},
        el("span", {text: issues.length + " " + (issues.length === 1 ? "issue" : "issues") + " wanted: " + issues.map((i) => (i.annual ? "Annual #" : "#") + i.number).join(", ")}),
        el("button", {icon: "search", type: "button", class: "primary", "data-needs-airdc": true, disabled: !app.airdcOk, text: "Search",
                      onclick: () => openSeries(s)})));
    }
    if (!issues.length) return detail(head, el("div", {class: "empty", text: S.mode === "upgrade" ? "No scans in this series." : D ? "No damaged comics in this series." : V ? "None of this series is in the library." : "Nothing missing in this mode."}));
    // dead ends (the last two searches found nothing) sit out until their retry date, unless asked for
    const dead = issues.filter(i => i.status === "Dead end");
    if (dead.length) {
      const back = day(Math.min(...dead.map(i => i.retry_after)));
      if (dead.length === issues.length) {
        return detail(head, el("div", {class: "prompt"},
          el("span", {text: "All " + issues.length + " " + what() + " are dead ends: their last two searches found nothing. They're searched again from " + back + "."}),
          el("button", {icon: "search", type: "button", "data-needs-airdc": true, disabled: !app.airdcOk, text: "Search them anyway",
                        onclick: () => issues.length > 40 ? askRange(head, issues) : startSearch(head, issues.map(i => i.issue_id), issues.length)})));
      }
      head.append(el("span", {class: "muted small", text: "· " + dead.length + " dead end" + (dead.length === 1 ? "" : "s") + " skipped until " + back}));
      issues = issues.filter(i => i.status !== "Dead end");
    }
    if (issues.length > 40 && !V) return askRange(head, issues);  // covers are searched for by series, however many issues
    startSearch(head, issues.map(i => i.issue_id), issues.length);
  }
  function askRange(head, issues, each) {
    const from = el("input", {type: "number", min: 1, max: issues.length, value: 1, "aria-label": "From"});
    const to = el("input", {type: "number", min: 1, max: issues.length, value: Math.min(40, issues.length), "aria-label": "To"});
    const go = (ids) => startSearch(head, ids, ids.length, each);
    const mins = (n) => "about " + Math.ceil(n * 15 / 60) + "–" + Math.ceil(n * 45 / 60) + " min";
    const btn = (text, cls, fn) => el("button", {type: "button", class: cls, "data-needs-airdc": true, disabled: !app.airdcOk, onclick: fn, icon: "search", text});
    detail(head, el("div", {class: "prompt"},
      el("span", {text: issues.length + " " + what() + ". Searches are paced to protect the hubs."}),
      btn("All (" + mins(issues.length) + ")", "", () => go(issues.map(i => i.issue_id))),
      btn("First 40", "primary", () => go(issues.slice(0, 40).map(i => i.issue_id))),
      el("span", {text: "Range"}), from, el("span", {text: "to"}), to,
      btn("Search range", "", () => {
        const a = Math.max(1, +from.value | 0), b = Math.min(issues.length, +to.value | 0);
        if (b >= a) go(issues.slice(a - 1, b).map(i => i.issue_id));
      }),
      el("span", {class: "muted small", text: "Positions in the list: issue #" + issues[0].number + " is 1."})));
  }
  // each: variant covers, but searched for one issue at a time
  async function startSearch(head, ids, n, each) {
    if (!app.airdcOk) {
      return detail(head, el("div", {class: "empty"}, el("span", {text: n + " " + what() + ". Search is off until AirDC++ is reachable. "}),
        el("button", {icon: "retry", type: "button", onclick: () => openSeries(S.current), text: "Retry"})));
    }
    detail(head, el("div", {class: "empty", text: "Starting search…"}));
    try {
      const r = await api("/api/series/" + encodeURIComponent(S.current.comic_id) + "/search", {mode, issue_ids: ids, auto: S.auto, smart: S.smart, each: !!each});
      S.job = {id: r.job, head, auto: S.auto};
      pollJob();
    } catch (e) { detail(head, el("div", {class: "empty", text: e.message})); }
  }
  function stopJob() { if (S.jobTimer) clearTimeout(S.jobTimer); S.jobTimer = null; S.job = null; S.lastJob = null; }
  function loseJob() {
    // its picks point at the dead run, so they can't be downloaded: clear them and say what to do
    if (S.jobTimer) { clearTimeout(S.jobTimer); S.jobTimer = null; }
    S.picks.clear();
    renderJob({state: "lost", progress: {}, issues: (S.lastJob && S.lastJob.issues) || []});
  }
  async function pollJob() {
    if (!S.job) return;
    const mine = S.job;
    if (S.jobTimer) { clearTimeout(S.jobTimer); S.jobTimer = null; }
    let j;
    try { j = await api("/api/jobs/" + mine.id); }
    catch (e) {
      // "No such search": the finder restarted and the search went with it. Stop waiting on it.
      if (e.message === "No such search") { if (S.job === mine) loseJob(); return; }
      j = null;
    }
    if (S.job !== mine || S.gone) return;
    if (j) { S.lastJob = j; renderJob(j); }
    if (!j || j.state === "queued" || j.state === "running") S.jobTimer = later(pollJob, 2000);
  }
  function renderJob(j) {
    const head = S.job.head;
    const p = j.progress || {}, some = j.issues.filter((i) => i.results.length);
    let status;
    if ((j.state === "queued" || j.state === "running") && j.stopped) status = "Stopping…";
    else if (j.state === "queued") status = "Waiting for the previous search to finish…";
    else if (j.state === "running" && j.whole) status = p.done < p.total ? "Searching for “" + (p.current || "") + "” (" + (p.done + 1) + " of " + p.total + ")"
      : "Looking in " + (p.current || "the folders the covers came from");
    else if (j.state === "running") status = "Searching #" + (p.current || "") + " (" + Math.min(p.done + 1, p.total) + " of " + p.total + ")" +
      (p.held > 15 ? " — AirDC++ is holding searches back for " + (p.held >= 90 ? Math.round(p.held / 60) + " min" : p.held + " s") +
        " (its hub search queue is busy, usually while new downloads look for sources)" : "");
    else if (j.state === "done" && j.whole) status = "Found new covers for " + some.length + " of " + j.issues.length + " issues. " +
      (!some.length ? "" : S.job.auto ? "They were sent to the queue — see Activity for details." : "Tick what you want, then Download.");
    else if (j.state === "done") status = "Searched " + p.total + " issue" + (p.total === 1 ? "" : "s") + ". " +
      (S.job.auto ? (V ? "New variant covers were sent to the queue — see Activity for details." : "The best pick for each issue was sent to the queue — see Activity for details.") : "Tick what you want, then Download.");
    else if (j.state === "cancelled") status = cancelledLine(j);
    else if (j.state === "lost") status = "This search stopped because the finder was restarted. Click the series again to search.";
    else status = "Search failed: " + (j.error || "unknown error");
    const dlBtn = el("button", {type: "button", class: "primary right", "data-needs-airdc": true, "data-needs-picks": true,
      disabled: !S.picks.size || !app.airdcOk, onclick: download, icon: "get", text: "Download ticked (" + S.picks.size + ")"});
    const going = j.state === "queued" || j.state === "running";
    const stopBtn = going && !j.stopped ? el("button", {icon: "stop", type: "button", text: "Stop", title: "Stop this search; what it has found so far stays",
      onclick: async () => {
        stopBtn.disabled = true; relabel(stopBtn, "Stopping…");
        try { await api("/api/jobs/" + encodeURIComponent(j.id) + "/stop", {}); } catch (e) { relabel(stopBtn, e.message); }
        pollJob();
      }}) : null;
    const bar = el("div", {class: "bar"}, el("span", {class: "small " + (j.state === "error" || j.state === "lost" ? "st-failed" : "muted"), text: status}), stopBtn, dlBtn);
    const list = el("div", {});
    for (const iss of j.whole ? some : j.issues) {
      if (!iss.query || S.skipped.has(iss.issue_id + "|" + (iss.annual ? 1 : 0))) continue;
      const box = el("div", {class: "issue"});
      const label = iss.annual ? "Annual #" + iss.number : issueLabel(iss.format, iss.count, iss.number, null);
      box.append(el("h3", {}, el("span", {text: iss.sibling ? iss.series : label}),
        iss.sibling ? el("span", {class: "badge fmt", title: "a sibling trade: filled from this search, never searched on its own", text: "sibling"}) : null,
        el("span", {class: "muted small", text: iss.status + (iss.query.startsWith('from "') ? " · Smart Search: found in the “" + iss.query.slice(6, -1) + "” results" : " · searched “" + iss.query + "”")}),
        S.mode === "wanted" ? el("button", {icon: "skip", type: "button", class: "right small", text: "Skip",
          title: "Don't want this issue (undo in Filing history). A download already sent still arrives.",
          onclick: () => skipIssue(iss)}) : null));
      if (!iss.results.length) {
        box.append(el("div", {class: "muted small", text: nothingFound(j.variants ? "variants" : j.upgrade, iss.hidden)}));
      } else {
        const all = S.expanded.has(iss.issue_id);
        const grid = el("div", {class: "res"});
        for (const r of (all ? iss.results : iss.results.slice(0, 5))) {
          const cb = el("input", {type: "checkbox", "aria-label": "Download " + r.name, checked: S.picks.has(r.rid), disabled: j.state === "lost", onchange: (e) => {
            if (e.target.checked) S.picks.add(r.rid); else S.picks.delete(r.rid);
            relabel(dlBtn, "Download ticked (" + S.picks.size + ")"); dlBtn.disabled = !S.picks.size || !app.airdcOk;
          }});
          const dc = (r.source || "dc") === "dc";
          grid.append(cb, el("span", {class: "name" + (r.best ? " best" : "") + (r.excluded ? " muted" : ""), title: r.best ? "best pick — auto-download takes this one" : null,
              icon: r.best ? "best" : null, text: r.name}),
            el("span", {class: "badge src-" + (r.source || "dc"), text: r.label || "DC"}),
            el("span", {class: "num", text: size(r.size)}),
            el("span", {class: "num", title: dc || r.source === "soulseek" ? "users sharing it" : r.source === "torrents" ? "people seeding it" : null, text: dc || r.source === "soulseek" ? r.sources + " src" : r.source === "torrents" && r.sources ? r.sources + " seeds" : ""}),
            el("span", {class: "num", title: dc ? "free upload slots" : r.source === "soulseek" ? "of them, how many can send it now" : null, text: dc || r.source === "soulseek" ? r.free_slots + " slots" : ""}),
            el("span", {class: "num", title: "points: " + formatWhy(r.why), text: r.pick + " pts"}),
            el("span", {class: "num", title: "match score", text: r.score}));
          if (r.best) grid.append(el("span", {class: "why small muted", text: "↳ picked for " + formatWhy(r.why)}));
          if (r.excluded) grid.append(el("span", {class: "why small muted", text: "↳ excluded: " + r.excluded + " — never picked by itself, but you can tick it"}));
          if (r.how) grid.append(el("span", {class: "why small muted", text: "↳ " + r.how}));
          if (r.variant) grid.append(el("span", {class: "why small muted", text: "↳ variant cover (" + r.variant + "): filed in the series' Variants folder" + (S.auto ? ", and auto-download takes it" : "")}));
        }
        box.append(grid);
        if (iss.results.length > 5 || iss.hidden) {
          const more = el("div", {class: "small muted"});
          if (iss.results.length > 5) more.append(el("button", {type: "button", class: "linkish", onclick: () => {
            if (all) S.expanded.delete(iss.issue_id); else S.expanded.add(iss.issue_id);
            renderJob(S.lastJob || j);
          }, text: all ? "show top 5" : "show all (" + iss.results.length + ")"}), " ");
          if (iss.hidden) more.append(el("span", {text: hiddenLine(j.variants ? "variants" : j.upgrade, iss.hidden)}));
          box.append(more);
        }
      }
      list.append(box);
    }
    const rest = j.whole && !going && j.state !== "lost" ? j.issues.filter((i) => !i.results.length) : [];
    if (rest.length) {
      list.append(el("div", {class: "prompt"},
        el("span", {class: "muted small", text: rest.length === j.issues.length ? "No new covers turned up." : "Nothing new for the other " + rest.length + "."}),
        el("button", {icon: "search", type: "button", class: "small", "data-needs-airdc": true, disabled: !app.airdcOk, text: "Search those one at a time",
          title: "Slower, but it can find covers the hubs left out, or ones named only “1-in-25” or “2nd print”",
          onclick: () => { stopJob(); S.picks.clear(); return rest.length > 40 ? askRange(head, rest, true) : startSearch(head, rest.map((i) => i.issue_id), rest.length, true); }})));
    }
    detail(head, bar, list);
  }
  async function skipIssue(iss) {
    const cid = S.current && S.current.comic_id;
    if (!cid) return;
    try {
      await api("/api/series/" + encodeURIComponent(cid) + "/issues/status",
                {issues: [{issue_id: iss.issue_id, annual: !!iss.annual}], status: "Skipped"});
    } catch (e) { return notice(e.message); }
    S.skipped.add(iss.issue_id + "|" + (iss.annual ? 1 : 0));
    notice("Skipped " + (iss.annual ? "Annual #" : "#") + iss.number + ". Undo it in Filing history.");
    if (S.lastJob) renderJob(S.lastJob);
    loadSeries();
  }
  async function download() {
    if (!S.job || !S.picks.size) return;
    const picks = [...S.picks];
    try {
      const r = await api("/api/download", {job: S.job.id, picks});
      const bad = r.results.filter(x => !x.ok);
      for (const x of r.results) if (x.ok) S.picks.delete(x.rid);
      notice(bad.length ? bad.length + " not queued: " + [...new Set(bad.map(x => x.error))].join("; ") : "");
      emit("queue");
      if (S.lastJob) renderJob(S.lastJob);
    } catch (e) { notice(e.message); }
  }

  /* ---------- start ---------- */
  // #/wanted?series=<id>&issues=<id,id>: open that series and search those issues straight away; with &look=1 it's
  // opened without searching
  async function start() {
    await loadSeries();
    if (!params.series || S.gone) return;
    const only = (params.issues || "").split(",").filter(Boolean);
    history.replaceState(null, "", href(S.mode));  // a reload shouldn't search again
    let s = S.series.find(x => x.comic_id === params.series);
    if (!s) {
      try { s = (await api("/api/series/" + encodeURIComponent(params.series) + "/gallery")).series; }
      catch (e) { return detail(el("div", {class: "empty", text: e.message})); }
    }
    if (!S.gone) openSeries(s, only.length ? only : null, !!params.look);
  }
  start();
  libStatus();
  loadAuto();

  return () => {
    S.gone = true;
    for (const t of S.timers) clearTimeout(t);
    if (S.jobTimer) clearTimeout(S.jobTimer);
    offs.forEach(off => off());
  };
}
