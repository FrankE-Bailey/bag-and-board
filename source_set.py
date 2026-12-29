"""Which sources are on, built from the stored settings, and the point rules.

Settings live in the app's catalogue under "sources" (logins and keys included: they never leave this process
except to the source they belong to) and the point rules under "rules"."""
import copy
import json
import os
import threading
import urllib.parse

import activity
import scoring
from easynews import EasynewsSource
from getcomics import GetComicsSource
from newznab import Indexer, NewznabSearch, UsenetSource, redact
from sabnzbd import SAB
from slsk_client import Client
from slsk_shares import problem
from soulseek import SoulseekSource
from sources import LABELS, DCSource
from torrents import Qbit, TorrentSource, TorznabSearch

NAMES = ("dc", "easynews", "usenet", "getcomics", "torrents", "soulseek")
# A new install searches GetComics alone: it's the one source that needs no account and no other program
DEFAULTS = {
    "dc": {"enabled": False},  # on when config.ini holds an AirDC++ login: see SourceSet.settings
    "easynews": {"enabled": False, "user": "", "password": ""},
    "usenet": {"enabled": False, "indexers": [], "sab": {"url": "http://localhost:8085", "key": "", "category": ""}},
    "getcomics": {"enabled": True},  # no login: nothing secret
    # auto: whether automatic search may use them too
    "torrents": {"enabled": False, "auto": False, "indexers": [],
                 "qbit": {"url": "http://localhost:8080", "user": "", "password": "", "category": "bagandboard"}},
    # shares: folders others may take comics from; nothing until they're picked. Nicotine+ and others use port 2234
    "soulseek": {"enabled": False, "auto": False, "user": "", "password": "", "port": 2244, "shares": [], "slots": 2},
}
HERE = os.path.dirname(os.path.abspath(__file__))


def merged(stored) -> dict:
    out = copy.deepcopy(DEFAULTS)
    stored = stored if isinstance(stored, dict) else {}
    for name in NAMES:
        part = stored.get(name)
        if isinstance(part, dict):
            for k, v in part.items():
                if k in ("sab", "qbit") and k in out[name] and isinstance(v, dict):
                    out[name][k].update(v)
                elif k in out[name]:
                    out[name][k] = v
    return out


def secrets(settings) -> list:
    s = merged(settings)
    return [x for x in [s["easynews"]["password"], s["usenet"]["sab"]["key"], s["torrents"]["qbit"]["password"],
                         s["soulseek"]["password"]]
            + [i.get("key", "") for n in ("usenet", "torrents") for i in s[n]["indexers"]] if x]


def public(settings) -> dict:
    """The settings as the page sees them: every password and key replaced by {"set": bool}."""
    s = merged(settings)
    s["easynews"]["password"] = {"set": bool(s["easynews"]["password"])}
    s["soulseek"]["password"] = {"set": bool(s["soulseek"]["password"])}
    s["usenet"]["sab"]["key"] = {"set": bool(s["usenet"]["sab"]["key"])}
    s["torrents"]["qbit"]["password"] = {"set": bool(s["torrents"]["qbit"]["password"])}
    for n in ("usenet", "torrents"):
        s[n]["indexers"] = [dict(i, key={"set": bool(i.get("key"))}) for i in s[n]["indexers"]]
    return s


def _url(value, what, blank_ok=False):
    if not isinstance(value, str):
        raise ValueError("%s must be text" % what)
    value = value.strip()
    if not value and blank_ok:
        return ""
    u = urllib.parse.urlsplit(value)
    if u.scheme not in ("http", "https") or not u.netloc:
        raise ValueError("%s must be an http:// or https:// address" % what)
    return value.rstrip("/")


def _host(url):
    return (urllib.parse.urlsplit(url or "").hostname or "").lower()


