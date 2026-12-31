// Pure: the main menu, the tabs under it, what waits on each page, and the connections in a word.

// text, the page it opens (view), its icon; tabs: [page, text]; also: pages that belong under a tab without one of their own
export const MENU = [
  {text: "Dashboard", view: "home", icon: "dashboard"},
  {text: "Library", view: "library", icon: "library", tabs: [["library", "Series"], ["variants", "Variants"], ["keys", "Key issues"]]},
  {text: "Reading", view: "lists", icon: "read", tabs: [["lists", "Lists"], ["pile", "Read next"], ["diary", "Diary"]]},
  {text: "Releases", view: "releases", icon: "releases"},
  {text: "Explore", view: "explore", icon: "explore"},
  {text: "Wanted", view: "wanted", icon: "wanted",
    tabs: [["wanted", "Wanted"], ["upgrade", "Upgrade"], ["dead-ends", "Dead ends"], ["auto-log", "Download log"]]},
  {text: "Upkeep", view: "unmatched", icon: "sweep", news: true, tabs: [["unmatched", "Import"], ["duplicates", "Duplicates"], ["damaged", "Damaged"],
    ["bundles", "Bundles"], ["rename", "Rename files"], ["history", "Filing history"]]},
  {text: "Settings", view: "settings", icon: "settings"},
].map((m) => ({...m, tabs: (m.tabs || []).map(([view, text]) => ({view, text}))}));

const UNDER = {series: "library", "variants-of": "library", "extra-covers": "variants", connecting: "variants",
  all: "wanted", "find-variants": "wanted", "better-copies": "damaged"};
const NEWS = MENU.filter((m) => m.news).flatMap((m) => m.tabs.map((t) => t.view));

// where a page sits: {item, tab}, each null when it has none (the reader)
export function placeOf(view) {
  const v = UNDER[view] || view;
  const item = MENU.find((m) => m.view === v || m.tabs.some((t) => t.view === v)) || null;
  return {item, tab: (item && item.tabs.find((t) => t.view === v)) || null};
}

// page -> how much waits there, from the reports that loaded
export function counts({library, waiting, dead, drop} = {}) {
  const out = {};
  if (library) {
    out.unmatched = (library.unmatched || 0) + ((drop && drop.waiting && drop.waiting.length) || 0);
    out.duplicates = library.duplicates || 0;
  }
  if (waiting) { out.damaged = waiting.damaged || 0; out.bundles = waiting.bundles || 0; out.variants = waiting.variants || 0; }
  if (dead && dead.issues) out["dead-ends"] = dead.issues.length;
  return out;
}

// how much there was when each Upkeep page was last opened: view is the page open now
export function seenNow(seen, now, view) {
  const out = {...seen}, open = UNDER[view] || view;
  for (const v of NEWS) if (v in now) out[v] = v === open || !(v in out) ? now[v] : Math.min(out[v], now[v]);
  return out;
}

// page -> how many came since
export function fresh(seen, now) {
  return Object.fromEntries(NEWS.filter((v) => v in now && v in seen && now[v] > seen[v]).map((v) => [v, now[v] - seen[v]]));
}

// the page a button opens: its first with something new, or its own
export const target = (item, news) => (item.tabs.find((t) => news[t.view]) || item).view;

const SOURCES = [["dc", "AirDC++"], ["easynews", "Easynews"], ["usenet", "Usenet"], ["getcomics", "GetComics"], ["torrents", "Torrents"], ["soulseek", "Soulseek"]];
// [{cls, text, title}]: one when all is well, or one for each connection that isn't
export function healthPills(h) {
  if (h.catalogue === "server not reachable") return [{cls: "bad", text: "Bag & Board isn't answering"}];
  const src = h.sources || {dc: h.airdcpp}, on = SOURCES.filter(([k]) => src[k] && src[k] !== "off");
  const bad = on.map(([k, name]) => [name, k === "dc" ? h.airdcpp : src[k]]).filter(([, v]) => v !== "ok")
    .map(([name, v]) => ({cls: v === "connecting" ? "" : "bad", text: name + ": " + String(v).replaceAll("_", " ")}));
  if (h.catalogue !== "ok") bad.unshift({cls: "bad", text: "Catalogue: error"});
  if (bad.length) return bad;
  if (!on.length) return [{cls: "bad", text: "No sources on"}];
  return [{cls: "ok", text: "All connected", title: ["Catalogue", ...on.map(([, name]) => name)].join(", ")}];
}
