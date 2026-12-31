// Read next: putting issues on the pile, Not now, and Surprise me. Shared by the dashboard, the series page, the library and the pile's own page.
import {api, notice} from "./core.js";
import {href} from "./route.js";

const one = (x) => ({comic_id: x.comic_id, issue_id: x.issue_id, annual: !!x.annual});

export async function addToPile(issues) {
  try {
    const r = await api("/api/read/pile", {issues: issues.map(one)});
    notice(r.added ? (r.added === 1 ? "On" : r.added + " issues are on") + " your Read next pile." : "Already on your Read next pile.");
  } catch (e) { notice(e.message); }
}
export const takeOff = (x) => api("/api/read/pile/remove", one(x));
export const toTop = (x) => api("/api/read/pile/top", one(x));
export const notNow = (comic_id, undo = false) => api("/api/read/not-now", {comic_id, undo});

// opens the reader at the first unread issue of a series picked at random, among these (all when null)
export async function surprise(series = null) {
  let r;
  try { r = await api("/api/read/surprise", series ? {series} : {}); } catch (e) { return notice(e.message); }
  if (!r.pick) return notice(series ? "Nothing unread among these series." : "Nothing unread in the library.");
  notice("How about " + r.pick.label + "?");
  location.hash = href("read", {key: r.pick.key, issue: r.pick.issue_id});
}
