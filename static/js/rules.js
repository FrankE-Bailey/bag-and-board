// Point rules: how the best of the matching results is picked. Pure helpers for the settings page and the finder.
export const TYPE_NAMES = {contains: "Name contains", words: "Name has any of the words", regex: "Name matches (regex)",
  size: "Size in MB", outside: "Size outside (MB)", source: "Source is"};
export const EXCLUDE = "exclude";
// one click each on the settings page; both are off until added
export const READY_MADE = [
  {label: "ignore words", type: "words", value: "c2c, webrip, fan edit", score: EXCLUDE},
  {label: "size", type: "outside", value: "5-1500", score: EXCLUDE},
];
export const SOURCE_NAMES = {dc: "DC", easynews: "Easynews", usenet: "Usenet", getcomics: "GetComics", torrents: "Torrents", soulseek: "Soulseek"};
const RANGE = /^\s*(\d+(?:\.\d+)?)?\s*-\s*(\d+(?:\.\d+)?)?\s*$/;

function range(value) {
  const m = RANGE.exec(String(value ?? ""));
  if (!m || (m[1] === undefined && m[2] === undefined)) return null;
  const lo = m[1] === undefined ? null : Number(m[1]), hi = m[2] === undefined ? null : Number(m[2]);
  return lo !== null && hi !== null && lo > hi ? null : [lo, hi];
}

const inRange = (r) => (r[0] === null ? `up to ${r[1]} MB` : r[1] === null ? `at least ${r[0]} MB` : `${r[0]}–${r[1]} MB`);
const points = (n) => (n >= 0 ? "+" : "") + n;

export function describe(rule) {
  const v = rule.value ?? "";
  let what;
  if (rule.type === "contains") what = `name contains “${v}”`;
  else if (rule.type === "regex") what = `name matches /${v}/`;
  else if (rule.type === "size") {
    const r = range(v);
    what = !r ? `size ${v} MB` : "size " + inRange(r);
  } else if (rule.type === "words") {
    what = "name has " + String(v).split(",").map((w) => w.trim()).filter(Boolean).map((w) => `“${w}”`).join(" or ");
  } else if (rule.type === "outside") {
    const r = range(v);
    what = !r ? `size outside ${v} MB` : "size isn't " + inRange(r);
  } else if (rule.type === "source") what = "from " + (SOURCE_NAMES[String(v).toLowerCase()] || v);
  else what = `${rule.type} ${v}`;
  return rule.score === EXCLUDE ? `${what}: left out` : `${what}: ${points(rule.score)}`;
}

// null when the rule is fine; otherwise the same words the server would use (it checks regular expressions itself)
export function checkRule(rule) {
  const label = String(rule.label ?? "").trim();
  if (!label) return "Each rule needs a label";
  const type = String(rule.type ?? "").trim().toLowerCase(), value = String(rule.value ?? "").trim();
  if (!(type in TYPE_NAMES)) return `${label}: type must be one of ${Object.keys(TYPE_NAMES).join(", ")}`;
  if (!value || (type === "words" && !value.replace(/[,\s]/g, ""))) return `${label}: needs a value`;
  if ((type === "size" || type === "outside") && !range(value)) return `${label}: size must be a range in MB like 20-200, 20- or -5`;
  if (type === "source" && !(value.toLowerCase() in SOURCE_NAMES))
    return `${label}: source must be one of ${Object.keys(SOURCE_NAMES).join(", ")}`;
  if (rule.score !== EXCLUDE && (typeof rule.score !== "number" || !Number.isInteger(rule.score) || Math.abs(rule.score) > 100))
    return `${label}: score must be a whole number from -100 to 100`;
  return null;
}

export function formatWhy(why) {
  return why && why.length ? why.join(", ") : "no points";
}
