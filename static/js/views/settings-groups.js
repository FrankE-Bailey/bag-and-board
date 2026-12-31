// The Settings page's six groups. Each builder edits ctx.D (the draft) and calls ctx.changed(); the page's one Save bar
// sends what changed. Buttons that do something rather than change a setting (Test, Back up now, series descriptions and credits) act at once.
import {coverNamesLine} from "../cover-names.js";
import {el, api, relabel} from "../core.js";
import {icon} from "../icons.js";
import {FIELD_NAMES} from "../fields.js";
import {TYPE_NAMES, SOURCE_NAMES, describe, checkRule, EXCLUDE, READY_MADE} from "../rules.js";
import {estimateText} from "../filing.js";
import {statusLines} from "../explore.js";
import {href} from "../route.js";
import {lines, passwordProblem} from "../settings-model.js";
import {summaryLines} from "../mylar.js";
import {qr} from "../qr.js";
import {PROVIDERS as NOTIFY_PROVIDERS, EVENTS as NOTIFY_EVENTS, takeNotify, notifyBody} from "../notify-model.js";

const clone = (x) => JSON.parse(JSON.stringify(x));

/* ---------- small parts ---------- */
const field = (label, input) => el("label", {class: "field"}, el("span", {class: "small", text: label}), input);
const card = (title, hint, ...kids) => el("div", {class: "setting card-box"},
  title ? el("h3", {}, ...[].concat(title)) : null, hint ? el("div", {class: "muted small", text: hint}) : null, ...kids);
const pill = (v) => el("span", {class: "pill " + (v === "ok" ? "ok" : v === "off" || v === "not set" || v === "connecting" ? "" : "bad"), text: v});

// a secret input: blank keeps what the server has; "clear" sends "" to remove it
function secret(ctx, label, state) {
  const input = el("input", {type: "password", autocomplete: "new-password", "aria-label": label, value: state.typed || null,
    placeholder: state.set && !state.clear ? "set — leave blank to keep" : state.clear ? "will be cleared" : "not set"});
  input.addEventListener("input", () => { state.typed = input.value; ctx.changed(); });
  const clear = state.set ? el("button", {type: "button", class: "linkish small", text: state.clear ? "undo clear" : "clear",
    onclick: () => { state.clear = !state.clear; state.typed = ""; ctx.draw(); }}) : null;
  return el("span", {class: "secret"}, input, clear);
}
const secretOut = (st) => (st.typed ? st.typed : st.clear ? "" : undefined);

function textInput(ctx, label, value, set, type = "text", cls) {
  const i = el("input", {type, value: value || "", "aria-label": label, class: cls || "", spellcheck: "false"});
  i.addEventListener("input", () => { set(i.value); ctx.changed(); });
  return field(label, i);
}
function checkbox(ctx, checked, set, text) {
  const c = el("input", {type: "checkbox"});
  c.checked = !!checked;
  c.addEventListener("change", () => { set(c.checked); ctx.changed(); });
  return el("label", {class: "small check"}, c, el("span", {text: " " + text}));
}

/* ---------- sources (kept by /api/settings/sources) ---------- */
export function takeSources(ctx, r) {
  const d = clone(r);
  const st = (s) => ({set: !!(s && s.set), clear: false, typed: ""});
  d.easynews.pwState = st(r.easynews.password); delete d.easynews.password;
  d.usenet.sab.keyState = st(r.usenet.sab.key); delete d.usenet.sab.key;
  d.usenet.indexers = r.usenet.indexers.map(i => ({name: i.name, was: i.name, url: i.url, enabled: i.enabled, keyState: st(i.key)}));
  d.torrents.qbit.pwState = st(r.torrents.qbit.password); delete d.torrents.qbit.password;
  d.torrents.indexers = r.torrents.indexers.map(i => ({name: i.name, was: i.name, url: i.url, enabled: i.enabled, keyState: st(i.key)}));
  d.soulseek.pwState = st(r.soulseek.password); delete d.soulseek.password;
  for (const n of Object.keys(SOURCE_NAMES)) d[n].name = n;
  ctx.SRC = {raw: r, draft: d, statuses: r.statuses, indexers: r.indexers || {}, torrentIndexers: r.torrent_indexers || {}, slsk: r.soulseek_now || null};
  ctx.SRC.saved = JSON.stringify(sourcesBody(ctx));
}
export function sourcesBody(ctx) {
  const d = ctx.SRC.draft, qb = d.torrents.qbit, sk = d.soulseek;
  const indexers = (list) => list.map(i => ({name: i.name, was: i.was, url: i.url, enabled: i.enabled, key: secretOut(i.keyState)}));
  return {
    dc: {enabled: d.dc.enabled},
    easynews: {enabled: d.easynews.enabled, user: d.easynews.user, password: secretOut(d.easynews.pwState)},
    usenet: {enabled: d.usenet.enabled,
      indexers: indexers(d.usenet.indexers),
      sab: {url: d.usenet.sab.url, category: d.usenet.sab.category, key: secretOut(d.usenet.sab.keyState)}},
    getcomics: {enabled: d.getcomics.enabled},
    torrents: {enabled: d.torrents.enabled, auto: d.torrents.auto, indexers: indexers(d.torrents.indexers),
      qbit: {url: qb.url, user: qb.user, category: qb.category, password: secretOut(qb.pwState)}},
    soulseek: {enabled: sk.enabled, auto: sk.auto, user: sk.user, password: secretOut(sk.pwState), port: Number(sk.port),
      slots: Number(sk.slots), shares: sk.shares},
  };
}

