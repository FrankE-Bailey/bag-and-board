// Pure: what the reading diary says, from GET /api/read/diary.
const num = (v) => Number(v).toLocaleString("en-US");
const say = (d, o) => d.toLocaleString("en", o);
const date = (t) => new Date(t * 1000);
const short = (d) => d.getDate() + " " + say(d, {month: "long"});

export function issueName(r) {
  if (!r.series) return "A series removed since";
  return r.series + (r.annual ? " Annual" : "") + (r.number ? " #" + r.number : "");
}

// [{title: "Monday 4 May 2026", reads}], in the order they came (newest first)
export function byDay(reads) {
  const out = [];
  for (const r of reads) {
    const d = date(r.finished), title = say(d, {weekday: "long"}) + " " + short(d) + " " + d.getFullYear();
    if (!out.length || out[out.length - 1].title !== title) out.push({title, reads: []});
    out[out.length - 1].reads.push(r);
  }
  return out;
}

export function readLine(r) {
  const parts = [];
  if (r.by === "hand") parts.push("marked read by hand");
  if (r.pages) parts.push(r.pages + (r.pages === 1 ? " page" : " pages"));
  if (r.started && date(r.started).toDateString() !== date(r.finished).toDateString()) parts.push("started " + short(date(r.started)));
  if (r.time > 1) parts.push(r.time === 2 ? "read twice now" : "read " + r.time + " times now");
  return parts.join(" · ");
}

export const tiles = (t) => [["Comics read", t.reads], ["Pages", t.pages], ["Series", t.series], ["Read again", t.again]]
  .map(([label, v]) => ({label, value: num(v)}));

// one bar a month: how high, out of 100, and what it says
export function bars(months) {
  const most = Math.max(...months, 1);
  return months.map((n, i) => {
    const d = new Date(2026, i, 1);
    return {name: say(d, {month: "short"}), n, high: Math.round((n / most) * 100), says: say(d, {month: "long"}) + ": " + n + (n === 1 ? " comic" : " comics")};
  });
}
