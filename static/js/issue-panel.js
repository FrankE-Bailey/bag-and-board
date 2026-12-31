// Pure: what the cover lightbox's details panel says about an issue. No DOM.
import {fieldValue} from "./fields.js";

// the ComicVine kinds Explore has pages for; other names (places, concepts) are shown as plain text
export const EXPLORE_KINDS = new Set(["person", "character", "team", "arc"]);

export const detailsUrl = (issueId) => "/api/issue/" + encodeURIComponent(issueId) + "/details";

// [label, value] rows about the library's copy of an issue, blanks left out
export function fileRows(i) {
  const b = i.best || {};
  const rows = [["Status", i.status || ""], ["File", b.path || ""]];
  if (b.bundle) rows.push(["In bundle", "a file holding other issues too"]);
  rows.push(["Size", fieldValue(i, "size")], ["Page height", fieldValue(i, "height")], ["Group", fieldValue(i, "group")],
            ["Tags", fieldValue(i, "tags")], ["Source", fieldValue(i, "source")]);
  return rows.filter(([, v]) => v);
}

// [label, value] rows of what Metron says: the cover price, the day shops' orders close, and what it reprints
export function moreRows(f, today) {
  if (!f) return [];
  return [["Cover price", f.price ? (f.currency && f.currency !== "USD" ? f.currency + " " : "$") + f.price : ""],
          [f.cutoff && f.cutoff < today ? "Orders closed" : "Order by", f.cutoff || ""], ["Reprints", f.reprints.join(", ")]].filter(([, v]) => v);
}

export function dateLine(d) {
  return [d.cover_date ? "Cover date " + d.cover_date : "", d.store_date ? "On sale " + d.store_date : ""]
    .filter(Boolean).join(" · ");
}

// A series' ComicVine blurb and description for its page's header: null when there's neither. long: worth a
// More toggle (several paragraphs, or one long one).
export function seriesAbout(a) {
  if (!a) return null;
  const deck = (a.deck || "").trim();
  const summary = (a.summary || []).filter((t) => t && t.trim() !== deck);
  if (!deck && !summary.length) return null;
  return {deck, summary, long: summary.length > 1 || summary.some((t) => t.length > 300)};
}
