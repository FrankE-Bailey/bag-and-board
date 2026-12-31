// Pure: the person's own stars, tags and notes, and the rules of a smart list. No DOM.
export const starsText = (n) => (n ? n + (n === 1 ? " star" : " stars") : "Not rated");
// pressing the star that's already the last one lit takes the stars off
export const nextStars = (now, pressed) => (now === pressed ? null : pressed);
export const splitTags = (text) => text.split(",").map((t) => t.trim()).filter(Boolean);

const years = {type: "number", start: 2000, min: 1800, max: 2200}, stars = {type: "number", start: 4, min: 1, max: 5};
// each rule: its name, and how its value is asked for (choices, a number, words, or nothing)
export const RULES = {
  have: {text: "In my library", choices: [["have", "have it"], ["wanted", "wanted"], ["skipped", "skipped"]]},
  read: {text: "Reading", choices: [["unread", "unread"], ["begun", "started"], ["read", "read"]]},
  stars: {text: "My stars at least", ...stars},
  series_stars: {text: "The series' stars at least", ...stars},
  tag: {text: "Tagged", type: "text", list: "tags"},
  note: {text: "Has a note of mine"},
  series: {text: "Series name has", type: "text"},
  publisher: {text: "Publisher has", type: "text"},
  who: {text: "Creator, character, team or arc", type: "text"},
  from: {text: "From the year", ...years},
  to: {text: "Up to the year", ...years},
  key: {text: "Is a key issue"},
};
export const ORDERS = {series: "by series", date: "oldest first", stars: "best rated first", new: "newest files first"};

// a rule fresh from the menu, with a value to start from
export function freshRule(f) {
  const r = RULES[f];
  return {f, v: r.choices ? r.choices[0][0] : r.type === "number" ? r.start : r.type === "text" ? "" : true};
}
export const filled = (rules) => rules.length > 0 && rules.every((r) => (typeof r.v === "string" ? r.v.trim() !== "" : r.v === true || Number.isInteger(r.v)));

// the rules in words, under the list's name
export function rulesText(s) {
  const one = (r) => {
    const R = RULES[r.f], v = R.choices ? R.choices.find((c) => c[0] === r.v)[1] : r.v === true ? "" : String(r.v);
    return (r.no ? "not " : "") + (R.choices && r.f === "read" ? v : R.choices ? v : [R.text.charAt(0).toLowerCase() + R.text.slice(1), v].filter(Boolean).join(" "));
  };
  return s.rules.map(one).join(s.any ? ", or " : ", ") + "; " + ORDERS[s.order];
}
