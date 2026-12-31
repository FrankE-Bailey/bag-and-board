// Pure: what the dashboard says, from the reports the app already serves. A report that failed to load is null
// and its lines are left out.

const n = (v) => Number(v).toLocaleString("en-US");
const plural = (k, one, many) => n(k) + " " + (k === 1 ? one : many);

// one entry per thing waiting on you: {text, view (the page that sorts it out), bad (a failure), hint}
export function needsYou({queue, library, deadEnds, drop, waiting: more} = {}) {
  const out = [];
  const items = (queue && queue.items) || [];
  const held = items.filter((i) => i.held).length;
  const failed = items.filter((i) => !i.held && i.state === "failed").length;
  if (held) out.push({text: plural(held, "filing held", "filings held"), bad: true, hint: "Retry filing from the Queue"});
  if (failed) out.push({text: plural(failed, "download failed", "downloads failed"), bad: true, hint: "See the Queue"});
  if (library && library.unmatched) out.push({text: n(library.unmatched) + " to import", view: "unmatched"});
  if (library && library.duplicates) out.push({text: plural(library.duplicates, "duplicate", "duplicates"), view: "duplicates"});
  const dead = deadEnds && deadEnds.issues ? deadEnds.issues.length : 0;
  if (dead) out.push({text: plural(dead, "dead end", "dead ends"), view: "dead-ends"});
  const waiting = drop && drop.waiting ? drop.waiting.length : 0;
  if (waiting) out.push({text: waiting + " waiting in the drop folder", view: "unmatched"});
  for (const s of (more && more.swaps) || []) out.push({text: s.name + " can be replaced with " + (s.way === "trades" ? "trades" : "single issues"), view: "series", params: {id: s.comic_id}});
  if (more && more.variants) out.push({text: plural(more.variants, "variant cover to collect", "variant covers to collect"), view: "variants"});
  if (more && more.damaged) out.push({text: plural(more.damaged, "damaged comic", "damaged comics"), view: "damaged",
    hint: "Comics with bad or missing pages"});
  if (more && more.bundles) out.push({text: plural(more.bundles, "possible bundle", "possible bundles"), view: "bundles",
    hint: "Files that look like they hold several issues"});
  return out;
}

export function readingLine(x) {
  if (x.kind === "progress") return Math.round((x.progress || 0) * 100) + "% read";
  if (x.kind === "list") return "Next in " + x.list;
  return "Next in the series";
}

function since(iso, now) {
  const days = Math.floor((new Date(now).setHours(0, 0, 0, 0) - new Date(Date.parse(iso)).setHours(0, 0, 0, 0)) / 864e5);
  return days <= 0 ? "today" : days === 1 ? "yesterday" : days + " days ago";
}

// the Library section's figures: {label, value, view}
export function libraryNumbers({library, catalogue, wanted, explore, backups, now} = {}) {
  const out = [];
  if (catalogue) out.push({label: "Series", value: n(catalogue.series), view: "library"});
  if (library) {
    out.push({label: "Comic files", value: n(library.files)});
    const known = (library.digital || 0) + (library.scans || 0);
    if (known) out.push({label: "Digital", value: Math.round((100 * library.digital) / known) + "%"});
  }
  if (wanted) out.push({label: "Wanted", value: plural(wanted.series.reduce((s, x) => s + (x.wanted || 0), 0), "issue", "issues"), view: "wanted"});
  if (library) {
    out.push({label: "Scans to upgrade", value: n(library.upgradable || 0), view: "upgrade"});
    out.push({label: "Variant covers", value: n(library.variants || 0)});
  }
  const d = explore && explore.details;
  if (d && d.total) out.push({label: "ComicVine details", value: Math.floor((100 * d.fetched) / d.total) + "%"});
  if (backups) out.push({label: "Last backup", value: backups.newest ? since(backups.newest.at, now) : "none yet"});
  return out;
}
