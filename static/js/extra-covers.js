// Pure: the Extra covers page's wording and choices. No DOM.

export function coversLine(f) {
  if (f.covers == null) return f.inside ? (f.inside === 1 ? "one page is" : f.inside + " pages are") + " named as another cover" : "";
  return f.covers ? "says it has " + f.covers + " covers" : "says it has more than one cover";
}

// how far the look inside the library's comics has got, while it's under way
export function lookingLine(p) {
  return p && p.checked < p.total ? "Still looking inside your comics: " + p.checked.toLocaleString("en-US") + " of " + p.total.toLocaleString("en-US")
    + " so far. More may turn up here." : "";
}

// what Save sends: the ticked pages in order, with their names trimmed. ticks: Map of page number -> name
export function picks(ticks) {
  return [...ticks].sort((a, b) => a[0] - b[0]).map(([n, name]) => ({n, name: String(name || "").trim()}));
}

export function savedLine(r) {
  const parts = [];
  if (r.saved) parts.push("Saved " + r.saved + " cover" + (r.saved === 1 ? "" : "s") + ".");
  if (r.skipped.length) parts.push(r.skipped.join("; ") + ".");
  return parts.join(" ") || "Nothing saved.";
}
