// Settings: card and list fields, the sources searched (DC, Easynews, usenet) and the point rules that pick the best
// result, and the ComicVine key. Logins and keys are typed here and kept by the server: it only ever says whether
// one is set.
import {el, api} from "../core.js";
import {FIELD_NAMES} from "../fields.js";
import {TYPE_NAMES, SOURCE_NAMES, describe, checkRule} from "../rules.js";
import {POSITIONS, switchoverDone} from "../filing.js";

const clone = (x) => JSON.parse(JSON.stringify(x));

export function render(root) {
  let S = null, SRC = null, gone = false;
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
    const have = new Set(us.indexers.map(i => i.name.toLowerCase()));
    const mylar = S.switchover >= 3 ? [] : SRC.mylar_indexers.filter(m => !have.has(m.name.toLowerCase()));
    const fromMylar = el("select", {"aria-label": "Add one of Mylar's indexers"},
      el("option", {value: "", text: mylar.length ? "Add Mylar's…" : "Mylar's indexers are all here"}),
      ...mylar.map((m, n) => el("option", {value: String(n), text: m.name + " — " + m.url})));
    fromMylar.disabled = !mylar.length;
    fromMylar.addEventListener("change", () => {
      const m = mylar[Number(fromMylar.value)];
      if (m) { us.indexers.push({name: m.name, url: m.url, enabled: m.enabled, keyState: {set: false, clear: false, typed: ""}}); draw(); }
    });
    return el("div", {}, el("div", {class: "small", text: "Newznab indexers"}), list,
      el("div", {class: "acts-inline"},
        el("button", {type: "button", text: "Add indexer", onclick: () => { us.indexers.push({name: "", url: "", enabled: true, keyState: {set: false, clear: false, typed: ""}}); draw(); }}),
        ...(S.switchover >= 3 ? [] : [fromMylar, el("span", {class: "muted small", text: "Mylar's keys aren't copied: paste each key yourself."})])));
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
          textInput("Category", d.usenet.sab.category, v => { d.usenet.sab.category = v; }))),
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
    };
  }
  function takeSources(r) {
    const d = clone(r);
    const st = (s) => ({set: !!(s && s.set), clear: false, typed: ""});
    d.easynews.pwState = st(r.easynews.password); delete d.easynews.password;
    d.usenet.sab.keyState = st(r.usenet.sab.key); delete d.usenet.sab.key;
    d.usenet.indexers = r.usenet.indexers.map(i => ({name: i.name, was: i.name, url: i.url, enabled: i.enabled, keyState: st(i.key)}));
    for (const n of Object.keys(SOURCE_NAMES)) d[n].name = n;
    SRC = {draft: d, statuses: r.statuses, indexers: r.indexers || {}, mylar_indexers: r.mylar_indexers || []};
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

  /* ---------- switchover ---------- */
  function switchoverSection() {
    const done = switchoverDone(S.switchover, S.catalogue_edited);
    if (done) return el("div", {class: "setting"}, el("h3", {text: "Switchover"}), el("div", {class: "muted small", text: done}));
    let chosen = S.switchover;
    const rows = POSITIONS.map(p => {
      const locked = S.catalogue_edited && p.n < 3;  // Mylar's sync would overwrite the edits made here
      const radio = el("input", {type: "radio", name: "switchover", value: String(p.n), checked: p.n === S.switchover,
                                 disabled: locked});
      radio.addEventListener("change", () => { chosen = p.n; });
      return el("tr", {class: locked ? "faded" : null, title: locked ? "Your edits would be overwritten by Mylar's" : null},
        el("td", {}, el("label", {}, radio, " " + p.n + ". " + p.title)),
        el("td", {class: "small", text: p.who}), el("td", {class: "small", text: p.mylar}));
    });
    async function save() {
      if (chosen === S.switchover) return;
      if (chosen === 3 && !confirm("Mylar won't be contacted, and new series are added from ComicVine. Switch to position 3?")) return;
      try { S.switchover = (await api("/api/settings", {switchover: chosen})).switchover; draw(); say("switchover saved"); }
      catch (e) { say(e.message); }
    }
    return el("div", {class: "setting"}, el("h3", {text: "Switchover"}),
      el("div", {class: "muted small", text: "Who files finished downloads. A change applies to downloads that finish from now on." +
        (S.catalogue_edited ? " Positions 1 and 2 are closed: you've edited the catalogue here, and Mylar's copy would overwrite your edits." : "")}),
      el("table", {}, el("thead", {}, el("tr", {}, el("th", {text: "Position"}), el("th", {text: "Who files"}), el("th", {text: "Mylar"}))),
        el("tbody", {}, ...rows)),
      el("div", {class: "acts"}, el("button", {type: "button", class: "primary", text: "Save switchover", onclick: save})));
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
      el("div", {class: "muted small", text: "How the app names the files it files (positions 2 and 3) and what Rename files offers. Fields: {series} {number} {year} {cover_date} {tags} {group} {height} {source} {size}. An empty field drops out with its brackets."}),
      input, preview,
      el("div", {class: "acts"},
        el("button", {type: "button", text: "Reset to default", onclick: () => { input.value = S.naming_default; show(); }}),
        el("button", {type: "button", class: "primary", text: "Save naming", onclick: save})));
  }

  function draw() {
    body.replaceChildren(
      switchoverSection(),
      namingSection(),
      el("div", {class: "setting-row"},
        picker("cards", "On cover cards", "Shown under each cover in a series' gallery, in this order."),
        picker("list", "List columns", "The columns of a series' list view, in this order.")),
      el("div", {class: "acts"}, el("button", {type: "button", class: "primary", text: "Save fields", onclick: saveDisplay})),
      SRC ? sourcesSection() : el("div", {class: "muted small", text: "Sources aren't available."}),
      rulesSection(),
      filingSection(),
      el("div", {class: "setting"}, el("h3", {text: "Library"}),
        el("div", {class: "small", text: "Library folders indexed: " + (S.library_roots.length ? S.library_roots.join(" ; ") : "none yet")}),
        comicvineKey(), backupsBlock()));
  }

  /* ---------- filing: CBZ, ComicInfo.xml and the Convert & tag tool ---------- */
  function filingSection() {
    const box = (key, label) => {
      const c = el("input", {type: "checkbox"});
      c.checked = !!S[key];
      c.onchange = async () => {
        try { S[key] = (await api("/api/settings", {[key]: c.checked}))[key]; say(label.toLowerCase() + (c.checked ? ": on" : ": off")); }
        catch (e) { c.checked = !c.checked; say(e.message); }
      };
      return el("label", {class: "small"}, c, el("span", {text: " " + label}));
    };
    const num = (key, label, unit) => {
      const i = el("input", {type: "number", min: "0", step: "1", value: String(S[key]), "aria-label": label, class: "short"});
      return el("label", {class: "field"}, el("span", {class: "small", text: label}), el("span", {}, i, el("span", {class: "muted small", text: " " + unit})));
    };
    const free = num("min_free_gb", "Stop converting when a drive has less free than", "GB");
    const keep = num("originals_keep_days", "Keep converted originals for", "days");
    async function save() {
      const v = (f) => Number(f.querySelector("input").value);
      try {
        Object.assign(S, await api("/api/settings", {min_free_gb: v(free), originals_keep_days: v(keep)}));
        say("convert & tag settings saved");
      } catch (e) { say(e.message); }
    }
    return el("div", {class: "setting"}, el("h3", {text: "Filing"}),
      el("div", {class: "muted small", text: "At position 3, when a download is filed. Convert & tag (in the menu) does the same for the library you already have."}),
      el("div", {}, box("convert_cbr", "Convert CBR to CBZ when filing")),
      el("div", {}, box("write_comicinfo", "Write ComicInfo.xml when filing")),
      free, keep,
      el("div", {class: "acts"}, el("button", {type: "button", class: "primary", text: "Save", onclick: save})));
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
  const CV_FROM = {settings: "saved here", app: "from this app's config.ini", mylar: "borrowed from Mylar's config.ini — save your own here to run without Mylar"};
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
  return () => { gone = true; };
}
