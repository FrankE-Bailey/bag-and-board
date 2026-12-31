// Pure: which books hold a series' missing issues, from GET /api/series/<id>/collected.
import {isHad} from "./fields.js";

const BOOK = 80;  // pages: thinner than this is a magazine or a special that reprints one
const squash = (s) => String(s || "").toLowerCase().replace(/[^\p{L}\p{N}]+/gu, " ").trim();

export function bookName(b) {
  const said = b.title && squash(b.name).includes(squash(b.title));
  return b.name + (b.number ? " Vol. " + b.number : "") + (b.title && !said ? ": " + b.title : "");
}

// "#1–3, #7"
export function ranges(numbers) {
  const out = [], whole = (n) => /^\d+$/.test(n);
  for (const n of numbers) {
    const last = out[out.length - 1];
    if (last && whole(n) && whole(last[1]) && Number(n) === Number(last[1]) + 1) last[1] = n;
    else out.push([n, n]);
  }
  return out.map(([a, b]) => "#" + a + (a === b ? "" : "–" + b)).join(", ");
}

const gap = (i) => !isHad(i) && !i.annual && i.status !== "Not out yet";

// issue_id -> the file on the shelf that has it inside, for issues that are missing
export function held(books, issues) {
  const missing = new Set(issues.filter(gap).map((i) => i.issue_id)), out = new Map();
  for (const b of books) {
    if (!b.have) continue;
    const text = b.have.format === "issues" ? b.have.name + " #" + b.have.number : bookName(b);
    for (const id of b.issues) if (missing.has(id) && !out.has(id)) out.set(id, {...b.have, text});
  }
  return out;
}

// {missing: gaps no book here fills, filled: how many the books below would, books: the fewest that do it, each with the
// numbers it fills; others: the rest, the ones with most first}
export function fill(books, issues) {
  const inside = held(books, issues);
  const left = new Map(issues.filter((i) => gap(i) && !inside.has(i.issue_id)).map((i) => [i.issue_id, String(i.number)]));
  const missing = left.size, got = fewest(books, left);
  return {missing, filled: got.filled, books: got.books, others: got.others};
}

export const isBook = (b) => !b.pages || b.pages >= BOOK;

// left: issue_id -> number. {books: the fewest not on the shelf that hold them, each with the numbers it fills, filled: how
// many of them that is, others: the rest, the ones with most first}
export function fewest(books, wanted) {
  const left = new Map(wanted);
  const newest = new Map();  // of the editions of one book
  for (const b of books) {
    const mine = {...b, fills: [...wanted.keys()].filter((id) => b.issues.includes(id)).map((id) => wanted.get(id))};
    if (b.have || !mine.fills.length || !isBook(b)) continue;
    const name = squash(bookName(b)), was = newest.get(name);
    if (!was || mine.fills.length > was.fills.length || (mine.fills.length === was.fills.length && (b.year || 0) > (was.year || 0))) newest.set(name, mine);
  }
  let rest = [...newest.values()];
  const picked = [];
  while (rest.length) {
    const news = (b) => b.issues.filter((id) => left.has(id)).length;
    const best = rest.reduce((a, b) => (news(b) - news(a) || (a.pages || 1e4) - (b.pages || 1e4)) > 0 ? b : a);
    if (!news(best)) break;
    best.issues.forEach((id) => left.delete(id));
    picked.push(best);
    rest = rest.filter((b) => b !== best);
  }
  rest.sort((a, b) => b.fills.length - a.fills.length || (a.pages || 1e4) - (b.pages || 1e4));
  return {filled: wanted.size - left.size, books: picked, others: rest};
}

export function collectsLine(x) {
  const n = x.numbers.length;
  return ranges(x.numbers) + " · you have " + (x.have === n ? (n === 1 ? "it" : "them all") : x.have ? x.have + " of " + n : "none");
}
