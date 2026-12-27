// Pure: words for reading lists and story arcs. No DOM.
export const GROUP_NAMES = {have: "Have", wanted: "Wanted", skipped: "Skipped", missing: "Not in catalogue"};
const plural = (n, w) => n + " " + w + (n === 1 ? "" : "s");

export function itemLabel(i) {
  if (i.series == null && i.number == null) return "No details yet";
  return (i.series || "?") + " #" + (i.number == null ? "?" : i.number);
}

export function countsText(items) {
  const c = {};
  for (const i of items) c[i.group] = (c[i.group] || 0) + 1;
  const parts = Object.keys(GROUP_NAMES).filter((g) => c[g]).map((g) => GROUP_NAMES[g] + " " + c[g]);
  return parts.length ? parts.join(" · ") : "Empty";
}

// whether a list follows a story arc or a franchise, so it isn't edited by hand
export const followed = (l) => !!(l.arc_id || l.franchise_id);

export function orderText(l) {
  if (l.arc_id) return "ComicVine's reading order, refreshed monthly";
  return l.franchise_id ? "every issue by cover date, new ones added by themselves" : "your order";
}

// ComicVine writes an unknown date as 0000-00-00
export const dateText = (d) => (d && !d.startsWith("0000") ? d : "");

export function summaryText(l) {
  return (l.arc_id ? "Story arc · " : l.franchise_id ? "Franchise · " : "") + plural(l.count, "issue") + " · " + l.have + " in the library";
}

export function wantResult(r) {
  const out = [r.wanted ? "Wanted " + plural(r.wanted, "issue") : "Nothing new to want"];
  if (r.added.length) out.push("added " + r.added.join(", "));
  if (r.no_details) out.push(plural(r.no_details, "issue") + " " + (r.no_details === 1 ? "has" : "have") + " no details yet (Get details first)");
  if (r.failed.length) out.push("couldn't add " + r.failed.join("; "));
  return out.join("; ");
}
