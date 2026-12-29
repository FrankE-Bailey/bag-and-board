"""Notifications: what the app did, sent to Pushover, Telegram, Discord, ntfy or email.

The activity feed carries an event name on the entries that matter (an issue filed, a download that failed, new
issues, a failed backup, a source down); the Notifier listens, and a background loop sends each one to every
provider that is on and wants that event, with three tries. A daily digest option sends one message a day instead.
Tokens, webhooks and passwords are kept like source logins: written, never shown again, never in an error."""
import copy
import datetime
import json
import logging
import smtplib
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from email.message import EmailMessage

import agent

log = logging.getLogger("mylar-airdcpp")

EVENTS = ("filed", "failed", "new_issues", "auto_report", "backup_failed", "source_down")
EVENT_NAMES = {"filed": "Filed", "failed": "Download failed", "new_issues": "New issues",
               "auto_report": "Automatic search",
               "backup_failed": "Backup failed", "source_down": "Source down"}
# per provider: its label and fields, each (name, label, secret, default)
PROVIDERS = {
    "pushover": ("Pushover", (("token", "app token", True, ""), ("user", "user key", True, ""))),
    "telegram": ("Telegram", (("token", "bot token", True, ""), ("chat_id", "chat id", False, ""))),
    "discord": ("Discord", (("webhook", "webhook address", True, ""),)),
    "ntfy": ("ntfy", (("server", "server", False, "https://ntfy.sh"), ("topic", "topic", False, ""),
                      ("token", "access token", True, ""))),
    "email": ("Email", (("host", "SMTP server", False, ""), ("port", "port", False, 587),
                        ("security", "security", False, "starttls"), ("user", "user", False, ""),
                        ("password", "password", True, ""), ("sender", "from", False, ""), ("to", "to", False, ""))),
}
SECURITY = ("starttls", "ssl", "none")
TRIES = 3
BACKOFF = (60, 300)  # seconds before the second and third tries
DIGEST_HOUR = 8
DOWN_FOR = 3600  # a source is said to be down once it has been down this long


class NotifyError(Exception):
    """Why a message couldn't be sent, with no secret in it."""


# ---------- settings --------------------------------------------------------------------------------------------

def merged(stored) -> dict:
    out = {"digest": False, "providers": {}}
    for name, (_, fields) in PROVIDERS.items():
        out["providers"][name] = dict({"enabled": False, "events": list(EVENTS)}, **{f: d for f, _, _, d in fields})
    stored = stored if isinstance(stored, dict) else {}
    if isinstance(stored.get("digest"), bool):
        out["digest"] = stored["digest"]
    for name, part in (stored.get("providers") or {}).items():
        if name in out["providers"] and isinstance(part, dict):
            out["providers"][name].update({k: v for k, v in part.items() if k in out["providers"][name]})
    return out


def _secret_fields(name):
    return [f for f, _, secret, _ in PROVIDERS[name][1] if secret]


def secrets(settings) -> list:
    s = merged(settings)
    return [s["providers"][n][f] for n in PROVIDERS for f in _secret_fields(n) if s["providers"][n][f]]


def public(settings) -> dict:
    s = merged(settings)
    for n in PROVIDERS:
        for f in _secret_fields(n):
            s["providers"][n][f] = {"set": bool(s["providers"][n][f])}
    return s


