// Pure formatting: no DOM, so node --test can run it.

export function size(b) {
  if (!b) return "";
  const u = ["B", "KB", "MB", "GB"]; let i = 0;
  while (b >= 1024 && i < u.length - 1) { b /= 1024; i++; }
  return b.toFixed(i > 1 ? 1 : 0) + " " + u[i];
}

// "2 seconds ago", "15 minutes ago", "yesterday 14:05", then the date
export function ago(t, now = new Date()) {
  const d = new Date(t * 1000), s = Math.max(0, Math.floor((now - d) / 1000));
  const n = (k, unit) => k + " " + unit + (k === 1 ? "" : "s") + " ago";
  if (s < 60) return n(s, "second");
  if (s < 3600) return n(Math.floor(s / 60), "minute");
  const midnight = (x) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
  const days = Math.round((midnight(now) - midnight(d)) / 86400000), hm = d.toTimeString().slice(0, 5);
  if (days === 0) return n(Math.floor(s / 3600), "hour");
  if (days === 1) return "yesterday " + hm;
  return d.toLocaleDateString(undefined, {day: "numeric", month: "short"}) + " " + hm;
}

export function day(t) {
  return new Date(t * 1000).toLocaleDateString(undefined, {day: "numeric", month: "short"});
}