function tester(name) {
  const out = el("span", {class: "small muted"});
  const btn = el("button", {icon: "test", type: "button", text: "Test", title: "Searches the saved settings once for “Batman”", onclick: async () => {
    btn.disabled = true; out.textContent = "testing…"; out.className = "small muted";
    try { const t = await api("/api/sources/" + name + "/test", {}); out.replaceChildren(icon(t.ok ? "check" : "close"), t.message); out.className = "small " + (t.ok ? "ok" : "bad"); }
    catch (e) { out.replaceChildren(icon("close"), e.message); out.className = "small bad"; }
    btn.disabled = false;
  }});
  return el("div", {class: "test"}, btn, " ", out);
}

function sourceCard(ctx, name, title, hint, ...rows) {
  const src = ctx.SRC.draft[name];
  return card([el("span", {text: title + " "}), pill(ctx.SRC.statuses[name])], hint,
    checkbox(ctx, src.enabled, (v) => { src.enabled = v; }, "Search it"), ...rows, tester(name));
}

function indexerRows(ctx, source = "usenet") {
  const us = ctx.SRC.draft[source], states = source === "torrents" ? ctx.SRC.torrentIndexers : ctx.SRC.indexers;
  const list = el("div", {class: "indexers"});
  us.indexers.forEach((ix, n) => {
    const st = states[ix.was || ix.name];
    list.append(el("div", {class: "indexer"},
      textInput(ctx, "Name", ix.name, v => { ix.name = v; }), textInput(ctx, "Address", ix.url, v => { ix.url = v; }, "url"),
      field("API key", secret(ctx, "API key for " + (ix.name || "this indexer"), ix.keyState)),
      el("div", {class: "acts-inline"},
        checkbox(ctx, ix.enabled, (v) => { ix.enabled = v; }, "Use it"),
        st ? pill(st) : null,
        el("button", {icon: "remove", type: "button", text: "Remove", "aria-label": "Remove " + (ix.name || "this indexer"),
          onclick: () => { us.indexers.splice(n, 1); ctx.draw(); }}))));
  });
  if (!us.indexers.length) list.append(el("div", {class: "muted small", text: "No indexers yet."}));
  return el("div", {}, list, el("div", {class: "acts-inline"},
    el("button", {icon: "add", type: "button", text: "Add indexer", onclick: () => {
      us.indexers.push({name: "", url: "", enabled: true, keyState: {set: false, clear: false, typed: ""}}); ctx.draw();
    }})));
}

// how the Soulseek connection is doing, and who is banned for asking to be paid
function soulseekNow(ctx) {
  const box = el("div", {class: "small"}), n = ctx.SRC.slsk;
  if (!n) return box;
  const say = (text, bad) => box.append(el("div", {class: bad ? "bad" : "muted", text}));
  if (n.state === "ok") {
    if (!n.listening) say("The port is in use by another program: pick another.", true);
    else if (!n.reached) say("No other user has connected to the app's port yet. If that doesn't change, forward it to this computer in your router.");
    say(n.scanning ? "Looking through your shared folders…" : n.files ? "Sharing " + n.files.toLocaleString() + " comics in " + n.folders.toLocaleString() + " folders."
      + (n.sending || n.waiting ? " Sending " + n.sending + ", " + n.waiting + " waiting." : "") : "Sharing nothing.");
  }
  for (const m of n.missing) say("Can't find " + m, true);
  const out = (user, label, why, lift, aria) => box.append(el("div", {}, el("span", {text: label + user + " "}), el("span", {class: "muted", text: "(" + why + ") "}),
    el("button", {type: "button", class: "linkish small", text: lift, "aria-label": aria + user, onclick: async (e) => {
      try { ctx.SRC.slsk = (await api("/api/sources/soulseek/unblock", {user})).soulseek_now; ctx.draw(); }
      catch (err) { e.target.textContent = err.message; }
    }})));
  for (const b of n.blocked) out(b.user, "Banned: ", b.why, "lift ban", "Lift the ban on ");
  for (const r of n.resting || []) out(r.user, "Left out: ", "a long queue, until " + new Date(r.until * 1000).toLocaleString([], {weekday: "short", hour: "2-digit", minute: "2-digit"}), "use again", "Use again: ");
  return box;
}
function sharedFolders(ctx, sk) {
  const box = el("textarea", {rows: "3", class: "wide", spellcheck: "false", "aria-label": "Folders to share on Soulseek, one per line"});
  box.value = sk.shares.join("\n");
  box.addEventListener("input", () => { sk.shares = lines(box.value); ctx.changed(); });
  return el("div", {}, field("Folders to share, one per line", box),
    el("div", {class: "muted small", text: "Nothing is shared until you name a folder here. Then anyone on Soulseek can browse the comics in it and download them; "
      + "nothing else in it is shown. Your files are only read, never changed. Many users only send to people who share something back."}));
}

/* ---------- 1. Connections ---------- */
const CV_FROM = {settings: "saved here", app: "from this app's config.ini"};
function cvKeyCard(ctx) {
  const S = ctx.S, CV = ctx.CV;
  CV.set = !!S.comicvine;
  return card([el("span", {text: "ComicVine "}), pill(S.comicvine ? "ok" : "not set")],
    S.comicvine ? "Key in use: " + (CV_FROM[S.comicvine_from] || "set") + "."
      : "Searching ComicVine, adding series and Releases need a key.",
    field("API key", secret(ctx, "ComicVine API key", CV)),
    el("div", {class: "muted small", text: "Your key is on comicvine.gamespot.com/api while signed in."}));
}

function metronCard(ctx) {
  const on = ctx.MT.set = !!ctx.S.metron;
  return card([el("span", {text: "Metron "}), pill(on ? "ok" : "not set")],
    "Pictures of the variant covers you don't have, on each issue's variants page. It's asked only about an issue whose covers you open, and each answer is kept.",
    field("API token", secret(ctx, "Metron API token", ctx.MT)),
    el("div", {class: "muted small", text: "Make a token on your profile page at metron.cloud (a free account). It's tried when you press Save."}));
}

