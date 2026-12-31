// Pure: the pieces of catalogue editing the pages share. No DOM.

// an issue and an annual can share an issue id
export const issueKey = (i) => i.issue_id + "|" + (i.annual ? 1 : 0);

// A click toggles one key; a shift-click picks every key from the last clicked to this one.
export function pickRange(order, picked, last, key, shift) {
  const out = new Set(picked);
  const a = last === null ? -1 : order.indexOf(last), b = order.indexOf(key);
  if (shift && a >= 0 && b >= 0) {
    for (let n = Math.min(a, b); n <= Math.max(a, b); n++) out.add(order[n]);
  } else if (out.has(key)) {
    out.delete(key);
  } else {
    out.add(key);
  }
  return out;
}

const FIELD = {name: "name", year: "start year", publisher: "publisher", location: "folder"};

// one journalled edit, as Filing history lists it
export function describeEdit(c) {
  if (c.kind === "issue") return c.label + ": " + c.old + " → " + c.new;
  if (c.kind === "franchise_new") return "new franchise: " + c.name;
  if (c.kind === "franchise") return (c.new === "added" ? "added to " : "taken out of ") + c.name;
  if (c.field === "given_name") return "renamed to " + c.new_name;
  if (c.field === "switched") return "switched " + (c.new ? "on" : "off");
  if (c.field === "words") return "title words: " + (JSON.parse(c.old).join(", ") || "none") + " → " + (JSON.parse(c.new).join(", ") || "none");
  if (c.field === "status") return c.new === "Paused" ? "paused" : "resumed";
  if (c.field === "skip_annuals") return c.new ? "skipping annuals" : "wanting annuals";
  if (c.field === "language") return "language: " + (c.old || "same as Settings") + " → " + (c.new || "same as Settings");
  return (FIELD[c.field] || c.field) + ": " + (c.old || "none") + " → " + (c.new || "none");
}
