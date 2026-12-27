// Import page helpers: pure, so they are tested without a browser.

const CHIP = {sure: "digital", likely: "scan", unsure: ""};

// A folder's import guess as a badge: how sure, and how many of its files match the likeliest volume
export function guessChip(g) {
  if (!g) return null;
  if (g.state === "error") return {text: g.error || "ComicVine failed", cls: "dead"};
  if (g.state === "waiting") return {text: "waiting for a ComicVine key", cls: ""};
  const files = (g.count || 0) + " file" + (g.count === 1 ? "" : "s");
  const tail = " · " + (g.matched || 0) + " of " + files + (g.count === 1 ? " matches" : " match");
  if (g.state === "undone") return {text: "import undone" + tail, cls: ""};
  return {text: g.confidence + tail, cls: CHIP[g.confidence] || ""};
}

// Folders Import all sure would import
export function sureCount(plans) {
  return plans.filter(p => p.action === "add" && p.guess && p.guess.state === "done" &&
                           p.guess.confidence === "sure" && p.guess.best).length;
}

// One ComicVine candidate in a pick list
export function candidateLabel(v) {
  const parts = [v.name + (v.start_year ? " (" + v.start_year + ")" : "")];
  if (v.publisher) parts.push(v.publisher);
  parts.push((v.issues || 0) + " issue" + (v.issues === 1 ? "" : "s"));
  if (v.matched != null) parts.push(v.matched + " file" + (v.matched === 1 ? " matches" : "s match"));
  if (v.in_catalogue) parts.push("in your catalogue");
  return parts.join(" · ");
}

// the folder's own name when it isn't the volume's (case, punctuation and "the" aside), else null
export function otherName(guess, volume) {
  const flat = (s) => String(s || "").normalize("NFKD").toLowerCase().replace(/&/g, " and ").replace(/[^\p{L}\p{N}]+/gu, " ").replace(/\bthe\b/g, " ").replace(/\s+/g, " ").trim();
  return flat(guess) && flat(volume) && flat(guess) !== flat(volume) ? String(guess).trim() : null;
}