export function connections(ctx) {
  if (!ctx.SRC) return [cvKeyCard(ctx), metronCard(ctx), el("div", {class: "muted small", text: "Sources aren't available."})];
  const d = ctx.SRC.draft;
  return [
    el("div", {class: "cards"},
      cvKeyCard(ctx),
      metronCard(ctx),
      sourceCard(ctx, "getcomics", "GetComics", "Searches getcomics.org and downloads directly from its servers (Pixeldrain as the last mirror). A pack fills every wanted issue of the search it covers. No account needed."),
      sourceCard(ctx, "usenet", "Usenet indexers", "Newznab indexers to search; SABnzbd (next) downloads what they find.",
        indexerRows(ctx)),
      card("SABnzbd", "Downloads usenet results. Give the app a SABnzbd category of its own.",
        textInput(ctx, "Address", d.usenet.sab.url, v => { d.usenet.sab.url = v; }, "url"),
        field("API key", secret(ctx, "SABnzbd API key", d.usenet.sab.keyState)),
        textInput(ctx, "Category", d.usenet.sab.category, v => { d.usenet.sab.category = v; })),
      sourceCard(ctx, "dc", "DC hubs", "Through AirDC++ (its address and login are in config.ini)."),
      sourceCard(ctx, "easynews", "Easynews", "Searches Easynews and downloads over HTTPS, two at a time, resuming if cut off.",
        textInput(ctx, "Username", d.easynews.user, v => { d.easynews.user = v; }),
        field("Password", secret(ctx, "Easynews password", d.easynews.pwState))),
      sourceCard(ctx, "torrents", "Torrent indexers", "Prowlarr or Jackett searches them; qBittorrent (next) downloads what's found. In Prowlarr, use an indexer's Torznab address, like http://localhost:9696/1, with the key from Settings → General. In Jackett, use Copy Torznab Feed.",
        indexerRows(ctx, "torrents"),
        checkbox(ctx, d.torrents.auto, (v) => { d.torrents.auto = v; }, "Automatic search may use torrents")),
      card("qBittorrent", "Downloads torrents in a category of its own and seeds them by its own rules. The app takes a copy of a finished comic and never touches the torrent's files. Its Web UI must be on (Options → Web UI).",
        textInput(ctx, "Address", d.torrents.qbit.url, v => { d.torrents.qbit.url = v; }, "url"),
        textInput(ctx, "Username", d.torrents.qbit.user, v => { d.torrents.qbit.user = v; }),
        field("Password", secret(ctx, "qBittorrent password", d.torrents.qbit.pwState)),
        textInput(ctx, "Category", d.torrents.qbit.category, v => { d.torrents.qbit.category = v; })),
      sourceCard(ctx, "soulseek", "Soulseek", "Searches Soulseek and downloads from its users. A name nobody has yet makes a new account. Use one just for this app: a name can only be logged in once, so Nicotine+ needs its own.",
        textInput(ctx, "Username", d.soulseek.user, v => { d.soulseek.user = v; }),
        field("Password", secret(ctx, "Soulseek password", d.soulseek.pwState)),
        el("div", {class: "muted small", text: "Soulseek sends passwords unprotected, so pick one you use nowhere else."}),
        textInput(ctx, "Port", d.soulseek.port, v => { d.soulseek.port = v; }, "number"),
        sharedFolders(ctx, d.soulseek),
        textInput(ctx, "Uploads at once", d.soulseek.slots, v => { d.soulseek.slots = v; }, "number"),
        checkbox(ctx, d.soulseek.auto, (v) => { d.soulseek.auto = v; }, "Automatic search may use Soulseek"),
        soulseekNow(ctx))),
  ];
}

/* ---------- 2. Searching ---------- */
export function searching(ctx) {
  const rules = ctx.D.rules;
  const list = el("div", {class: "rules"});
  rules.forEach((r, n) => {
    const preview = el("span", {class: "muted small", text: describe(r)});
    const redo = () => { preview.textContent = checkRule(r) || describe(r); preview.className = "small " + (checkRule(r) ? "bad" : "muted"); ctx.changed(); };
    const label = el("input", {type: "text", value: r.label, "aria-label": "Rule label"});
    label.addEventListener("input", () => { r.label = label.value; redo(); });
    const type = el("select", {"aria-label": "Rule type"}, ...ctx.S.rule_types.map(t => el("option", {value: t, text: TYPE_NAMES[t] || t, selected: t === r.type})));
    const value = r.type === "source"
      ? el("select", {"aria-label": "Source"}, ...Object.entries(SOURCE_NAMES).map(([k, v]) => el("option", {value: k, text: v, selected: k === r.value})))
      : el("input", {type: "text", value: r.value, "aria-label": "Rule value", placeholder: r.type === "words" ? "e.g. c2c, webrip" : r.type === "size" || r.type === "outside" ? "e.g. 20-200, 20- or -5" : ""});
    value.addEventListener(value.tagName === "SELECT" ? "change" : "input", () => { r.value = value.value; redo(); });
    type.addEventListener("change", () => { r.type = type.value; if (r.type === "source") r.value = "dc"; ctx.draw(); });
    const score = el("input", {type: "number", step: "1", min: "-100", max: "100", value: String(r.score), "aria-label": "Points", class: "score"});
    score.addEventListener("input", () => { r.score = score.value === "" ? NaN : Number(score.value); redo(); });
    const out = r.score === EXCLUDE;
    const does = el("select", {"aria-label": "What the rule does", title: "A result that's left out is never picked by itself; you can still download it"},
      el("option", {value: "points", text: "gives points", selected: !out}), el("option", {value: EXCLUDE, text: "leaves it out", selected: out}));
    does.addEventListener("change", () => { r.score = does.value === EXCLUDE ? EXCLUDE : 5; ctx.draw(); });
    list.append(el("div", {class: "rule"}, label, type, value, does, out ? el("span") : score,
      el("button", {icon: "remove", type: "button", text: "Remove", "aria-label": "Remove rule " + r.label, onclick: () => { rules.splice(n, 1); ctx.draw(); }}), preview));
  });
  if (!rules.length) list.append(el("div", {class: "muted small", text: "No rules: the largest file wins."}));
  const on = ctx.SRC ? Object.keys(SOURCE_NAMES).filter((n) => ctx.SRC.draft[n] && ctx.SRC.draft[n].enabled).map((n) => SOURCE_NAMES[n]) : [];
  return [
    el("div", {class: "muted small"}, "Every search asks all the sources that are on, at once: ",
      el("strong", {text: on.length ? on.join(", ") : "none"}), " (",
      el("a", {href: href("settings", {group: "connections"}), text: "change in Connections"}), ")."),
    card("Picking the best result",
      "Every matching result scores the points of each rule it meets. The highest total is the pick (the starburst); ties go to the larger file, then the better match. Trades are never the pick, nor is a result a rule leaves out: it stays in the list, greyed, and you can still download it.",
      list,
      el("div", {class: "acts"},
        el("button", {icon: "add", type: "button", text: "Add rule", onclick: () => { rules.push({label: "", type: "contains", value: "", score: 5}); ctx.draw(); }}),
        ...READY_MADE.filter((m) => !rules.some((r) => r.type === m.type)).map((m) => el("button", {type: "button",
          icon: "ban", text: m.type === "words" ? "Leave out words…" : "Leave out sizes…", onclick: () => { rules.push({...m}); ctx.draw(); }})))),
    autoCard(ctx),
  ];
}

