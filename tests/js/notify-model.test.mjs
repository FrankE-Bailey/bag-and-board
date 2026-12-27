import test from "node:test";
import assert from "node:assert/strict";
import {PROVIDERS, EVENTS, takeNotify, notifyBody} from "../../static/js/notify-model.js";

const raw = {digest: false, providers: {
  pushover: {enabled: false, events: ["filed"], token: {set: false}, user: {set: false}},
  telegram: {enabled: true, events: ["filed", "failed"], token: {set: true}, chat_id: "42"},
  discord: {enabled: false, events: [], webhook: {set: true}},
  ntfy: {enabled: false, events: [], server: "https://ntfy.sh", topic: "", token: {set: false}},
  email: {enabled: false, events: [], host: "", port: 587, security: "starttls", user: "", password: {set: false}, sender: "", to: ""},
}};

test("the five services and five events, in order", () => {
  assert.deepEqual(PROVIDERS.map((p) => p.id), ["pushover", "telegram", "discord", "ntfy", "email"]);
  assert.deepEqual(EVENTS.map((e) => e.id), ["filed", "failed", "new_issues", "backup_failed", "auto_report", "source_down"]);
});

test("untouched secrets aren't sent; typed ones are; cleared ones go as empty", () => {
  const d = takeNotify(raw);
  let body = JSON.parse(JSON.stringify(notifyBody(d)));
  assert.equal("token" in body.providers.telegram, false);
  assert.equal(body.providers.telegram.chat_id, "42");
  d.providers.telegram.secrets.token.typed = "new-token";
  d.providers.discord.secrets.webhook.clear = true;
  body = JSON.parse(JSON.stringify(notifyBody(d)));
  assert.equal(body.providers.telegram.token, "new-token");
  assert.equal(body.providers.discord.webhook, "");
});

test("a fresh draft says nothing changed", () => {
  assert.equal(JSON.stringify(notifyBody(takeNotify(raw))), JSON.stringify(notifyBody(takeNotify(raw))));
});
