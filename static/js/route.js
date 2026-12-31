// Pure: the page's routes, as URL hashes. #/ is the dashboard; #/library the library.

export const VIEWS = ["home", "library", "series", "wanted", "all", "upgrade", "find-variants", "dead-ends", "unmatched", "duplicates",
                      "variants", "extra-covers", "connecting", "bundles", "damaged", "better-copies", "rename", "history", "auto-log", "settings", "explore", "releases", "lists", "pile", "keys", "diary", "read"];
const HOME = () => ({view: "home", params: {}});

export function parse(hash) {
  let h = String(hash || "").replace(/^#/, "");
  if (!h.startsWith("/")) h = "/" + h;
  const q = h.indexOf("?");
  const path = q < 0 ? h : h.slice(0, q);
  let parts;
  try { parts = path.split("/").filter(Boolean).map(decodeURIComponent); } catch (e) { return HOME(); }
  const params = {};
  for (const [k, v] of new URLSearchParams(q < 0 ? "" : h.slice(q + 1))) params[k] = v;
  if (!parts.length) return {view: params.add ? "library" : "home", params};  // #/?add=<name>: an older Add series link
  if (parts.length === 2 && parts[0] === "series") return {view: "series", params: {...params, id: parts[1]}};
  if (parts.length === 3 && parts[0] === "series" && parts[2] === "variants") {
    return {view: "variants-of", params: {...params, id: parts[1]}};
  }
  if (parts.length === 2 && parts[0] === "settings") return {view: "settings", params: {...params, group: parts[1]}};
  if (parts.length === 1 && VIEWS.includes(parts[0]) && parts[0] !== "home" && parts[0] !== "series") {
    return {view: parts[0], params};
  }
  return HOME();
}

export function href(view, params = {}) {
  const p = {...params};
  let path = "/" + view;
  if (view === "home") path = "/";
  else if (view === "series") { path = "/series/" + encodeURIComponent(p.id); delete p.id; }
  else if (view === "settings" && p.group) { path = "/settings/" + encodeURIComponent(p.group); delete p.group; }
  else if (view === "variants-of") { path = "/series/" + encodeURIComponent(p.id) + "/variants"; delete p.id; }
  const qs = new URLSearchParams(Object.entries(p).filter(([, v]) => v != null && v !== "")).toString();
  return "#" + path + (qs ? "?" + qs : "");
}
