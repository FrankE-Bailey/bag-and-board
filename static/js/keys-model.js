// Pure: key issues (keys.py): who first appears in them, and which to show. No DOM.
export function keyText(who, most = 8) {
  const more = who.length - most;
  return (who.length > 1 ? "First appearances: " : "First appearance: ") + who.slice(0, most).join(", ") + (more > 0 ? " and " + more + " more" : "");
}

const ORDER = {
  known: () => 0,  // as they come: the best known first
  series: (a, b) => a.series.localeCompare(b.series) || a.number.localeCompare(b.number, undefined, {numeric: true}),
  old: (a, b) => (a.date || "9").localeCompare(b.date || "9"),
};

export function pick(keys, which, order) {
  return keys.filter((k) => which === "all" || k.have === (which === "have")).sort(ORDER[order] || ORDER.known);
}

export const tally = (keys) => keys.filter((k) => k.have).length + " of " + keys.length + " in your library";
