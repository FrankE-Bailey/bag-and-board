// Pure: wording for the Remove series dialog. No DOM.
import {size} from "./format.js";

const files = (n) => n + " file" + (n === 1 ? "" : "s");

// The tick box's label, or null when the series has no files to send away
export function filesLine(p) {
  return p.files ? "Also send its " + files(p.files) + " (" + size(p.bytes) + ") to the Recycle Bin" : null;
}

// Files in its folder that aren't the series' (unmatched, or another series'): they stay
export function keptLine(p) {
  const n = (p.kept || []).length;
  if (!n) return null;
  return n === 1 ? "1 other file in its folder isn't this series' and stays"
                 : n + " other files in its folder aren't this series' and stay";
}

export function doneText(r, deleting) {
  if (!r.removed) return (r.problems || []).join(". ");
  return deleting ? "Removed. " + files(r.recycled) + " sent to the Recycle Bin. Filing history has the record."
                  : "Removed. Its files stay in the library and now show as unmatched.";
}
