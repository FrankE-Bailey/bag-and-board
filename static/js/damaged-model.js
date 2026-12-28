// Pure: what the Damaged comics page says about the library check.
const n = (v) => Number(v).toLocaleString("en-US");
const RATE = 60e6, SHARE = 3;  // bytes a second from a slow drive, and the check reads a third of the time

function left(bytes) {
  const hours = (bytes / RATE) * SHARE / 3600;
  if (hours < 1) return "under an hour left";
  return hours < 48 ? "about " + Math.round(hours) + " hour" + (Math.round(hours) === 1 ? "" : "s") + " left" : "about " + Math.round(hours / 24) + " days left";
}

export function checkLine(s) {
  if (!s.total) return "There are no comics in the library index yet.";
  const odd = s.untested || 0;
  if (s.checked + odd >= s.total) return "All " + n(s.total) + " comics are checked" + (odd ? ", but " + n(odd) + " couldn't be read" : "") + ". " + (s.running ? "New and changed ones are checked as they come." : "New ones aren't checked while it's paused.");
  const far = n(s.checked) + " of " + n(s.total) + " comics checked";
  if (!s.running) return s.checked ? "Paused: " + far + "." : "Not started: each comic is read once, in the background, to see whether every page is whole.";
  return far + ", " + left(s.bytes_left) + (s.now ? " · now " + s.now : "") + ".";
}

// "Page 2 of 4 is bad.", from the server's words
export const wrongLine = (w) => w ? w[0].toUpperCase() + w.slice(1) + "." : "";

// why there's no search button on a damaged file; "" when there is one
export function noSearch(f) {
  if (f.findable) return "";
  if (!f.issue_id) return "It isn't matched to an issue, so there's nothing to search for.";
  if (f.variant) return "It's a variant cover: look for it from the issue's variants page.";
  if (f.spare) return "You have another copy of this issue that isn't damaged: Duplicates lets you keep that one.";
  return "Its issue isn't in the catalogue any more.";
}
