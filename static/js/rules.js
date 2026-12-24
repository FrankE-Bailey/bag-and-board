// Point rules: how the best of the matching results is picked. Pure helpers for the settings page and the finder.
export const TYPE_NAMES = {contains: "Name contains", regex: "Name matches (regex)", size: "Size in MB", source: "Source is"};
export const SOURCE_NAMES = {dc: "DC", easynews: "Easynews", usenet: "Usenet", getcomics: "GetComics"};
const RANGE = /^\s*(\d+(?:\.\d+)?)?\s*-\s*(\d+(?:\.\d+)?)?\s*$/;

function range(value) {
  const m = RANGE.exec(String(value ?? ""));
  if (!m || (m[1] === undefined && m[2] === undefined)) return null;
  const lo = m[1] === undefined ? null : Number(m[1]), hi = m[2] === undefined ? null : Number(m[2]);
  return lo !== null && hi !== null && lo > hi ? null : [lo, hi];
}

const points = (n) => (n >= 0 ? "+" : "") + n;

export function describe(rule) {
  const v = rule.value ?? "";
  let what;
  if (rule.type === "contains") what = `name contains “${v}”`;
  else if (rule.type === "regex") what = `name matches /${v}/`;
  else if (rule.type === "size") {
    const r = range(v);
    what = !r ? `size ${v} MB` : r[0] === null ? `size up to ${r[1]} MB` : r[1] === null ? `size at least ${r[0]} MB`
      : `size ${r[0]}–${r[1]} MB`;
  } else if (rule.type === "source") what = "from " + (SOURCE_NAMES[String(v).toLowerCase()] || v);
  else what = `${rule.type} ${v}`;
  return `${what}: ${points(rule.score)}`;
}

// null when the rule is fine; otherwise the same words the server would use (it checks regular expressions itself)
export function checkRule(rule) {
  const label = String(rule.label ?? "").trim();
  if (!label) return "Each rule needs a label";
  const type = String(rule.type ?? "").trim().toLowerCase(), value = String(rule.value ?? "").trim();
  if (!(type in TYPE_NAMES)) return `${label}: type must be one of ${Object.keys(TYPE_NAMES).join(", ")}`;
  if (!value) return `${label}: needs a value`;
  if (type === "size" && !range(value)) return `${label}: size must be a range in MB like 20-200, 20- or -5`;
  if (type === "source" && !(value.toLowerCase() in SOURCE_NAMES))
    return `${label}: source must be one of ${Object.keys(SOURCE_NAMES).join(", ")}`;
  if (typeof rule.score !== "number" || !Number.isInteger(rule.score) || Math.abs(rule.score) > 100)
    return `${label}: score must be a whole number from -100 to 100`;
  return null;
}

export function formatWhy(why) {
  return why && why.length ? why.join(", ") : "no points";
}