def apply(stored, body) -> dict:
    """The stored settings with body's changes, checked. A secret given as {"set": true} or left out is kept;
    "" clears it. Raises ValueError, said for Frank."""
    out = merged(stored)
    if not isinstance(body, dict):
        raise ValueError("Expected notification settings")
    if "digest" in body:
        if not isinstance(body["digest"], bool):
            raise ValueError("Daily digest is on or off")
        out["digest"] = body["digest"]
    provs = body.get("providers") or {}
    if not isinstance(provs, dict):
        raise ValueError("providers must be an object")
    for name, part in provs.items():
        if name not in PROVIDERS:
            raise ValueError("There's no notification service called %s" % name)
        if not isinstance(part, dict):
            raise ValueError("%s settings must be an object" % PROVIDERS[name][0])
        label, fields = PROVIDERS[name]
        cur = out["providers"][name]
        if "enabled" in part:
            if not isinstance(part["enabled"], bool):
                raise ValueError("%s on/off must be true or false" % label)
            cur["enabled"] = part["enabled"]
        if "events" in part:
            ev = part["events"]
            if not isinstance(ev, list) or any(e not in EVENTS for e in ev):
                raise ValueError("%s events are some of %s" % (label, ", ".join(EVENTS)))
            cur["events"] = [e for e in EVENTS if e in ev]
        for f, flabel, secret, _ in fields:
            if f not in part:
                continue
            v = part[f]
            if secret:
                if v == {"set": True}:
                    continue
                if not isinstance(v, str):
                    raise ValueError("%s's %s must be text" % (label, flabel))
                cur[f] = v.strip()
                continue
            if f == "port":
                try:
                    v = int(v)
                except (TypeError, ValueError):
                    raise ValueError("%s's port must be a number" % label) from None
                if not 0 < v < 65536:
                    raise ValueError("%s's port must be 1-65535" % label)
                cur[f] = v
                continue
            if not isinstance(v, str):
                raise ValueError("%s's %s must be text" % (label, flabel))
            v = v.strip()
            if f == "security" and v not in SECURITY:
                raise ValueError("%s's security is one of %s" % (label, ", ".join(SECURITY)))
            if f == "server" and v and not v.lower().startswith(("http://", "https://")):
                raise ValueError("%s's server must start with http:// or https://" % label)
            cur[f] = v
    return out


# ---------- sending ---------------------------------------------------------------------------------------------