def _secret(part, field, old, what, moved=False):
    """moved: the address this secret is sent to changed host, so the stored one isn't kept: it would go to the
    new host (which a hostile page could have set) on the next request."""
    v = part.get(field, None)
    if v is None or v == {"set": True}:
        return "" if moved else old
    if not isinstance(v, str):
        raise ValueError("%s must be text" % what)
    return v.strip()


def _bool(part, field, old, what):
    v = part.get(field, old)
    if not isinstance(v, bool):
        raise ValueError("%s must be true or false" % what)
    return v


def _indexers(stored, given) -> list:
    """The stored indexers with the page's list applied, or ValueError."""
    if not isinstance(given, list):
        raise ValueError("indexers must be a list")
    old = {i["name"].lower(): i for i in stored}
    new, seen = [], set()
    for n, i in enumerate(given, 1):
        if not isinstance(i, dict):
            raise ValueError("indexer %d isn't an indexer" % n)
        name = i.get("name")
        if not isinstance(name, str) or not name.strip() or len(name.strip()) > 40:
            raise ValueError("indexer %d needs a name (up to 40 characters)" % n)
        name = name.strip()
        if name.lower() in seen:
            raise ValueError("two indexers are called %s" % name)
        seen.add(name.lower())
        was = old.get(str(i.get("was") or name).strip().lower(), {})
        url = _url(i.get("url", was.get("url", "")), "%s's address" % name)
        new.append({"name": name, "url": url,
                    "key": _secret(i, "key", was.get("key", ""), "%s's API key" % name,
                                   moved=bool(was) and _host(url) != _host(was.get("url"))),
                    "enabled": _bool(i, "enabled", was.get("enabled", True), "%s on/off" % name)})
    return new


def _soulseek(cur, given):
    cur["auto"] = _bool(given, "auto", cur["auto"], "Soulseek in automatic search")
    if "user" in given:
        user = given["user"]
        if not isinstance(user, str) or len(user.strip()) > 30 or not user.isascii():
            raise ValueError("A Soulseek username is up to 30 plain letters, numbers and signs")
        cur["user"] = user.strip()
    cur["password"] = _secret(given, "password", cur["password"], "Soulseek password")
    for f, low, high, what in (("port", 1024, 65535, "Soulseek's port"), ("slots", 1, 10, "Soulseek uploads at once")):
        v = given.get(f, cur[f])
        if isinstance(v, bool) or not isinstance(v, int) or not low <= v <= high:
            raise ValueError("%s must be a number from %d to %d" % (what, low, high))
        cur[f] = v
    if "shares" in given:
        shares = given["shares"]
        if not isinstance(shares, list) or len(shares) > 50:
            raise ValueError("Soulseek's shared folders must be a list")
        for s in shares:
            why = None if s in cur["shares"] else problem(s, HERE)  # one saved before may be on a drive that's off now
            if why:
                raise ValueError("Soulseek sharing: %s" % why)
        cur["shares"] = list(dict.fromkeys(s.strip() for s in shares))


