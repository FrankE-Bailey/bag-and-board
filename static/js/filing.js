// Pure: wording for the switchover setting and the filing history. No DOM.

// the spec's switchover table
export const POSITIONS = [
  {n: 1, title: "Mylar files (start here)", who: "Mylar, via forceProcess and today's 10-minute fallback", mylar: "Running as now"},
  {n: 2, title: "App files", who: "The app", mylar: "Running, and told to recheck so it stays in step"},
  {n: 3, title: "Mylar off", who: "The app", mylar: "Not contacted"},
];

// A finished download waiting to be filed: the app files it once Mylar is off.
export function handOff(mylarOff) {
  return mylarOff ? "filing…" : "handing to Mylar…";
}

// Switched over for good (position 3, and positions 1 and 2 closed by edits made here): one line, no table.
export function switchoverDone(position, closed) {
  return position === 3 && closed ? "Bag & Board runs on its own: it searches, downloads, files and adds series itself." : null;
}

export function describeBatch(b) {
  const n = (b.entries || []).length;
  const parts = [b.title, n ? `${n} change${n === 1 ? "" : "s"}` : "nothing changed"];
  if (b.undone_at) parts.push("undone");
  return parts.join(" · ");
}

export function undoLines(problems) {
  return problems && problems.length ? ["Undone, except:", ...problems] : ["Undone."];
}

// How long the tag-everything run will take at the hourly ComicVine allowance, in words.
export function estimateText(hours) {
  if (!(hours > 0)) return "nothing to do";
  const min = hours * 60;
  if (min < 10) return `about ${Math.max(1, Math.round(min))} min`;
  if (min < 60) return `about ${Math.round(min / 10) * 10} min`;
  if (hours < 24) return `about ${Math.round(hours)} h`;
  const d = Math.round(hours / 24);
  return `about ${d} day${d === 1 ? "" : "s"}`;
}

const OPS = {mkdir: "made folder", move: "moved", recycle: "to the Recycle Bin", edit: "edited", created: "made",
             retag: "wrote ComicInfo.xml into"};
export function opLabel(op) { return OPS[op] || op; }
