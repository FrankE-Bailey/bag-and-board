// Pure formatting: no DOM, so node --test can run it.

export function size(b) {
  if (!b) return "";
  const u = ["B", "KB", "MB", "GB"]; let i = 0;
  while (b >= 1024 && i < u.length - 1) { b /= 1024; i++; }
  return b.toFixed(i > 1 ? 1 : 0) + " " + u[i];
}

// "2 seconds ago", "15 minutes ago", "yesterday 14:05", then the date
export function ago(t, now = new Date()) {
  const d = new Date(t * 1000), s = Math.max(0, Math.floor((now - d) / 1000));
  const n = (k, unit) => k + " " + unit + (k === 1 ? "" : "s") + " ago";
  if (s < 60) return n(s, "second");
  if (s < 3600) return n(Math.floor(s / 60), "minute");
  const midnight = (x) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
  const days = Math.round((midnight(now) - midnight(d)) / 86400000), hm = d.toTimeString().slice(0, 5);
  if (days === 0) return n(Math.floor(s / 3600), "hour");
  if (days === 1) return "yesterday " + hm;
  return d.toLocaleDateString(undefined, {day: "numeric", month: "short"}) + " " + hm;
}

export function day(t) {
  return new Date(t * 1000).toLocaleDateString(undefined, {day: "numeric", month: "short"});
}

// A search's empty result: an Upgrade search only takes digital releases, so its "nothing" means no digital one.
// kind: true for an upgrade search, "variants" for a variant search, false for a search for missing issues
export function nothingFound(upgrade, hidden) {
  const head = upgrade === "variants" ? "No new variant covers found" : upgrade ? "No digital release found" : "Nothing found";
  return hidden ? head + " (" + hiddenLine(upgrade, hidden) + ")" : head;
}
export function hiddenLine(upgrade, hidden) {
  return hidden + (upgrade === "variants" ? " copies of the issue, covers you have and non-matching hidden"
    : upgrade ? " scans and other results hidden" : " non-matching hidden");
}
export function cancelledLine(j) {
  const p = j.progress || {};
  if (j.stopped && j.whole) return "You stopped this search before it finished.";
  return j.stopped ? "You stopped this search after " + (p.done || 0) + " of " + p.total + " issue" + (p.total === 1 ? "" : "s") + "."
    : "This search was replaced by a newer one.";
}

// a file name from its issue number on ("Batman 149 (1962).cbr" → "149 (1962).cbr"), for places that already show the series
// a variant's file name without its label in (...) or [...], which the card already shows as its title
export function withoutLabel(name, label) {
  const l = String(label || "").trim().replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  if (!l) return name;
  const tidy = (s) => s.replace(/\s{2,}/g, " ").replace(/\s+(?=\.\w+$)/, "").trim();
  const bracketed = name.replace(new RegExp("\\s*[(\\[]\\s*" + l + "\\s*[)\\]]", "ig"), "");
  return tidy(bracketed !== name ? bracketed : name.replace(new RegExp("(^|\\s)" + l + "(?=[\\s.(\\[]|$)", "ig"), "$1"));
}

export function fromIssue(name, number) {
  const n = String(number || "").replace(/^0+(?=\d)/, "").replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  if (!n) return name;
  const m = new RegExp("\\s((?:annual\\s+)?0*" + n + ")(?=[\\s.(]|$)", "i").exec(name);
  return m ? name.slice(m.index + 1) : name;
}

// a variant file's covers as cards: its label alone, or each cover in it by its own name. n null: its first page
export function coversIn(label, inside) {
  if (!inside || !inside.length) return [{n: null, title: label, of: ""}];
  if (inside.length === 1) return [{n: inside[0].n, title: label, of: ""}];
  return inside.map((c, i) => ({n: c.n, title: c.title || label, of: " · cover " + (i + 1) + " of " + inside.length}));
}