def apply(stored, body) -> dict:
    """The stored settings with a partial update from the page applied, or ValueError saying what's wrong.
    An omitted secret, or {"set": true}, keeps the stored one; "" clears it."""
    if not isinstance(body, dict) or set(body) - set(NAMES):
        raise ValueError("Expected settings for %s" % ", ".join(NAMES))
    out = merged(stored)
    for name, part in body.items():
        if not isinstance(part, dict):
            raise ValueError("%s settings must be an object" % LABELS[name])
        out[name]["enabled"] = _bool(part, "enabled", out[name]["enabled"], "%s on/off" % LABELS[name])
    en = body.get("easynews") or {}
    if "user" in en:
        if not isinstance(en["user"], str):
            raise ValueError("Easynews username must be text")
        out["easynews"]["user"] = en["user"].strip()
    out["easynews"]["password"] = _secret(en, "password", out["easynews"]["password"], "Easynews password")
    us = body.get("usenet") or {}
    if "indexers" in us:
        out["usenet"]["indexers"] = _indexers(out["usenet"]["indexers"], us["indexers"])
    sab = us.get("sab")
    if sab is not None:
        if not isinstance(sab, dict):
            raise ValueError("SABnzbd settings must be an object")
        cur = out["usenet"]["sab"]
        old_host = _host(cur["url"])
        if "url" in sab:
            cur["url"] = _url(sab["url"], "SABnzbd's address", blank_ok=True)
        cur["key"] = _secret(sab, "key", cur["key"], "SABnzbd's API key", moved=_host(cur["url"]) != old_host)
        if "category" in sab:
            if not isinstance(sab["category"], str):
                raise ValueError("SABnzbd category must be text")
            cur["category"] = sab["category"].strip()
    to = body.get("torrents") or {}
    out["torrents"]["auto"] = _bool(to, "auto", out["torrents"]["auto"], "Torrents in automatic search")
    if "indexers" in to:
        out["torrents"]["indexers"] = _indexers(out["torrents"]["indexers"], to["indexers"])
    qb = to.get("qbit")
    if qb is not None:
        if not isinstance(qb, dict):
            raise ValueError("qBittorrent settings must be an object")
        cur = out["torrents"]["qbit"]
        old_host = _host(cur["url"])
        if "url" in qb:
            cur["url"] = _url(qb["url"], "qBittorrent's address", blank_ok=True)
        for f, what in (("user", "username"), ("category", "category")):
            if f in qb:
                if not isinstance(qb[f], str):
                    raise ValueError("qBittorrent %s must be text" % what)
                cur[f] = qb[f].strip()
        cur["password"] = _secret(qb, "password", cur["password"], "qBittorrent password", moved=_host(cur["url"]) != old_host)
    _soulseek(out["soulseek"], body.get("soulseek") or {})
    return out