function numberInput(ctx, label, key, step = "1") {
  const D = ctx.D;
  const i = el("input", {type: "number", min: "0", step, value: String(D[key]), "aria-label": label, class: "score"});
  i.addEventListener("input", () => { D[key] = i.value === "" ? NaN : Number(i.value); ctx.changed(); });
  return field(label, i);
}

function autoCard(ctx) {
  const D = ctx.D;
  return card("Automatic search",
    "Every few hours, search the Wanted issues most worth a try (new ones first, then the never searched, then the longest since) and download the best picks, within a daily limit. The Wanted page shows when it runs next and what it will search.",
    checkbox(ctx, D.auto_search !== false, (v) => { D.auto_search = v; }, "Search for Wanted issues by itself"),
    el("div", {class: "acts"},
      numberInput(ctx, "Every (hours)", "auto_every_hours"),
      numberInput(ctx, "Issues per run", "auto_batch"),
      numberInput(ctx, "Downloads per day", "auto_daily_downloads"),
      numberInput(ctx, "Keep free on the staging drive (GB)", "min_free_gb", "0.5"),
      numberInput(ctx, "Give up on a download with no progress after (hours)", "stall_hours")),
    el("div", {class: "muted small", text: "A download that fails, or arrives damaged, is never picked again for that issue: the next-best result is tried instead (at most 3 times a day per issue)."}),
    el("h4", {text: "Digital copies for your scans"}),
    checkbox(ctx, !!D.auto_upgrade, (v) => { D.auto_upgrade = v; }, "Search for digital copies of scans by itself"),
    el("div", {class: "muted small", text: "Each run also looks for a few of the issues on the Upgrade page, never the same one twice in 30 days, with a daily limit of their own. When a digital copy is filed, the scan it replaces goes to the Recycle Bin. Paused series, and files that hold several issues, are left alone."}),
    el("div", {class: "acts"},
      numberInput(ctx, "Scans per run", "auto_upgrade_batch"),
      numberInput(ctx, "Upgrades per day", "auto_upgrade_daily")),
    el("h4", {text: "Usenet RSS"}),
    el("div", {class: "muted small", text: "With Usenet on, the indexers' newest comics are checked every few minutes and a match for a Wanted issue is downloaded at once, within the same daily limit. 0 minutes turns it off."}),
    el("div", {class: "acts"}, numberInput(ctx, "Check every (minutes)", "rss_every_minutes")),
    checkbox(ctx, D.rss_digital_only !== false, (v) => { D.rss_digital_only = v; }, "Digital releases only (scans wait for the scheduled search, which compares every source)"));
}
export const searchingProblem = (ctx) => ctx.D.rules.map(checkRule).find(Boolean) || null;

/* ---------- 3. Library ---------- */
function namingCard(ctx) {
  const D = ctx.D;
  const input = el("input", {type: "text", value: D.naming, "aria-label": "Naming template", class: "wide", spellcheck: "false"});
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
  input.addEventListener("input", () => { D.naming = input.value; ctx.changed(); clearTimeout(timer); timer = setTimeout(show, 400); });
  show();
  return card("File names",
    "How the app names the files it files, and what Rename files offers. Fields: {series} {number} {year} {cover_date} {tags} {group} {height} {source} {size}. An empty field drops out with its brackets.",
    input, preview,
    el("div", {class: "acts"}, el("button", {icon: "undo", type: "button", text: "Reset to default", onclick: () => {
      input.value = D.naming = ctx.S.naming_default; ctx.changed(); show();
    }})));
}

function variantFolders(ctx) {
  const D = ctx.D;
  D.variant_sources = D.variant_sources || [];
  const rows = D.variant_sources;
  return card("Collect variants from",
    "Folders outside your series where the Variants page looks for variant covers.",
    ...rows.map((v, n) => el("div", {class: "vsrc"},
      el("input", {type: "text", value: v, class: "wide", spellcheck: "false", "aria-label": "Folder " + (n + 1),
        oninput: (e) => { rows[n] = e.target.value; ctx.changed(); }}),
      el("button", {icon: "remove", type: "button", text: "Remove", onclick: () => { rows.splice(n, 1); ctx.draw(); }}))),
    rows.length ? null : el("div", {class: "muted small", text: "None."}),
    el("div", {class: "acts"}, el("button", {icon: "add", type: "button", text: "Add folder", onclick: () => { rows.push(""); ctx.draw(); }})));
}

