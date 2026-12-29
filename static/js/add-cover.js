// Pure: the words and addresses of the Add a cover box.
export const LOW = 1500;  // a quarter of the variants release groups put out are shorter than this

// Yandex's image search, already looking for this picture
export const yandexUrl = (image) => "https://yandex.com/images/search?rpt=imageview&url=" + encodeURIComponent(image);

// a found picture's size, against the one it was found from ({w, h} or null)
export function sizeLine(got, from) {
  const line = got.w + " by " + got.h;
  const than = from && from.h ? (got.h > from.h ? ", bigger than Metron's " : got.h === from.h ? ", the same size as Metron's " : ", smaller than Metron's ") + from.w + " by " + from.h : "";
  return line + than + (got.h < LOW ? ". Most released variants are at least " + LOW + " tall, so look for a bigger one first." : ".");
}

// what a search for the issue's variants turned up: {text, names, found}. issue: the finished job's, or null if it couldn't run
export function checkLine(issue, dcOk) {
  if (!issue) return {text: "Couldn't search for it, so someone may already share this cover.", names: [], found: false};
  const names = [...new Set((issue.results || []).filter((r) => r.variant).map((r) => r.name))];
  if (names.length) return {text: (names.length === 1 ? "1 variant of this issue is" : names.length + " variants of this issue are") + " already out there. If yours is one of them, get that copy instead:", names, found: true};
  if (!dcOk) return {text: "DC isn't connected, so it wasn't searched.", names, found: false};
  return {text: "Nobody is sharing a variant of this issue that you don't have: this one looks new.", names, found: false};
}

// Metron's name for a picture as a start for the box: "Variant Cover" says nothing, so it's left empty
export const startName = (p) => p.called || p.guess || (/^(?:variant|cover|\s)*$/i.test(p.name || "") ? "" : p.name);

// whether it can be added yet: a picture, a name, and the search for copies already shared done
export const canAdd = (picture, name, checked) => !!picture && !!name.trim() && !!checked;

// what it's still waiting for, said beside the button; "" when it can be added
export function needs(picture, name, checked) {
  const want = [picture ? "" : "a picture", name.trim() ? "" : "which cover it is"].filter(Boolean);
  if (want.length) return "Still needed: " + want.join(", and ") + ".";
  return checked ? "" : "Waiting for the check above to finish.";
}

// where a guessed name comes from
export const guessLine = (from) => from && from.guess ? "Probably " + from.guess + ", by its place in ComicVine's list of covers" +
  (from.both ? "; the Grand Comics Database lists it too" : "") + ". Check it against the signature if you can see one." : "";

// what comparing the picture with Metron's and with the library's covers found: [{text, warn}]
export function compareLines(c) {
  const out = [];
  if (c.metron === "same") out.push({text: "It's the same picture as Metron's.", warn: false});
  if (c.metron === "art") out.push({text: "It's the same art as Metron's, in another version: look for a missing or added logo, or other colours.", warn: true});
  if (c.metron === "different") out.push({text: "It doesn't look like Metron's picture.", warn: true});
  if (c.have) out.push({text: c.have.how === "same" ? "You already have this one: " + c.have.name + "." : "It's the same art as your " + c.have.name + ", in another version.", warn: c.have.how === "same"});
  return out;
}

// said while the search for copies already shared goes on, or waits for one started before it
export const checking = (waiting) => waiting ? "Waiting for your other search to finish, then checking whether someone already shares it…"
  : "Checking whether someone already shares it: up to a minute. You can add yours after that…";