class SourceSet:
    def __init__(self, cat, airdc, cfg, feed=None, build=None):
        self.cat, self.airdc, self.cfg = cat, airdc, cfg
        self.feed = feed or activity.FEED
        self.build = build or self._build
        self.current = {}  # name -> (settings snapshot, source)
        self.on = {}
        self.retired = []  # replaced sources that may still have downloads in flight
        self.dirty = True
        self.lock = threading.RLock()
        self.slsk = None  # the one connection to Soulseek: a name can be logged in once, so sources share it

    def _build(self, name, s):
        if name == "dc":
            return DCSource(self.airdc, self.cfg.search_gap, self.cfg.collect_wait, feed=self.feed)
        if name == "easynews":
            return EasynewsSource(s["user"], s["password"], feed=self.feed)
        if name == "getcomics":
            return GetComicsSource(feed=self.feed)
        if name == "soulseek":
            if self.slsk is None:
                self.slsk = Client(getattr(self.cfg, "staging_dir", None), self.feed,
                                   blocked=self.cat.settings_get("soulseek_blocked", {}),
                                   save_blocked=lambda b: self.cat.settings_set("soulseek_blocked", b),
                                   resting=self.cat.settings_get("soulseek_resting", {}),
                                   save_resting=lambda r: self.cat.settings_set("soulseek_resting", r))
            self.slsk.configure(s["user"], s["password"], s["port"], s["shares"], s["slots"])
            return SoulseekSource(self.slsk, auto=s["auto"])
        indexers = [Indexer(i["name"], i["url"], i.get("key", ""), i.get("enabled", True)) for i in s["indexers"]]
        if name == "torrents":
            q = s["qbit"]
            return TorrentSource(TorznabSearch(indexers, feed=self.feed), Qbit(q["url"], q["user"], q["password"], q["category"]),
                                 auto=s["auto"], feed=self.feed, staging=getattr(self.cfg, "staging_dir", None))
        search = NewznabSearch(indexers, feed=self.feed)
        return UsenetSource(search, SAB(s["sab"]["url"], s["sab"]["key"], s["sab"]["category"]), feed=self.feed,
                            staging=getattr(self.cfg, "staging_dir", None))

    def settings(self) -> dict:
        """The stored settings over the defaults. Until Settings has saved a choice, the DC hubs are on if config.ini
        holds an AirDC++ login."""
        stored = self.cat.settings_get("sources", {})
        out = merged(stored)
        dc = stored.get("dc") if isinstance(stored, dict) else None
        if not (isinstance(dc, dict) and "enabled" in dc):
            out["dc"]["enabled"] = bool(self.cfg.airdc_user and self.cfg.airdc_pass and self.cfg.airdc_pass != "CHANGE-ME")
        return out

    def reload(self):
        with self.lock:
            self.dirty = True

    def _refresh(self):
        with self.lock:
            if not self.dirty:
                return
            s = self.settings()
            for name in NAMES:
                snap = json.dumps({k: v for k, v in s[name].items() if k != "enabled"}, sort_keys=True)
                old = self.current.get(name)
                if old is None or old[0] != snap:
                    if old is not None and not hasattr(old[1], "switch"):  # Soulseek's goes on in the new one
                        self.retired.append(old[1])
                    self.current[name] = (snap, self.build(name, s[name]))
                self.on[name] = bool(s[name]["enabled"])
                if hasattr(self.current[name][1], "switch"):
                    self.current[name][1].switch(self.on[name])
            self.dirty = False

    def enabled(self) -> list:
        self._refresh()
        with self.lock:
            return [self.current[n][1] for n in NAMES if self.on[n]]

    def get(self, name):
        """The source by name, even when it's turned off, so downloads already queued on it can finish."""
        self._refresh()
        with self.lock:
            got = self.current.get(name)
            return got[1] if got else None

    def watched(self) -> list:
        """The sources whose downloads the queue follows: the enabled ones, and any other still busy."""
        self._refresh()
        with self.lock:
            busy = lambda s: bool(getattr(s, "busy", lambda: False)())  # noqa: E731
            self.retired = [s for s in self.retired if busy(s)]
            out = [self.current[n][1] for n in NAMES if self.on[n]]
            out += [self.current[n][1] for n in NAMES if not self.on[n] and busy(self.current[n][1])]
            return out + self.retired

    def statuses(self) -> dict:
        self._refresh()
        out = {}
        for name in NAMES:
            with self.lock:
                on, src = self.on[name], self.current[name][1]
            try:
                out[name] = src.status() if on else "off"
            except Exception:  # noqa: BLE001 - a status check never breaks the health poll
                out[name] = "unreachable"
        return out

    def indexer_statuses(self, name="usenet") -> dict:
        src = self.get(name)
        return src.statuses() if src is not None and hasattr(src, "statuses") else {}

    def soulseek_info(self):
        """How the Soulseek connection and sharing are doing, for the Settings page; None when there's nothing to say."""
        src = self.get("soulseek")
        return src.info() if src is not None and hasattr(src, "info") else None

    def rules(self) -> list:
        return self.cat.settings_get("rules", scoring.DEFAULT_RULES)

    def test(self, name) -> dict:
        """One small search on a freshly built source (on or off), for the Settings page's Test button.
        Soulseek's is the one in use: a second login would end the first."""
        s = self.settings()
        hide = secrets(s)
        src = self.get(name)
        if hasattr(src, "wake"):
            src.wake()
        else:
            src = self.build(name, s[name])
        try:
            b = src.search("Batman", 1, lambda: False)
            if hasattr(src, "sab"):
                src.sab.version()
            if hasattr(src, "ready"):
                src.ready()
            n = len(b.hits) if b else 0
            if b is not None:
                src.release(b.handle)
            ok, msg = True, "Searched for \"Batman\": %d result%s" % (n, "" if n == 1 else "s")
        except Exception as e:  # noqa: BLE001 - the page shows what went wrong
            ok, msg = False, str(e) or type(e).__name__
        try:
            status = src.status()
        except Exception:  # noqa: BLE001
            status = "unreachable"
        return {"ok": ok, "status": status, "message": redact(msg, hide)}
