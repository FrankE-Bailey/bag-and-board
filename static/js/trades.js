// Pure: series formats, their badges and issue labels, and the Trades strip's summary line. No DOM.

export const FORMATS = {issues: "Issues", trade: "Trade", oneshot: "One-shot", gn: "Graphic novel", hc: "Hardcover"};
// what to want of a series being added
export const WANTS = {all: "Every issue", new: "Only new issues", none: "Nothing yet"};
const WANT_SAYS = {all: "Every issue is wanted. Automatic search, when it's on, downloads the ones it finds.",
  new: "Issues out from today on are wanted. The older ones are skipped until you want them.",
  none: "Nothing is wanted, and the series is paused: no searching until you resume it."};
export const wantSays = (w) => WANT_SAYS[w] || WANT_SAYS.all;
const BADGES = {trade: "TPB", oneshot: "One-shot", gn: "GN", hc: "HC"};

export const collected = (fmt) => fmt === "trade" || fmt === "gn" || fmt === "hc";
export const badge = (fmt) => BADGES[fmt] || "";

// "Vol. 5" for a numbered run of trades; a one-book trade is "Vol. 5" when its own volume is known, else "The book";
// "#5" for anything else
export function issueLabel(fmt, count, number, tradeVolume) {
  if (collected(fmt)) {
    if (count > 1) return "Vol. " + number;
    return tradeVolume ? "Vol. " + tradeVolume : "The book";
  }
  return "#" + number;
}

export function tradesSummary(t) {
  const parts = [];
  if (t.in_catalogue.length) parts.push(t.in_catalogue.length + " in the catalogue");
  if (t.on_comicvine.length) parts.push(t.on_comicvine.length + " more on ComicVine");
  if (t.hidden) parts.push(t.hidden + " hidden");
  return parts.length ? parts.join(" · ") : "No trades found yet";
}
