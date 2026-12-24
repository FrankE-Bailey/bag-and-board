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
