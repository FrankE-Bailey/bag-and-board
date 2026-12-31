// Pure: the Settings page's groups, and which of a group's settings have changed since they were saved.

export const GROUPS = [
  {id: "connections", title: "Connections", hint: "ComicVine, Metron and the places comics come from", keys: [], sources: true, cvKey: true},
  {id: "searching", title: "Searching", hint: "How the best result is picked, and automatic search", keys: ["rules", "auto_search", "auto_every_hours", "auto_batch", "auto_daily_downloads", "auto_upgrade", "auto_upgrade_batch", "auto_upgrade_daily", "min_free_gb", "rss_every_minutes", "rss_digital_only", "stall_hours"]},
  {id: "library", title: "Library", hint: "Folders, file names and import", keys: ["naming", "import_auto", "dups_auto", "drop_folder", "variant_sources"]},
  {id: "filetypes", title: "File types", hint: "CBZ, CBR and PDF", keys: ["file_types"]},
  {id: "languages", title: "Languages", hint: "Which ones to look for", keys: ["languages"]},
  {id: "comicvine", title: "ComicVine", hint: "Details, credits, Releases and cover names", keys: ["fetch_details", "releases_talkhard", "releases_hidden_publishers", "gcd_dump"]},
  {id: "display", title: "Display", hint: "What cards and lists show", keys: ["start_dashboard", "display"]},
  {id: "notifications", title: "Notifications", hint: "Messages when things happen", keys: [], notify: true},
  {id: "login", title: "Login", hint: "Other devices and reader apps", keys: []},
  {id: "backups", title: "Backups", hint: "Copies of the app database", keys: ["backup_dir"]},
];

export function groupOf(id) {
  return GROUPS.find((g) => g.id === id) || GROUPS[0];
}

// what's wrong with a new password typed twice, or ""
export function passwordProblem(a, b) {
  if (a.length < 8) return "Use at least 8 characters.";
  return a === b ? "" : "Those two aren't the same.";
}

export const sameJson = (a, b) => JSON.stringify(a) === JSON.stringify(b);

// the settings of `keys` whose draft differs from what's saved: the body of one POST /api/settings
export function settingsPatch(saved, draft, keys) {
  const out = {};
  for (const k of keys) if (!sameJson(saved[k], draft[k])) out[k] = draft[k];
  return out;
}

export const lines = (text) => String(text || "").split("\n").map((s) => s.trim()).filter(Boolean);
export const folders = (rows) => (rows || []).filter((r) => String(r).trim());
