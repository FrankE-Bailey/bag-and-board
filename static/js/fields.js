// Pure: what an issue shows on a cover card, a list row or in the lightbox. No DOM.
// FIELDS must match server.FIELDS: the settings page lists the server's, this formats them.
import {readKey} from "./reader-model.js";
import {issueLabel} from "./trades.js";
import {size, day} from "./format.js";

export const FIELDS = ["number", "year", "cover_date", "tags", "group", "height", "pages", "source", "size"];
export const FIELD_NAMES = {number: "Number", year: "Year", cover_date: "Cover date", tags: "Tags", group: "Group",
                            height: "Page height", pages: "Pages", source: "Source", size: "File size"};

export const isHad = (i) => String(i.status).startsWith("Have");
export const searchable = (i) => ["Wanted", "Missing file", "Dead end"].includes(i.status);

export function fieldValue(i, name) {
  const b = i.best || {};
  switch (name) {
    case "number": return i.annual ? "Annual #" + i.number : issueLabel(i.format, i.count, i.number, i.trade_volume);
    case "year": return i.year ? String(i.year) : "";
    case "cover_date": return i.cover_date || "";
    case "tags": return (b.tags || []).join(", ");
    case "group": return b.grp || "";
    case "height": return b.height ? b.height + " px" : "";
    case "pages": return b.pages ? b.pages + "pp" : "";
    case "source": return i.source || "";
    case "size": return size(b.size);
    default: return "";
  }
}

// for sorting a list column: numbers as numbers, the rest as folded text
export function rawValue(i, name) {
  const b = i.best || {};
  if (name === "height") return b.height || -1;
  if (name === "size") return b.size || -1;
  if (name === "pages") return b.pages || -1;
  if (name === "year") return i.year || -1;
  return fieldValue(i, name).toLowerCase();
}

export function badges(i) {
  const out = [];
  const b = i.best || {};
  if (i.status === "Have digital") out.push({text: "digital", cls: "digital"});
  else if (i.status === "Have scan") out.push({text: b.height ? "scan " + b.height + "px" : "scan", cls: "scan"});
  else if (i.status === "Wanted") out.push({text: "wanted", cls: "wanted"});
  else if (i.status === "Missing file") out.push({text: "missing file", cls: "missing"});
  else if (i.status === "Dead end") out.push({text: "dead end · " + day(i.retry_after), cls: "dead"});
  else if (i.status === "Not out yet") out.push({text: "not out yet", cls: ""});
  else if (i.status !== "Have") out.push({text: String(i.status).toLowerCase(), cls: ""});
  if (i.variants) out.push({text: i.variants + " variant" + (i.variants === 1 ? "" : "s"), cls: "variant", variants: true});
  return out;
}

// the choices of a series page's Show menu
export const SHOWS = {all: "Everything", have: "Owned only", unread: "Unread only", missing: "Missing only", wanted: "Wanted only"};

// reading: the series' reading, as /api/read/series gives it (for "unread")
export function visible(issues, show, reading = {}) {
  if (show === "unread") return issues.filter((i) => isHad(i) && !(reading[readKey(i)] || {}).finished);
  if (show === "have") return issues.filter(isHad);
  if (show === "missing") return issues.filter((i) => !isHad(i) && i.status !== "Not out yet");
  if (show === "wanted") return issues.filter(searchable);
  return issues;
}

// the choice to start with: the saved one, or what the Show missing tick box before it was left at
export function showing(saved, oldTick) {
  if (Object.hasOwn(SHOWS, saved)) return saved;
  return oldTick === "0" ? "have" : "all";
}
