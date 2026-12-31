// Pure: wording for the filing history. No DOM.

export function describeBatch(b) {
  const n = (b.entries || []).length;
  const parts = [b.title, n ? `${n} change${n === 1 ? "" : "s"}` : "nothing changed"];
  if (b.undone_at) parts.push("undone");
  return parts.join(" · ");
}

export function undoLines(problems) {
  return problems && problems.length ? ["Undone, except:", ...problems] : ["Undone."];
}

// How long fetching the rest of ComicVine's details will take at the hourly allowance, in words.
export function estimateText(hours) {
  if (!(hours > 0)) return "nothing to do";
  const min = hours * 60;
  if (min < 10) return `about ${Math.max(1, Math.round(min))} min`;
  if (min < 60) return `about ${Math.round(min / 10) * 10} min`;
  if (hours < 24) return `about ${Math.round(hours)} h`;
  const d = Math.round(hours / 24);
  return `about ${d} day${d === 1 ? "" : "s"}`;
}

const OPS = {mkdir: "made folder", move: "moved", recycle: "to the Recycle Bin", edit: "edited", copy: "copied",
             import: "added series", remove: "removed series", replace: "replaced"};
export function opLabel(op) { return OPS[op] || op; }

// One journal entry's subject: "a → b" for a move or copy, an import's folder, else its path
export function entryText(e) {
  if (e.op === "move" || e.op === "copy") return e.src + "  →  " + e.dst;
  if (e.op === "import") {
    try { const d = JSON.parse(e.src); return d.folder + " (ComicVine " + d.comic_id + ")"; } catch (x) { return e.src; }
  }
  if (e.op === "remove") {
    try { const d = JSON.parse(e.src); return d.label + " (ComicVine " + d.comic_id + ")"; } catch (x) { return e.src; }
  }
  return e.src;
}
