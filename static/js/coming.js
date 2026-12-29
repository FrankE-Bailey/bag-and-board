// Pure helpers for Coming up: no DOM, so node --test can run them.
import {shiftWeek, dates} from "./releases.js";

const DAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const utc = (s) => { const [y, m, d] = s.split("-").map(Number); return new Date(Date.UTC(y, m - 1, d)); };
const short = (s) => { const d = utc(s); return d.getUTCDate() + " " + MONTHS[d.getUTCMonth()]; };

// [{title, dates, items}]: a group for each week with something in it, then the late ones
export function comingGroups(items, thisWeek) {
  const by = new Map();
  for (const i of items) {
    const at = i.late ? Infinity : Math.max(0, Math.floor((utc(i.date) - utc(thisWeek)) / (7 * 86400000)));
    if (!by.has(at)) by.set(at, []);
    by.get(at).push(i);
  }
  return [...by.entries()].sort((a, b) => a[0] - b[0]).map(([n, its]) => {
    if (n === Infinity) return {title: "Late, or finished", dates: "", items: its};
    const mon = shiftWeek(thisWeek, n), end = new Date(utc(mon).getTime() + 6 * 86400000).toISOString().slice(0, 10);
    return {title: n === 0 ? "This week" : n === 1 ? "Next week" : "In " + n + " weeks",
            dates: dates(mon, end), items: its};
  });
}

// the day, and how sure it is
export function comingWhen(i) {
  if (i.kind === "listed") return DAYS[utc(i.date).getUTCDay()] + " " + short(i.date);
  if (i.late) return "was expected around " + short(i.date);
  if (i.trust === "rough") return "maybe around " + short(i.date) + ", its dates jump about";
  return "around " + short(i.date) + (i.trust === "steady" ? "" : ", give or take two weeks");
}

// what that rests on
export function comingNote(i) {
  return [i.of ? i.number + " of " + i.of : "",
    i.kind === "listed" ? "date announced" : i.trust === "new" ? "new, so taken for monthly" : "comes out " + i.every,
    i.last ? "#" + i.last.number + " was " + short(i.last.date) : ""].filter(Boolean).join(" · ");
}

// the next issue has no cover yet, so the last one's stands in, marked as that
export const comingCover = (i) => i.last
  ? {url: "/api/cover/issue/" + encodeURIComponent(i.comic_id) + "/" + encodeURIComponent(i.last.issue_id) + "?annual=0&size=small", tag: "#" + i.last.number + "'s cover"}
  : {url: "/api/cover/series/" + encodeURIComponent(i.comic_id), tag: ""};
