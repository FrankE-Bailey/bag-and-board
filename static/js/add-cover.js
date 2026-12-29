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
export const startName = (p) => p.called || (/^(?:variant|cover|\s)*$/i.test(p.name || "") ? "" : p.name);

// whether it can be added yet: a picture, a name, and the search for copies already shared done
export const canAdd = (picture, name, checked) => !!picture && !!name.trim() && !!checked;

// said while the search for copies already shared goes on, or waits for one started before it
export const checking = (waiting) => waiting ? "Waiting for your other search to finish, then checking whether someone already shares it…"
  : "Checking whether someone already shares it: up to a minute. You can add yours after that…";