def _post(url, data, headers):
    req = agent.request(url, data=data, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code


def _need(name, cfg, *fields):
    label, defs = PROVIDERS[name]
    names = {f: fl for f, fl, _, _ in defs}
    missing = [names[f] for f in fields if not cfg.get(f)]
    if missing:
        raise NotifyError("%s needs its %s" % (label, " and ".join(missing)))


def _redact(text, cfg, name):
    for f in _secret_fields(name):
        v = cfg.get(f)
        if v:
            text = text.replace(v, "•••")
            text = text.replace(urllib.parse.quote(v, safe=""), "•••")
    return text


def send(name, cfg, title, text, http=None, smtp=None):
    """Send one message through provider name with its settings cfg. Raises NotifyError (no secrets in it)."""
    http = http or _post
    label = PROVIDERS[name][0]
    try:
        if name == "pushover":
            _need(name, cfg, "token", "user")
            status = http("https://api.pushover.net/1/messages.json", urllib.parse.urlencode(
                {"token": cfg["token"], "user": cfg["user"], "title": title, "message": text}).encode(),
                {"Content-Type": "application/x-www-form-urlencoded"})
        elif name == "telegram":
            _need(name, cfg, "token", "chat_id")
            status = http("https://api.telegram.org/bot%s/sendMessage" % cfg["token"],
                          json.dumps({"chat_id": cfg["chat_id"], "text": title + "\n" + text}).encode(),
                          {"Content-Type": "application/json"})
        elif name == "discord":
            _need(name, cfg, "webhook")
            status = http(cfg["webhook"], json.dumps({"content": "**%s**\n%s" % (title, text)}).encode(),
                          {"Content-Type": "application/json"})
        elif name == "ntfy":
            _need(name, cfg, "server", "topic")
            headers = {"Title": title.encode("ascii", "replace").decode()}
            if cfg.get("token"):
                headers["Authorization"] = "Bearer %s" % cfg["token"]
            status = http(cfg["server"].rstrip("/") + "/" + urllib.parse.quote(cfg["topic"]), text.encode("utf-8"),
                          headers)
        elif name == "email":
            _need(name, cfg, "host", "to")
            _email(cfg, title, text, smtp or smtplib.SMTP)
            return
        else:
            raise NotifyError("There's no notification service called %s" % name)
    except NotifyError:
        raise
    except (OSError, smtplib.SMTPException, ValueError) as e:
        raise NotifyError(_redact("%s: %s" % (label, e), cfg, name)) from None
    if not 200 <= int(status) < 300:
        raise NotifyError("%s answered HTTP %s" % (label, status))


def _email(cfg, title, text, smtp_cls):
    m = EmailMessage()
    m["Subject"] = "Bag & Board: %s" % title
    m["From"] = cfg.get("sender") or cfg.get("user") or cfg["to"]
    m["To"] = cfg["to"]
    m.set_content(text)
    if cfg.get("security") == "ssl":
        cls = smtplib.SMTP_SSL if smtp_cls is smtplib.SMTP else smtp_cls
        s = cls(cfg["host"], int(cfg.get("port") or 465), timeout=20)
    else:
        s = smtp_cls(cfg["host"], int(cfg.get("port") or 587), timeout=20)
        if cfg.get("security", "starttls") == "starttls":
            s.starttls(context=ssl.create_default_context())
    try:
        if cfg.get("user"):
            s.login(cfg["user"], cfg.get("password") or "")
        s.send_message(m)
    finally:
        try:
            s.quit()
        except Exception:  # noqa: BLE001 - the message went; closing politely is best effort
            pass


# ---------- the notifier ----------------------------------------------------------------------------------------

class Notifier:
    def __init__(self, cat, feed, http=None, smtp=None, clock=time.time, local=datetime.datetime.now):
        self.cat, self.feed, self.http, self.smtp = cat, feed, http, smtp
        self.clock, self.local = clock, local
        self.lock = threading.Lock()
        self._queue = []          # {"provider", "title", "text", "tries", "due"}
        self._digest = []         # (event, msg) waiting for the day's digest
        self._digest_day = None   # the local date the last digest went out
        self._down = {}           # source -> {"since", "msg", "said"}
        self._failing = set()     # providers whose last message failed for good (said once)

    def settings(self) -> dict:
        try:
            return merged(self.cat.settings_get("notifications", {}))
        except Exception:  # noqa: BLE001 - an unreadable catalogue sends nothing this time
            return merged({})

    def on_entry(self, e):
        ev = e.get("event")
        if not ev:
            return
        kind, _, source = ev.partition(":")
        with self.lock:
            if kind == "source_down":
                self._down.setdefault(source, {"since": self.clock(), "msg": e["msg"], "said": False})
                return
            if kind == "source_up":
                self._down.pop(source, None)
                return
        if kind in EVENTS:
            self._event(kind, e["msg"])

    def _event(self, kind, msg):
        s = self.settings()
        with self.lock:
            if s["digest"] and kind != "source_down":
                self._digest.append((kind, msg))
                return
            for name, p in s["providers"].items():
                if p["enabled"] and kind in p["events"]:
                    self._queue.append({"provider": name, "title": EVENT_NAMES[kind], "text": msg, "tries": 0,
                                        "due": self.clock()})

    def tick(self):
        """One round: sources down long enough, the day's digest, then everything due."""
        now = self.clock()
        late = []
        with self.lock:
            for d in self._down.values():
                if not d["said"] and now - d["since"] >= DOWN_FOR:
                    d["said"] = True
                    late.append(d["msg"] + " (over an hour now)")
        for msg in late:
            self._event("source_down", msg)
        self._send_digest()
        with self.lock:
            due = [m for m in self._queue if m["due"] <= now]
            self._queue = [m for m in self._queue if m["due"] > now]
        if not due:
            return
        s = self.settings()
        for m in due:
            cfg = s["providers"][m["provider"]]
            try:
                send(m["provider"], cfg, m["title"], m["text"], http=self.http, smtp=self.smtp)
                self._failing.discard(m["provider"])
            except NotifyError as e:
                m["tries"] += 1
                if m["tries"] < TRIES:
                    m["due"] = now + BACKOFF[m["tries"] - 1]
                    with self.lock:
                        self._queue.append(m)
                elif m["provider"] not in self._failing:
                    self._failing.add(m["provider"])
                    self.feed.add("notify", "Couldn't send a notification: %s" % e, level="error")

    def _send_digest(self):
        today = self.local()
        with self.lock:
            if not self._digest or today.hour < DIGEST_HOUR or self._digest_day == today.date():
                return
            items, self._digest = self._digest, []
            self._digest_day = today.date()
        s = self.settings()
        for name, p in s["providers"].items():
            mine = ["%s: %s" % (EVENT_NAMES[k], msg) for k, msg in items if k in p["events"]]
            if p["enabled"] and mine:
                with self.lock:
                    self._queue.append({"provider": name, "title": "Today in Bag & Board", "text": "\n".join(mine),
                                        "tries": 0, "due": self.clock()})

    def test(self, name) -> dict:
        if name not in PROVIDERS:
            raise NotifyError("There's no notification service called %s" % name)
        send(name, self.settings()["providers"][name], "Test", "A test message from Bag & Board: notifications work.",
             http=self.http, smtp=self.smtp)
        return {"ok": True}

    def start(self, every: float = 5.0):
        def loop():
            while True:
                try:
                    self.tick()
                except Exception:  # noqa: BLE001 - keep going; the next round tries again
                    log.exception("notifications failed")
                time.sleep(every)
        threading.Thread(target=loop, daemon=True, name="notify").start()
