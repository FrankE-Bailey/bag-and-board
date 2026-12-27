// Pure: the Extra covers page's wording and choices. No DOM.

export function coversLine(f) {
  return f.covers ? "says it has " + f.covers + " covers" : "says it has more than one cover";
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
