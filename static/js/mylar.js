// Import from Mylar: what one import did, in plain lines for the Settings card.
const n = (x) => Number(x || 0).toLocaleString("en-US");
const s = (x, word) => n(x) + " " + word + (x === 1 ? "" : "s");

export function summaryLines(o) {
  const out = [];
  out.push(o.series ? `Imported ${n(o.series)} series and ${s(o.issues, "issue")}.`
    : "No new series: every series in that Mylar is here already.");
  if (o.skipped && o.skipped.length) {
    const shown = o.skipped.slice(0, 10).join(", ");
    out.push("Already here, left as they were: " + shown + (o.skipped.length > 10 ? " and " + (o.skipped.length - 10) + " more" : "") + ".");
  }
  if (o.library && o.library.length) out.push("Library folder" + (o.library.length > 1 ? "s" : "") + " added: " + o.library.join(", ") + ". A library scan has started.");
  if (o.comicvine === "added") out.push("ComicVine key added.");
  if (o.comicvine === "kept") out.push("ComicVine key: kept the one you already had.");
  if (o.usenet === "added") {
    const parts = [o.sab ? "SABnzbd" : null, o.indexers ? s(o.indexers, "indexer") : null].filter(Boolean);
    out.push("Usenet is on: " + parts.join(" and ") + " added.");
  }
  if (o.usenet === "kept") out.push("Usenet: kept your own settings.");
  for (const note of o.notes || []) out.push(note.replace(/\.?$/, "."));
  if (o.batch) out.push("Changed your mind? Undo it in Filing history.");
  return out;
}
