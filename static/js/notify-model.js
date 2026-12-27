// Pure: the notification services and events as Settings shows them, and the body Save sends.
export const PROVIDERS = [
  {id: "pushover", label: "Pushover", fields: [{id: "token", label: "App token", secret: true}, {id: "user", label: "User key", secret: true}]},
  {id: "telegram", label: "Telegram", fields: [{id: "token", label: "Bot token", secret: true}, {id: "chat_id", label: "Chat id"}]},
  {id: "discord", label: "Discord", fields: [{id: "webhook", label: "Webhook address", secret: true}]},
  {id: "ntfy", label: "ntfy", fields: [{id: "server", label: "Server"}, {id: "topic", label: "Topic"}, {id: "token", label: "Access token (optional)", secret: true}]},
  {id: "email", label: "Email", fields: [{id: "host", label: "SMTP server"}, {id: "port", label: "Port"},
    {id: "security", label: "Security", choices: ["starttls", "ssl", "none"]}, {id: "user", label: "User"},
    {id: "password", label: "Password", secret: true}, {id: "sender", label: "From"}, {id: "to", label: "To"}]},
];
export const EVENTS = [
  {id: "filed", label: "An issue is filed"},
  {id: "failed", label: "A download fails or is held"},
  {id: "new_issues", label: "New issues are found"},
  {id: "backup_failed", label: "A backup fails"},
  {id: "auto_report", label: "What each automatic search got, and what it couldn't find"},
  {id: "source_down", label: "A source is down for over an hour"},
];

// the server's answer as an editable draft: each secret becomes {set, clear, typed}
export function takeNotify(raw) {
  const d = {digest: !!raw.digest, providers: {}};
  for (const p of PROVIDERS) {
    const r = raw.providers[p.id] || {};
    const q = {enabled: !!r.enabled, events: [...(r.events || [])], values: {}, secrets: {}};
    for (const f of p.fields) {
      if (f.secret) q.secrets[f.id] = {set: !!(r[f.id] && r[f.id].set), clear: false, typed: ""};
      else q.values[f.id] = r[f.id] == null ? "" : r[f.id];
    }
    d.providers[p.id] = q;
  }
  return d;
}

export function notifyBody(d) {
  const out = {digest: d.digest, providers: {}};
  for (const p of PROVIDERS) {
    const q = d.providers[p.id];
    const b = {enabled: q.enabled, events: EVENTS.map((e) => e.id).filter((e) => q.events.includes(e)), ...q.values};
    for (const [k, st] of Object.entries(q.secrets)) b[k] = st.typed ? st.typed : st.clear ? "" : undefined;
    out.providers[p.id] = b;
  }
  return out;
}
