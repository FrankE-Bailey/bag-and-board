// Pure: the Wanted page's automatic search line, from GET /api/auto.
const pad = (n) => String(n).padStart(2, "0");
const hm = (d) => pad(d.getHours()) + ":" + pad(d.getMinutes());
const plural = (n, one, many) => n + " " + (n === 1 ? one : many || one + "s");

// "today 14:00", "tomorrow 02:00" or "Dec 28 09:00", for epoch seconds t seen at nowMs
export function when(t, nowMs) {
  const d = new Date(t * 1000), now = new Date(nowMs);
  const days = Math.round((new Date(d.getFullYear(), d.getMonth(), d.getDate()) - new Date(now.getFullYear(), now.getMonth(), now.getDate())) / 864e5);
  if (days === 0) return "today " + hm(d);
  if (days === 1) return "tomorrow " + hm(d);
  return d.toLocaleString("en", {month: "short"}) + " " + d.getDate() + " " + hm(d);
}

export function autoLine(st, nowMs) {
  if (!st) return "";
  const parts = [];
  if (!st.on) parts.push("Automatic search is off (Settings → Searching)");
  else if (st.busy) parts.push("Automatic search: searching now");
  else parts.push("Automatic search: next run " + (st.next_at * 1000 <= nowMs ? "in a minute" : when(st.next_at, nowMs)));
  if (st.last) {
    parts.push("last run " + when(st.last.at, nowMs) + " searched " + plural(st.last.searched, "issue") +
      (st.last.series ? " in " + plural(st.last.series, "series", "series") : "") + ", queued " + st.last.queued +
      (st.last.upgrades ? "; looked for digital copies of " + plural(st.last.upgrades, "scan") + ", queued " + (st.last.upgraded || 0) : ""));
  }
  return parts.join(" · ");
}

// "Series A: #2, #Annual 1" per series the next run would search
const line = (p) => p.series + ": " + p.numbers.map((n) => "#" + n).join(", ");
export const previewLines = (st) => [...((st && st.preview) || []).map(line),
  ...((st && st.upgrades) || []).map((p) => "Digital copies of scans, " + line(p))];