// Import from Mylar: one button; the result stays on the card until you leave Settings
function mylarCard(ctx) {
  const M = ctx.mylar = ctx.mylar || {folder: null, out: null, error: null, busy: false};
  if (M.folder === null) {
    M.folder = "";
    api("/api/mylar-import").then((r) => { if (!M.folder && r.folder) { M.folder = r.folder; ctx.draw(); } }).catch(() => {});
  }
  const go = el("button", {type: "button", class: "primary", icon: "import", text: M.busy ? "Importing…" : "Import from Mylar", disabled: M.busy});
  go.onclick = async () => {
    M.busy = true; M.error = null; M.out = null; ctx.draw();
    try {
      M.out = await api("/api/mylar-import", {folder: M.folder});
      const s = await api("/api/settings");  // the library folders may have grown
      ctx.S.library_roots = ctx.D.library_roots = s.library_roots;
      ctx.say("imported from Mylar");
    } catch (e) { M.error = e.message; }
    M.busy = false; ctx.draw();
  };
  const result = M.error ? el("div", {class: "small bad", text: M.error})
    : M.out ? el("ul", {class: "small mylar-result"}, ...summaryLines(M.out).map((t) => el("li", {text: t}))) : null;
  return el("div", {id: "mylar"}, card("Import from Mylar",
    "Coming from Mylar? Point this at the folder Mylar keeps mylar.db and config.ini in. Your series and their statuses come over, with Mylar's library folder, ComicVine key, SABnzbd and indexers where you have none yet. Nothing already here is changed, and Mylar's own files are only read.",
    el("label", {class: "field"}, el("span", {class: "small", text: "Mylar's folder"}),
      el("input", {type: "text", class: "wide", value: M.folder, spellcheck: "false", placeholder: "e.g. C:\\Mylar3",
        oninput: (e) => { M.folder = e.target.value; }})),
    el("div", {class: "acts"}, go), result));
}

export function library(ctx) {
  const S = ctx.S, D = ctx.D;
  return [
    card("Library folders", "Where your comics are: config.ini's library_roots (restart after changing them), plus any folder brought in from Mylar.",
      ...(S.library_roots.length ? S.library_roots.map((r) => el("div", {class: "path", text: r})) : [el("div", {class: "muted small", text: "None yet."})])),
    ...(S.franchises_error ? [card("Franchises", "The franchise list couldn't be read, so new series aren't being sorted. Everything already sorted is kept.",
      el("div", {class: "small bad", text: S.franchises_error}))] : []),
    namingCard(ctx),
    card("Import", null,
      checkbox(ctx, D.import_auto !== false, (v) => { D.import_auto = v; },
        "Add a new library folder by itself when ComicVine's match is sure (its missing issues Skipped; undo in Filing history)")),
    card("Duplicates", null,
      checkbox(ctx, D.dups_auto !== false, (v) => { D.dups_auto = v; },
        "After each library scan, send identical copies (byte for byte the same file under another name) to the Recycle Bin, keeping the best-named one (undo in Filing history)")),
    card("Drop folder", "Put comics in this folder and they're filed into the library by themselves, a minute or two after they arrive: moved and renamed like a download, never repacked, and undoable in Filing history. Files it can't place stay in the folder and show on the Import page to match by hand. Leave it empty for none.",
      textInput(ctx, "Drop folder", D.drop_folder, (v) => { D.drop_folder = v; }, "text", "wide")),
    variantFolders(ctx),
    mylarCard(ctx),
  ];
}

/* ---------- file types ---------- */
export function filetypes(ctx) {
  const T = ctx.D.file_types, ready = ctx.S.pdf_ready;
  const box = (kind, text) => checkbox(ctx, T[kind], (v) => { T[kind] = v; }, text);
  const pdf = box("pdf", "PDF: taken by itself only when there's no CBZ or CBR");
  if (!ready) { const c = pdf.querySelector("input"); c.checked = false; c.disabled = true; }
  return [
    card("What to look for", "A kind that's switched off isn't searched for or downloaded. Comics you already have, and any you add yourself, still show and open.",
      box("cbz", "CBZ"), box("cbr", "CBR"), pdf,
      ready ? null : el("div", {class: "muted small"}, "PDF needs a free add-on. Install it with ", el("code", {text: "python -m pip install pypdfium2"}), ", then restart Bag & Board.")),
    el("div", {class: "muted small", text: "PDFs are never shared on Soulseek, whatever is on here: they could be private papers."}),
  ];
}

/* ---------- languages ---------- */
export function languages(ctx) {
  const D = ctx.D, all = ctx.S.all_languages;
  return [
    card("Languages to look for", "A release is judged by the language in its file name, like (German) or (FR); one that names none counts as English. Where English is on, a release in another language is only taken when there's no English one. Comics you already have stay as they are.",
      ...all.map((name) => checkbox(ctx, D.languages.includes(name), (v) => { D.languages = all.filter((x) => x === name ? v : D.languages.includes(x)); }, name))),
    el("div", {class: "muted small", text: "For one series only, choose its language under Edit details on its page."}),
  ];
}

