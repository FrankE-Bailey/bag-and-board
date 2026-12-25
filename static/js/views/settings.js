// Settings: card and list fields, the sources searched (DC, Easynews, usenet, GetComics) and the point rules that pick the best
// result, and the ComicVine key. Logins and keys are typed here and kept by the server: it only ever says whether
// one is set.
import {el, api} from "../core.js";
import {FIELD_NAMES} from "../fields.js";
import {TYPE_NAMES, SOURCE_NAMES, describe, checkRule} from "../rules.js";
import {estimateText} from "../filing.js";
import {statusLines} from "../explore.js";

const clone = (x) => JSON.parse(JSON.stringify(x));

export function render(root) {
  let S = null, SRC = null, gone = false, statusTimer = null, statusGen = 0;
  const CV = {set: false, clear: false, typed: ""};  // the ComicVine key box: blank keeps the key in use
  const msg = el("span", {class: "muted small"});
  const body = el("div", {class: "pad settings"}, el("div", {class: "muted", text: "Loading…"}));
  root.append(el("section", {class: "panel"}, el("div", {class: "bar"}, el("strong", {text: "Settings"}), msg), body));
  const say = (text) => { msg.textContent = text ? "· " + text : ""; };

  /* ---------- display fields ---------- */
  function picker(key, title, hint) {
    const chosen = S.display[key];
    const list = el("ol", {class: "picks"});
    chosen.forEach((f, n) => {
      const move = (d) => { const k = n + d; [chosen[n], chosen[k]] = [chosen[k], chosen[n]]; draw(); };
      list.append(el("li", {},
        el("span", {text: FIELD_NAMES[f] || f}),
        el("span", {class: "right"},
          el("button", {type: "button", "aria-label": "Move " + FIELD_NAMES[f] + " up", text: "↑", disabled: n === 0, onclick: () => move(-1)}),
          el("button", {type: "button", "aria-label": "Move " + FIELD_NAMES[f] + " down", text: "↓", disabled: n === chosen.length - 1, onclick: () => move(1)}),
          el("button", {type: "button", "aria-label": "Remove " + FIELD_NAMES[f], text: "Remove", onclick: () => { chosen.splice(n, 1); draw(); }}))));
    });
    if (!chosen.length) list.append(el("li", {class: "muted", text: "Nothing: only the badges and buttons show."}));
    const unused = S.fields.filter(f => !chosen.includes(f));
    const add = el("select", {"aria-label": "Add a field to " + title},
      el("option", {value: "", text: unused.length ? "Add a field…" : "All fields are shown"}),
      ...unused.map(f => el("option", {value: f, text: FIELD_NAMES[f] || f})));
    add.disabled = !unused.length;
    add.addEventListener("change", () => { if (add.value) { chosen.push(add.value); draw(); } });
    return el("div", {class: "setting"}, el("h3", {text: title}), el("div", {class: "muted small", text: hint}), list, add);
  }
  async function saveDisplay() {
    try { S.display = (await api("/api/settings", {display: S.display})).display; draw(); say("fields saved"); }
    catch (e) { say(e.message); }
  }

  /* ---------- sources ---------- */
  // a secret input: blank keeps what the server has; "Clear" sends "" to remove it
  function secret(label, state, onType) {
    const input = el("input", {type: "password", autocomplete: "new-password", "aria-label": label, value: state.typed || null,
      placeholder: state.set && !state.clear ? "set — leave blank to keep" : "not set"});
    input.addEventListener("input", () => onType(input.value));
    const clear = state.set ? el("button", {type: "button", class: "linkish small", text: state.clear ? "undo clear" : "clear",
      onclick: () => { state.clear = !state.clear; state.typed = ""; draw(); }}) : null;
    return el("span", {class: "secret"}, input, clear);
  }
  const secretOut = (st) => (st.typed ? st.typed : st.clear ? "" : undefined);
  function statusPill(name) {
    const v = SRC.statuses[name];
    return el("span", {class: "pill " + (v === "ok" ? "ok" : v === "off" ? "" : "bad"), text: v});
  }
  function tester(name) {
    const out = el("span", {class: "small muted"});
    const btn = el("button", {type: "button", text: "Test", title: "Searches the saved settings once for “Batman”", onclick: async () => {
      btn.disabled = true; out.textContent = "testing…";
      try { const t = await api("/api/sources/" + name + "/test", {}); out.textContent = (t.ok ? "✓ " : "✗ ") + t.message; out.className = "small " + (t.ok ? "ok" : "bad"); }
      catch (e) { out.textContent = "✗ " + e.message; out.className = "small bad"; }
      btn.disabled = false;
    }});
    return el("span", {class: "test"}, btn, " ", out);
  }
  function onOff(src) {
    const cb = el("input", {type: "checkbox", checked: src.enabled, "aria-label": "Search " + SOURCE_NAMES[src.name]});
    cb.addEventListener("change", () => { src.enabled = cb.checked; });
    return el("label", {class: "small"}, cb, " search it");
  }
  function sourceBox(name, title, hint, ...rows) {
    return el("div", {class: "setting source-box"},
      el("h3", {}, el("span", {text: title + " "}), statusPill(name)),
      el("div", {class: "muted small", text: hint}), onOff(SRC.draft[name]), ...rows, tester(name));
  }
  const field = (label, input) => el("label", {class: "field"}, el("span", {class: "small", text: label}), input);
  function textInput(label, value, set, type = "text") {
    const i = el("input", {type, value: value || "", "aria-label": label});
    i.addEventListener("input", () => set(i.value));
    return field(label, i);
  }
  function indexerRows() {
    const us = SRC.draft.usenet;
    const list = el("div", {class: "indexers"});
    us.indexers.forEach((ix, n) => {
      const on = el("input", {type: "checkbox", checked: ix.enabled, "aria-label": "Use " + (ix.name || "this indexer")});
      on.addEventListener("change", () => { ix.enabled = on.checked; });
      const st = SRC.indexers[ix.was || ix.name];
      list.append(el("div", {class: "indexer"},
        textInput("Name", ix.name, v => { ix.name = v; }), textInput("Address", ix.url, v => { ix.url = v; }, "url"),
        field("API key", secret("API key for " + (ix.name || "this indexer"), ix.keyState, v => { ix.keyState.typed = v; })),
        el("label", {class: "small"}, on, " on"),
        st ? el("span", {class: "pill " + (st === "ok" ? "ok" : "bad"), text: st}) : null,
        el("button", {type: "button", text: "Remove", "aria-label": "Remove " + (ix.name || "this indexer"),
          onclick: () => { us.indexers.splice(n, 1); draw(); }})));
    });
    if (!us.indexers.length) list.append(el("div", {class: "muted small", text: "No indexers yet."}));
    return el("div", {}, el("div", {class: "small", text: "Newznab indexers"}), list,
      el("div", {class: "acts-inline"},
        el("button", {type: "button", text: "Add indexer", onclick: () => { us.indexers.push({name: "", url: "", enabled: true, keyState: {set: false, clear: false, typed: ""}}); draw(); }})));
  }
  function sourcesSection() {
    const d = SRC.draft;
    return el("div", {class: "setting"}, el("h3", {text: "Sources"}),
      el("div", {class: "muted small", text: "Every search asks all the sources that are on, at once. Results from each are matched the same way and the point rules below pick the best."}),
      el("div", {class: "setting-row"},
        sourceBox("dc", "DC hubs", "Through AirDC++ (set in config.ini)."),
        sourceBox("easynews", "Easynews", "Searches Easynews and downloads over HTTPS, two at a time, resuming if cut off.",
          textInput("Username", d.easynews.user, v => { d.easynews.user = v; }),
          field("Password", secret("Easynews password", d.easynews.pwState, v => { d.easynews.pwState.typed = v; }))),
        sourceBox("usenet", "Usenet", "Newznab indexers to search; SABnzbd downloads. Use a SABnzbd category of its own.",
          indexerRows(),
          el("div", {class: "small", text: "SABnzbd"}),
          textInput("Address", d.usenet.sab.url, v => { d.usenet.sab.url = v; }, "url"),
          field("API key", secret("SABnzbd API key", d.usenet.sab.keyState, v => { d.usenet.sab.keyState.typed = v; })),
          textInput("Category", d.usenet.sab.category, v => { d.usenet.sab.category = v; })),
        sourceBox("getcomics", "GetComics", "Searches getcomics.org and downloads directly from its servers (Pixeldrain as the last mirror). A pack fills every wanted issue of the search it covers. No login.")),
      el("div", {class: "acts"}, el("button", {type: "button", class: "primary", text: "Save sources", onclick: saveSources})));
  }
  function sourcesBody() {
    const d = SRC.draft;
    return {
      dc: {enabled: d.dc.enabled},
      easynews: {enabled: d.easynews.enabled, user: d.easynews.user, password: secretOut(d.easynews.pwState)},
      usenet: {enabled: d.usenet.enabled,
        indexers: d.usenet.indexers.map(i => ({name: i.name, was: i.was, url: i.url, enabled: i.enabled, key: secretOut(i.keyState)})),
        sab: {url: d.usenet.sab.url, category: d.usenet.sab.category, key: secretOut(d.usenet.sab.keyState)}},
      getcomics: {enabled: d.getcomics.enabled},
    };
  }
  function takeSources(r) {
    const d = clone(r);
    const st = (s) => ({set: !!(s && s.set), clear: false, typed: ""});
    d.easynews.pwState = st(r.easynews.password); delete d.easynews.password;
    d.usenet.sab.keyState = st(r.usenet.sab.key); delete d.usenet.sab.key;
    d.usenet.indexers = r.usenet.indexers.map(i => ({name: i.name, was: i.name, url: i.url, enabled: i.enabled, keyState: st(i.key)}));
    for (const n of Object.keys(SOURCE_NAMES)) d[n].name = n;
    SRC = {draft: d, statuses: r.statuses, indexers: r.indexers || {}};
  }
  async function saveSources() {
    try { takeSources(await api("/api/settings/sources", sourcesBody())); draw(); say("sources saved"); }
    catch (e) { say(e.message); }
  }

  /* ---------- point rules ---------- */
  function rulesSection() {
    const rules = S.rules;
    const list = el("div", {class: "rules"});
    rules.forEach((r, n) => {
      const preview = el("span", {class: "muted small", text: describe(r)});
      const redo = () => { preview.textContent = checkRule(r) || describe(r); preview.className = "small " + (checkRule(r) ? "bad" : "muted"); };
      const label = el("input", {type: "text", value: r.label, "aria-label": "Rule label"});
      label.addEventListener("input", () => { r.label = label.value; redo(); });
      const type = el("select", {"aria-label": "Rule type"}, ...S.rule_types.map(t => el("option", {value: t, text: TYPE_NAMES[t] || t, selected: t === r.type})));
      const value = r.type === "source"
        ? el("select", {"aria-label": "Source"}, ...Object.entries(SOURCE_NAMES).map(([k, v]) => el("option", {value: k, text: v, selected: k === r.value})))
        : el("input", {type: "text", value: r.value, "aria-label": "Rule value", placeholder: r.type === "size" ? "e.g. 20-200, 20- or -5" : ""});
      value.addEventListener(value.tagName === "SELECT" ? "change" : "input", () => { r.value = value.value; redo(); });
      type.addEventListener("change", () => { r.type = type.value; if (r.type === "source") r.value = "dc"; draw(); });
      const score = el("input", {type: "number", step: "1", min: "-100", max: "100", value: String(r.score), "aria-label": "Points", class: "score"});
      score.addEventListener("input", () => { r.score = score.value === "" ? NaN : Number(score.value); redo(); });
      list.append(el("div", {class: "rule"}, label, type, value, score,
        el("button", {type: "button", text: "Remove", "aria-label": "Remove rule " + r.label, onclick: () => { rules.splice(n, 1); draw(); }}), preview));
    });
    if (!rules.length) list.append(el("div", {class: "muted small", text: "No rules: the largest file wins."}));
    return el("div", {class: "setting"}, el("h3", {text: "Picking the best result"}),
      el("div", {class: "muted small", text: "Every matching result scores the points of each rule it meets. The highest total is the pick (★); ties go to the larger file, then the better match. Trades are never the pick."}),
      list,
      el("div", {class: "acts"},
        el("button", {type: "button", text: "Add rule", onclick: () => { rules.push({label: "", type: "contains", value: "", score: 5}); draw(); }}),
        el("button", {type: "button", class: "primary", text: "Save rules", onclick: saveRules})));
  }
  async function saveRules() {
    const bad = S.rules.map(checkRule).find(Boolean);
    if (bad) { say(bad); return; }
    try { S.rules = (await api("/api/settings", {rules: S.rules})).rules; draw(); say("rules saved"); }
    catch (e) { say(e.message); }
  }

  /* ---------- naming ---------- */
  function namingSection() {
    const input = el("input", {type: "text", value: S.naming, "aria-label": "Naming template", class: "wide", spellcheck: "false"});
    const preview = el("div", {class: "small muted"});
    let timer = null, asked = 0;
    async function show() {
      const mine = ++asked;
      try {
        const r = await api("/api/naming/preview", {template: input.value});
        if (mine !== asked) return;
        preview.className = "small";
        preview.textContent = r.old ? r.old + "  →  " + r.new : "No file in the library to preview with yet.";
      } catch (e) { if (mine === asked) { preview.className = "small bad"; preview.textContent = e.message; } }
    }
    input.addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(show, 400); });
    show();
    async function save() {
      try { S.naming = (await api("/api/settings", {naming: input.value})).naming; say("naming saved"); }
      catch (e) { say(e.message); }
    }
    return el("div", {class: "setting"}, el("h3", {text: "Naming"}),
      el("div", {class: "muted small", text: "How the app names the files it files and what Rename files offers. Fields: {series} {number} {year} {cover_date} {tags} {group} {height} {source} {size}. An empty field drops out with its brackets."}),
      input, preview,
      el("div", {class: "acts"},
        el("button", {type: "button", text: "Reset to default", onclick: () => { input.value = S.naming_default; show(); }}),
        el("button", {type: "button", class: "primary", text: "Save naming", onclick: save})));
  }

  function draw() {
    body.replaceChildren(
      namingSection(),
      el("div", {class: "setting-row"},
        picker("cards", "On cover cards", "Shown under each cover in a series' gallery, in this order."),
        picker("list", "List columns", "The columns of a series' list view, in this order.")),
      el("div", {class: "acts"}, el("button", {type: "button", class: "primary", text: "Save fields", onclick: saveDisplay})),
      SRC ? sourcesSection() : el("div", {class: "muted small", text: "Sources aren't available."}),
      rulesSection(),
      detailsSection(),
      el("div", {class: "setting"}, el("h3", {text: "Library"}),
        el("div", {class: "small", text: "Library folders indexed: " + (S.library_roots.length ? S.library_roots.join(" ; ") : "none yet")}),
        variantSources(), hiddenPublishers(), importAuto(), comicvineKey(), backupsBlock()));
  }

  /* ---------- ComicVine's details, kept in the app (never written into the comic files) ---------- */
  function detailsSection() {
    const state = el("div", {class: "small muted", text: "…"});
    api("/api/metadata").then(d => {
      state.textContent = !d.comicvine ? "Needs a ComicVine key (below)."
        : d.total === d.fetched ? `All ${d.total} issues in your library have their details.`
        : `${d.fetched} of ${d.total} issues in your library have their details; the rest take ${estimateText(d.estimate_hours)} in the background.`;
    }).catch(e => { state.textContent = e.message; });
    const c = el("input", {type: "checkbox"});
    c.checked = !!S.fetch_details;
    c.onchange = async () => {
      try { S.fetch_details = (await api("/api/settings", {fetch_details: c.checked})).fetch_details; say("ComicVine details: " + (c.checked ? "on" : "off")); }
      catch (e) { c.checked = !c.checked; say(e.message); }
    };
    const budget = el("div", {});
    const passBtn = el("button", {type: "button", text: "Start series credits", hidden: true});
    const firstsBtn = el("button", {type: "button", text: "Look up first appearances", hidden: true,
      title: "Asks ComicVine where each character, team and story arc in the library first appeared, 100 per request"});
    const firstsLine = el("span", {class: "small muted"});
    let running = false;
    const show = (s) => {
      budget.replaceChildren(...statusLines(s).map((t) => el("div", {class: "small", text: t})));
      if (s && s.volume_pass) { running = !!s.volume_pass.running; passBtn.textContent = running ? "Pause series credits" : "Start series credits"; passBtn.disabled = false; passBtn.hidden = false; }
      else { passBtn.hidden = true; budget.append(el("div", {class: "small muted", text: "Series credits aren't available in this setup."})); }
      firstsBtn.hidden = !(s && s.firsts && s.firsts.todo > 0);
    };
    const refreshStatus = () => {  // a newer call (or a redraw) retires this one: only the latest chain updates and re-arms
      clearTimeout(statusTimer);
      const mine = ++statusGen, live = () => !gone && mine === statusGen;
      api("/api/explore/status").then((s) => { if (live()) show(s); }).catch((e) => { if (live()) budget.replaceChildren(el("div", {class: "small muted", text: e.message})); })
        .finally(() => { if (live()) statusTimer = setTimeout(refreshStatus, 30000); });
    };
    passBtn.onclick = async () => {
      passBtn.disabled = true;
      try { await api("/api/explore/volume-pass", {run: !running}); say("series credits: " + (running ? "paused" : "started")); }
      catch (e) { say(e.message); }
      refreshStatus();
    };
    firstsBtn.onclick = async () => {
      firstsBtn.disabled = true; firstsLine.textContent = "Starting…";
      let job;
      try { job = (await api("/api/explore/firsts/fill", {})).job; }
      catch (e) { firstsLine.textContent = e.message; firstsBtn.disabled = false; return; }
      const tick = async () => {
        let j;
        try { j = await api("/api/jobs/" + encodeURIComponent(job)); }
        catch (e) { firstsLine.textContent = e.message; firstsBtn.disabled = false; return; }
        if (gone) return;
        if (j.state === "done") {
          firstsLine.textContent = `Looked up ${j.result.checked}; ${j.result.found} first appearances found`;
          firstsBtn.disabled = false; return refreshStatus();
        }
        if (j.state === "failed") { firstsLine.textContent = j.message || "That didn't work."; firstsBtn.disabled = false; return; }
        firstsLine.textContent = j.state === "waiting" && j.message ? j.message : "Looking up first appearances…";
        setTimeout(tick, 3000);
      };
      tick();
    };
    refreshStatus();
    return el("div", {class: "setting"}, el("h3", {text: "ComicVine details"}),
      el("div", {class: "muted small", text: "Writers, artists, characters, teams, story arcs and summaries for every issue, kept in the app's own database. Comic files are never changed: on the DC++ hubs an altered file is a repack."}),
      el("label", {class: "small"}, c, el("span", {text: " Fetch them for queued downloads and, in the background, for the library"})),
      state, budget, el("div", {class: "acts-inline"}, passBtn, firstsBtn, firstsLine));
  }

  /* ---------- where Collect variants looks ---------- */
  function variantSources() {
    const box = el("div", {});
    const rows = (S.variant_sources || []).map(v => v);
    function draw() {
      box.replaceChildren(...rows.map((v, n) => el("div", {class: "vsrc"},
        el("input", {type: "text", value: v, class: "wide", spellcheck: "false", "aria-label": "Folder " + (n + 1),
          oninput: (e) => { rows[n] = e.target.value; }}),
        el("button", {type: "button", text: "Remove", onclick: () => { rows.splice(n, 1); draw(); }}))),
        el("div", {class: "acts"},
          el("button", {type: "button", text: "Add folder", onclick: () => { rows.push(""); draw(); }}),
          el("button", {type: "button", class: "primary", text: "Save folders", onclick: async () => {
            try { S.variant_sources = (await api("/api/settings", {variant_sources: rows.filter(r => r.trim())})).variant_sources; say("collect folders saved"); }
            catch (e) { say(e.message); }
          }})));
    }
    draw();
    return el("div", {}, el("div", {class: "small", text: "Collect variants from (the Variants page looks here for variant covers outside their series):"}), box);
  }

  /* ---------- publishers the Releases page leaves out of New on ComicVine ---------- */
  function importAuto() {
    const c = el("input", {type: "checkbox"});
    c.checked = S.import_auto !== false;
    c.onchange = async () => {
      try { S.import_auto = (await api("/api/settings", {import_auto: c.checked})).import_auto; say("Automatic import: " + (c.checked ? "on" : "off")); }
      catch (e) { c.checked = !c.checked; say(e.message); }
    };
    return el("div", {}, el("label", {class: "small"}, c,
      " Import: add a new library folder by itself when ComicVine's match is sure (its missing issues Skipped; undo in Filing history)"));
  }

  function hiddenPublishers() {
    const box = el("textarea", {rows: "4", class: "wide", spellcheck: "false", "aria-label": "Hidden publishers, one per line"});
    box.value = (S.releases_hidden_publishers || []).join("\n");
    return el("div", {},
      el("div", {class: "small", text: "Releases: publishers left out of New on ComicVine (one per line; your own series always show):"}),
      box,
      el("div", {class: "acts"}, el("button", {type: "button", class: "primary", text: "Save publishers", onclick: async () => {
        const list = box.value.split("\n").map(s => s.trim()).filter(Boolean);
        try {
          S.releases_hidden_publishers = (await api("/api/settings", {releases_hidden_publishers: list})).releases_hidden_publishers;
          box.value = S.releases_hidden_publishers.join("\n");
          say("hidden publishers saved");
        } catch (e) { say(e.message); }
      }})));
  }

  /* ---------- backups of the app database ---------- */
  function backupsBlock() {
    const state = el("div", {class: "small muted", text: "…"});
    const folder = el("input", {type: "text", value: S.backup_dir || "", "aria-label": "Backup folder", class: "wide", spellcheck: "false"});
    const shown = (b) => {
      state.textContent = b.newest
        ? `Newest backup: ${new Date(b.newest.at).toLocaleString()} (${(b.newest.size / 1048576).toFixed(1)} MB) · ${b.kept} kept`
        : "No backup yet.";
    };
    api("/api/backups").then(shown).catch(e => { state.textContent = e.message; });
    const now = el("button", {type: "button", text: "Back up now"});
    now.onclick = async () => {
      now.disabled = true;
      try { shown(await api("/api/backups", {})); say("backed up"); } catch (e) { say(e.message); }
      now.disabled = false;
    };
    async function saveFolder() {
      try { S.backup_dir = (await api("/api/settings", {backup_dir: folder.value})).backup_dir; shown(await api("/api/backups")); say("backup folder saved"); }
      catch (e) { say(e.message); }
    }
    return el("div", {},
      el("h3", {text: "Backups"}),
      el("div", {class: "muted small", text: "The app database (catalogue, filing history, settings) is copied every day after 03:00; 7 days and 4 weeks are kept. Backups hold your saved keys and logins: keep the folder private."}),
      field("Backup folder", folder), state,
      el("div", {class: "acts"}, now, el("button", {type: "button", class: "primary", text: "Save folder", onclick: saveFolder})));
  }

  /* ---------- ComicVine key ---------- */
  const CV_FROM = {settings: "saved here", app: "from this app's config.ini"};
  function comicvineKey() {
    CV.set = !!S.comicvine;
    const where = S.comicvine ? CV_FROM[S.comicvine_from] || "set" : "not set: searching ComicVine and adding series need one";
    return el("div", {},
      field("ComicVine key", secret("ComicVine API key", CV, v => { CV.typed = v; })),
      el("div", {class: "muted small", text: "In use: " + where + ". Your key is on comicvine.gamespot.com/api while signed in."}),
      el("div", {class: "acts"}, el("button", {type: "button", class: "primary", text: "Save key", onclick: saveCvKey})));
  }
  async function saveCvKey() {
    const key = CV.typed ? CV.typed : CV.clear ? "" : null;
    if (key === null) { say("type a key first"); return; }
    try {
      Object.assign(S, await api("/api/settings/comicvine", {key}));
      CV.typed = ""; CV.clear = false; draw();
      say(key ? "ComicVine key saved" : "ComicVine key cleared");
    } catch (e) { say(e.message); }
  }
  Promise.all([api("/api/settings"), api("/api/settings/sources").catch(() => null)])
    .then(([s, src]) => { if (gone) return; S = s; if (src) takeSources(src); draw(); })
    .catch(e => body.replaceChildren(el("div", {class: "empty", text: e.message})));
  return () => { gone = true; clearTimeout(statusTimer); };
}
