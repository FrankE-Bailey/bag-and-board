// Pure: Replace with trades / Replace with issues, from GET /api/series/<id>/swap and /collected.
import {isHad} from "./fields.js";
import {fewest, isBook, ranges} from "./collected-model.js";

const mine = (issues) => issues.filter((i) => isHad(i) && !i.annual);

// "trades": single issues here that some trade holds; "issues": a trade here; "": nothing to offer
export function canSwap(c, issues) {
  const held = new Set(mine(issues).map((i) => i.issue_id));
  if (!held.size) return "";
  if (c.collects.length) return "issues";
  return c.books.some((b) => isBook(b) && b.issues.some((id) => held.has(id))) ? "trades" : "";
}

// the fewest books to get that hold the issues here which no trade here does
export function couldHold(books, issues) {
  const left = new Map(mine(issues).map((i) => [i.issue_id, String(i.number)]));
  for (const b of books) if (b.have && b.have.format !== "issues") b.issues.forEach((id) => left.delete(id));
  return fewest(books, left).books;
}

export function picked(plan, ids) {
  const files = plan.books.filter((b) => ids.has(b.id) && !b.problem).flatMap((b) => b.files);
  return {keys: files.map((f) => f.key), bytes: files.reduce((n, f) => n + f.bytes, 0)};
}

export const goLine = (p) => "Send " + p.keys.length + (p.keys.length === 1 ? " file" : " files") + " to the Recycle Bin";

// a search for some of a series, in a line: j is GET /api/jobs/<id>
export function getLine(name, numbers, j) {
  const all = name + " " + ranges(numbers);
  if (j.state === "queued") return all + ": waiting its turn to be searched for";
  if (j.state === "running") return all + ": searching…";
  if (j.state !== "done") return all + ": " + (j.error || "the search was stopped");
  const by = (got) => j.issues.filter((x) => !x.issue.sibling && x.results.some((r) => r.best) === got).map((x) => String(x.issue.number));
  const says = [[by(true), "found, and sent to the queue"], [by(false), "not found; still Wanted"]].filter(([n]) => n.length);
  return name + " " + says.map(([n, t]) => ranges(n) + ": " + t).join(". ");
}

// the issues inside a trade that aren't here, by series; add: the ones whose series isn't in the catalogue
export function wantFrom(inside) {
  const want = new Map(), add = new Map();
  for (const i of inside) {
    if (i.here) continue;
    if (i.comic_id) {
      const s = want.get(i.comic_id) || {comic_id: i.comic_id, name: i.name, issues: [], numbers: []};
      s.issues.push({issue_id: i.issue_id, annual: !!i.annual}); s.numbers.push(i.number); want.set(i.comic_id, s);
    } else {
      const s = add.get(i.name) || {name: i.name, numbers: []};
      s.numbers.push(i.number); add.set(i.name, s);
    }
  }
  return {want: [...want.values()], add: [...add.values()]};
}
