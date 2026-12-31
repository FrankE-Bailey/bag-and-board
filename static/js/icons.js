// The app's own icons: outlines over a slipped layer of ink, all in static/icons.svg. The colours are app.css's (svg.ic).
const SVG = "http://www.w3.org/2000/svg";

// one icon by its name in icons.svg. It's decoration: the text or aria-label beside it says what it means
export function icon(name, cls) {
  const s = document.createElementNS(SVG, "svg");
  s.setAttribute("class", "ic" + (cls ? " " + cls : ""));
  s.setAttribute("viewBox", "0 0 24 24");
  s.setAttribute("aria-hidden", "true");
  const use = document.createElementNS(SVG, "use");
  use.setAttribute("href", "/static/icons.svg#" + name);
  s.append(use);
  return s;
}

// the icon for a badge, by the badge's own class; undefined for one without
export const BADGE_ICONS = {wanted: "wanted", scan: "scan", digital: "digital", dead: "deadend", missing: "missing", variant: "variant"};

// the icon of each page, by its name in the address: the menu's, and any link that leads there
export const VIEW_ICONS = {home: "dashboard", library: "library", releases: "releases", explore: "explore", lists: "lists", pile: "pages", keys: "key", diary: "read",
  wanted: "wanted", upgrade: "upgrade", "dead-ends": "deadend", unmatched: "import", duplicates: "duplicates", damaged: "damaged", "better-copies": "damaged", variants: "variant",
  rename: "edit", history: "history", "auto-log": "pull", settings: "settings", bundles: "bundle", connecting: "connecting", "extra-covers": "extra"};

// an issue on a reading list or in a story arc, by its group
export const GROUP_ICONS = {have: "bagged", wanted: "wanted", skipped: "skip", missing: "missing"};

// how an issue stands, for the start of its row: [icon, class]. The class (ink-…) sets its colours in app.css
export function stateIcon(i) {
  if (/^Have/.test(i.status)) return ["bagged", "state ink-have"];
  if (i.status === "Wanted") return ["wanted", "state ink-want"];
  if (i.status === "Dead end") return ["deadend", "state ink-bad"];
  if (i.status === "Not out yet") return ["releases", "state ink-wait"];
  return ["missing", "state ink-wait"];
}