/* ---------- 4. ComicVine ---------- */
function detailsCard(ctx) {
  const D = ctx.D;
  const state = el("div", {class: "small muted", text: "…"});
  api("/api/metadata").then(d => {
    state.textContent = !d.comicvine ? "Needs a ComicVine key (in Connections)."
      : d.total === d.fetched ? `All ${d.total} issues in your library have their details.`
      : `${d.fetched} of ${d.total} issues in your library have their details; the rest take ${estimateText(d.estimate_hours)} in the background.`;
  }).catch(e => { state.textContent = e.message; });
  const budget = el("div", {});
  const passBtn = el("button", {type: "button", icon: "play", text: "Start descriptions and credits", hidden: true,
    title: "Fetches each series' description, and who wrote, drew and appears in it, from ComicVine in the background"});
  const firstsBtn = el("button", {icon: "search", type: "button", text: "Look up first appearances", hidden: true,
    title: "Asks ComicVine where each character, team and story arc in the library first appeared, 100 per request"});
  const firstsLine = el("span", {class: "small muted"});
  let running = false;
  const show = (s) => {
    budget.replaceChildren(...statusLines(s).map((t) => el("div", {class: "small", text: t})));
    if (s && s.volume_pass) { running = !!s.volume_pass.running; relabel(passBtn, running ? "Pause descriptions and credits" : "Start descriptions and credits", running ? "pause" : "play"); passBtn.disabled = false; passBtn.hidden = false; }
    else { passBtn.hidden = true; budget.append(el("div", {class: "small muted", text: "Series descriptions and credits aren't available in this setup."})); }
    firstsBtn.hidden = !(s && s.firsts && s.firsts.todo > 0);
  };
  const refreshStatus = () => {  // a newer call (or a redraw) retires this one: only the latest chain updates and re-arms
    clearTimeout(ctx.statusTimer);
    const mine = ++ctx.statusGen, live = () => !ctx.gone && mine === ctx.statusGen;
    api("/api/explore/status").then((s) => { if (live()) show(s); }).catch((e) => { if (live()) budget.replaceChildren(el("div", {class: "small muted", text: e.message})); })
      .finally(() => { if (live()) ctx.statusTimer = setTimeout(refreshStatus, 30000); });
  };
  passBtn.onclick = async () => {
    passBtn.disabled = true;
    try { await api("/api/explore/volume-pass", {run: !running}); ctx.say("series descriptions and credits " + (running ? "paused" : "started")); }
    catch (e) { ctx.say(e.message); }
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
      if (ctx.gone) return;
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
  return card("Issue details",
    "Writers, artists, characters, teams, story arcs and summaries for every issue, kept in the app's own database. Comic files are never changed: on the DC++ hubs an altered file is a repack.",
    checkbox(ctx, D.fetch_details, (v) => { D.fetch_details = v; }, "Fetch them for queued downloads and, in the background, for the library"),
    state, budget, el("div", {class: "acts-inline"}, passBtn, firstsBtn, firstsLine));
}

function coverNamesCard(ctx) {
  const said = el("div", {class: "small muted"});
  api("/api/cover-names").then((s) => { said.textContent = coverNamesLine(s); }).catch(() => {});
  return card("Cover names", "What each issue's variant covers are called, from the Grand Comics Database (comics.org). Download its SQLite copy there with a free account and unzip it, then give its full path. The file is only read, and only for the series you have; the names are kept in the app, so it's needed again only for series you add later.",
    textInput(ctx, "Path of the copy", ctx.D.gcd_dump, (v) => { ctx.D.gcd_dump = v; }, "text", "wide"), said);
}

export function comicvine(ctx) {
  const D = ctx.D;
  const box = el("textarea", {rows: "5", class: "wide", spellcheck: "false", "aria-label": "Hidden publishers, one per line"});
  box.value = (D.releases_hidden_publishers || []).join("\n");
  box.addEventListener("input", () => { D.releases_hidden_publishers = lines(box.value); ctx.changed(); });
  return [
    detailsCard(ctx),
    card("Releases: a second source", "ComicVine lists most comics only around the day they come out. TalkHard is the weekly list Mylar uses, run by its volunteers, and fills in this week and next until ComicVine catches up. It needs no account, and is asked only for the week, once a day. Covers ComicVine doesn't have yet come from Image Comics' and Penguin Random House's own pages and, with your account, Metron.",
      checkbox(ctx, D.releases_talkhard, (v) => { D.releases_talkhard = v; }, "Also use TalkHard")),
    card("Releases: publishers left out", "Left out of the Releases page, one per line. Your own series always show.", box),
    coverNamesCard(ctx),
  ];
}

/* ---------- 5. Display ---------- */
function picker(ctx, key, title, hint) {
  const chosen = ctx.D.display[key];
  const list = el("ol", {class: "picks"});
  chosen.forEach((f, n) => {
    const move = (d) => { const k = n + d; [chosen[n], chosen[k]] = [chosen[k], chosen[n]]; ctx.draw(); };
    list.append(el("li", {},
      el("span", {text: FIELD_NAMES[f] || f}),
      el("span", {class: "right"},
        el("button", {type: "button", "aria-label": "Move " + FIELD_NAMES[f] + " up", icon: "up", disabled: n === 0, onclick: () => move(-1)}),
        el("button", {type: "button", "aria-label": "Move " + FIELD_NAMES[f] + " down", icon: "down", disabled: n === chosen.length - 1, onclick: () => move(1)}),
        el("button", {icon: "remove", type: "button", "aria-label": "Remove " + FIELD_NAMES[f], text: "Remove", onclick: () => { chosen.splice(n, 1); ctx.draw(); }}))));
  });
  if (!chosen.length) list.append(el("li", {class: "muted", text: "Nothing: only the badges and buttons show."}));
  const unused = ctx.S.fields.filter(f => !chosen.includes(f));
  const add = el("select", {"aria-label": "Add a field to " + title},
    el("option", {value: "", text: unused.length ? "Add a field…" : "All fields are shown"}),
    ...unused.map(f => el("option", {value: f, text: FIELD_NAMES[f] || f})));
  add.disabled = !unused.length;
  add.addEventListener("change", () => { if (add.value) { chosen.push(add.value); ctx.draw(); } });
  return card(title, hint, list, add);
}

export function display(ctx) {
  return [card("Start page", null,
      checkbox(ctx, ctx.D.start_dashboard !== false, (v) => { ctx.D.start_dashboard = v; },
        "Open the app on the Dashboard (off: on the Library)")),
    el("div", {class: "cards two"},
    picker(ctx, "cards", "On cover cards", "Shown under each cover in a series' gallery, in this order."),
    picker(ctx, "list", "List columns", "The columns of a series' list view, in this order."))];
}

/* ---------- 6. Backups ---------- */
/* ---------- Notifications (kept by /api/settings/notifications) ---------- */
export function takeNotifications(ctx, raw) {
  ctx.NOT = {raw, draft: takeNotify(raw)};
  ctx.NOT.saved = JSON.stringify(notifyBody(ctx.NOT.draft));
}
export const notificationsBody = (ctx) => notifyBody(ctx.NOT.draft);

function notifyCard(ctx, p) {
  const q = ctx.NOT.draft.providers[p.id];
  const out = el("span", {class: "small muted"});
  const test = el("button", {icon: "test", type: "button", text: "Send test", title: "Sends with the saved settings: save first"});
  test.onclick = async () => {
    test.disabled = true; out.textContent = "sending…"; out.className = "small muted";
    try { await api("/api/notifications/" + p.id + "/test", {}); out.textContent = "sent"; out.className = "small ok"; }
    catch (e) { out.textContent = e.message; out.className = "small bad"; }
    test.disabled = false;
  };
  const fields = p.fields.map((f) => {
    if (f.secret) return field(f.label, secret(ctx, p.label + " " + f.label, q.secrets[f.id]));
    if (f.choices) {
      const s = el("select", {"aria-label": p.label + " " + f.label},
        ...f.choices.map((c) => el("option", {value: c, text: c, selected: q.values[f.id] === c})));
      s.addEventListener("change", () => { q.values[f.id] = s.value; ctx.changed(); });
      return field(f.label, s);
    }
    return textInput(ctx, f.label, String(q.values[f.id] ?? ""), (v) => { q.values[f.id] = f.id === "port" ? (v.trim() === "" ? "" : Number(v) || v) : v; },
      "text", f.id === "server" || f.id === "to" || f.id === "host" ? "wide" : "");
  });
  return card([p.label],
    null,
    checkbox(ctx, q.enabled, (v) => { q.enabled = v; ctx.draw(); }, "Send notifications with " + p.label),
    ...(q.enabled ? [
      el("div", {class: "notify-fields"}, ...fields),
      el("div", {class: "small muted", text: "Send when:"}),
      ...NOTIFY_EVENTS.map((e) => checkbox(ctx, q.events.includes(e.id), (v) => {
        q.events = v ? [...q.events, e.id] : q.events.filter((x) => x !== e.id);
      }, e.label)),
      el("div", {class: "acts"}, test, out)] : []));
}

export function notifications(ctx) {
  if (!ctx.NOT) return [el("div", {class: "muted", text: "Notifications aren't available."})];
  const d = ctx.NOT.draft;
  return [
    card("How often", "Each message as it happens, or one round-up a day.",
      checkbox(ctx, d.digest, (v) => { d.digest = v; }, "One daily digest at 08:00 instead (a source down still comes at once)")),
    ...NOTIFY_PROVIDERS.map((p) => notifyCard(ctx, p)),
  ];
}

/* ---------- the login: its buttons act at once ---------- */
function drawQr(canvas, text) {
  const rows = qr(text), quiet = 4, n = rows.length + quiet * 2, s = 8, g = canvas.getContext("2d");
  canvas.width = canvas.height = n * s;
  g.fillStyle = "#fff"; g.fillRect(0, 0, n * s, n * s);  // black on white in the dark theme too: cameras want it
  g.fillStyle = "#000";
  rows.forEach((r, y) => r.forEach((on, x) => { if (on) g.fillRect((x + quiet) * s, (y + quiet) * s, s, s); }));
}

export function login(ctx) {
  const box = el("div", {class: "cards"}, el("div", {class: "muted", text: "Loading…"}));
  const act = async (btn, path, body, said) => {
    btn.disabled = true;
    try { const a = await api(path, body); draw(a); ctx.say(said); return a; }
    catch (e) { ctx.say(e.message); btn.disabled = false; return null; }
  };
  const when = (t) => new Date(t * 1000).toLocaleString();

  function passwordCard(a) {
    if (!a.here) return card("Password", "It can only be changed on the computer Bag & Board runs on.");
    const one = el("input", {type: "password", autocomplete: "new-password", "aria-label": "New password", maxlength: "200"});
    const two = el("input", {type: "password", autocomplete: "new-password", "aria-label": "New password again", maxlength: "200"});
    const btn = el("button", {icon: "save", type: "button", class: "primary", text: a.ready ? "Change password" : "Set password"});
    btn.onclick = () => {
      const problem = passwordProblem(one.value, two.value);
      if (problem) return ctx.say(problem);
      if (a.ready && !confirm("Change the password? Every device has to log in again, and reader apps need new passwords.")) return;
      act(btn, "/api/access/password", {password: one.value}, "password set");
    };
    return card("Password", a.ready
      ? "Set. Other devices need it once, then stay logged in. This computer doesn't, at localhost."
      : "Not set, so no other device can open the app. Use one you don't use anywhere else.",
      field("New password", one), field("The same again", two), el("div", {class: "acts"}, btn));
  }

  // scan it with a tablet's or phone's camera and it's logged in: the code works once, for five minutes
  function qrCard(a) {
    if (!a.network.length) return card("Add a device", "Only this computer can open the app now. To let others in, add listen = network under [app] in config.ini and restart.");
    if (!a.ready) return card("Add a device", "Set a password first.");
    const out = el("div", {class: "qr-out"});
    const where = el("select", {"aria-label": "Address"}, ...a.network.map((n) => el("option", {value: n, text: n + ":" + a.port})));
    const btn = el("button", {icon: "add", type: "button", class: "primary", text: "Show a QR code"});
    let shown = 0;  // which code is on show: an older one's timer leaves a newer one alone
    btn.onclick = async () => {
      btn.disabled = true;
      const mine = ++shown, had = new Set(a.keys.map((k) => k.id));
      try {
        const {code, minutes} = await api("/api/access/pair", {});
        const c = el("canvas", {class: "qr", role: "img", "aria-label": "QR code that logs a device in"});
        drawQr(c, "http://" + where.value + ":" + a.port + "/#pair=" + code);
        out.replaceChildren(c, el("div", {class: "small", text: "Scan it with the device's camera and open the link. It logs in one device, within " + minutes + " minutes. Don't share a picture of it."}));
        relabel(btn, "Show a new one"); btn.disabled = false;
        const end = Date.now() + minutes * 60000;
        const look = async () => {
          if (!out.isConnected || mine !== shown) return;
          if (Date.now() > end) { out.replaceChildren(el("div", {class: "small muted", text: "That code has run out."})); return; }
          const now = await api("/api/access").catch(() => null);
          const fresh = now && now.keys.find((k) => k.kind === "device" && !had.has(k.id));
          if (fresh && out.isConnected && mine === shown) { draw(now); ctx.say(fresh.name + " logged in"); return; }
          setTimeout(look, 3000);
        };
        setTimeout(look, 3000);
      } catch (e) { ctx.say(e.message); btn.disabled = false; }
    };
    where.onchange = () => { shown++; out.replaceChildren(); };
    return card("Add a device", "Log a tablet or phone in without typing. It has to be on this network.",
      a.network.length > 1 ? field("Address", where) : null, el("div", {class: "acts"}, btn), out);
  }

  function keyRow(k) {
    const out = el("button", {icon: "close", type: "button", class: "small", text: k.kind === "app" ? "End" : "Log out",
      "aria-label": (k.kind === "app" ? "End the password of " : "Log out ") + k.name});
    out.onclick = () => (k.this ? leaveHere(out) : act(out, "/api/access/forget", {id: k.id}, k.name + (k.kind === "app" ? " ended" : " logged out")));
    return el("div", {class: "key-row"}, el("div", {}, el("strong", {text: k.name}), k.this ? el("span", {class: "badge", text: "This device"}) : null,
      el("div", {class: "muted small", text: "Last used " + when(k.used) + ", since " + when(k.created)})), out);
  }
  async function leaveHere(btn) {
    btn.disabled = true;
    try { await api("/api/logout", {}); location.reload(); } catch (e) { ctx.say(e.message); btn.disabled = false; }
  }

  function draw(a, made = null) {
    const devices = a.keys.filter((k) => k.kind === "device"), apps = a.keys.filter((k) => k.kind === "app");
    const all = el("button", {icon: "close", type: "button", text: "Log out all"});
    all.onclick = () => { if (confirm("Log out every device?")) act(all, "/api/access/forget", {id: "all"}, "all logged out"); };
    const name = el("input", {type: "text", "aria-label": "The app's name", placeholder: "Panels on the tablet", maxlength: "60"});
    const add = el("button", {icon: "add", type: "button", text: "Make a password"});
    add.onclick = async () => {
      add.disabled = true;
      try { const r = await api("/api/access/apps", {name: name.value}); draw(r, r.password); }
      catch (e) { ctx.say(e.message); add.disabled = false; }
    };
    box.replaceChildren(passwordCard(a), qrCard(a),
      card("Logged-in devices", "Each has its own key, which ends once it's gone 90 days unused.",
        ...(devices.length ? devices.map(keyRow) : [el("div", {class: "small muted", text: "None."})]),
        devices.length > 1 ? el("div", {class: "acts"}, all) : null),
      card("Reader apps", "A password for an app that reads over OPDS. It can browse and read your comics, and change nothing. Any user name will do.",
        ...apps.map(keyRow),
        made ? el("div", {class: "app-password"}, el("div", {class: "small", text: "Type this into the app now. It isn't shown again:"}), el("code", {text: made})) : null,
        field("The app's name", name), el("div", {class: "acts"}, add)),
      a.network.length ? card("Address", "Other devices open the app here. Keep it to your own network: anyone listening in on that network could copy a password.",
        ...a.network.map((n) => el("code", {text: "http://" + n + ":" + a.port}))) : null);
  }
  api("/api/access").then((a) => draw(a)).catch((e) => box.replaceChildren(el("div", {class: "bad", text: e.message})));
  return [box];
}

export function backups(ctx) {
  const D = ctx.D;
  const state = el("div", {class: "small muted", text: "…"});
  const shown = (b) => {
    state.textContent = b.newest
      ? `Newest backup: ${new Date(b.newest.at).toLocaleString()} (${(b.newest.size / 1048576).toFixed(1)} MB) · ${b.kept} kept`
      : "No backup yet.";
  };
  api("/api/backups").then(shown).catch(e => { state.textContent = e.message; });
  const now = el("button", {icon: "backup", type: "button", text: "Back up now"});
  now.onclick = async () => {
    now.disabled = true;
    try { shown(await api("/api/backups", {})); ctx.say("backed up"); } catch (e) { ctx.say(e.message); }
    now.disabled = false;
  };
  return [card("App database",
    "The catalogue, filing history and settings are copied every day after 03:00; 7 days and 4 weeks are kept. Backups hold your saved keys and logins: keep the folder private.",
    textInput(ctx, "Backup folder", D.backup_dir, v => { D.backup_dir = v; }, "text", "wide"), state,
    el("div", {class: "acts"}, now))];
}
