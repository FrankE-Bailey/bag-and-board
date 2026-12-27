// Pure: how reading the Grand Comics Database's cover names is going, from GET /api/cover-names.
const n = (x) => Number(x).toLocaleString("en");

export function coverNamesLine(s) {
  if (!s) return "";
  if (s.running) return "Reading: " + n(s.done) + " of " + n(s.total) + " series so far.";
  if (s.error) return s.error;
  const have = s.names ? n(s.names) + " cover names for " + n(s.matched) + " of " + n(s.looked) + " series." : "";
  if (!s.path) return have;
  if (!s.there) return (have + " The file isn't at that path now; series added since have no names yet.").trim();
  return have || "It's read in the background; that starts within a minute.";
}
