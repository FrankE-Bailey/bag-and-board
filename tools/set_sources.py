"""Turn on Easynews and usenet in the running finder, typing nothing into the page.

    python tools/set_sources.py [--url http://127.0.0.1:8095] [--category comics-finder]
                                [--indexer NAME URL KEYFILE]

--indexer uses that Newznab indexer, its API key read from KEYFILE, instead of Mylar's.
A source you skip keeps whatever is already saved for it.

Asks for your Easynews username and password (the password isn't echoed). The Newznab indexers and the SABnzbd
address and key are taken from Mylar's config.ini, after asking. Everything is sent only to the finder on this
machine, which keeps it; nothing is printed, and the finder only ever answers whether a key is set. Each source is
then tested with one small search ("Batman"); nothing is downloaded.
"""
import argparse
import getpass
import json
import os
import sys
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

import config  # noqa: E402

DEFAULT_CATEGORY = "comics-finder"
MYLAR_CATEGORY = "comic-related"  # Mylar's own: Mylar would take these downloads


def mylar_secrets(mylar_ini: str) -> dict:
    """Mylar's indexers with their keys, and its SABnzbd address and key ("" where missing)."""
    try:
        m = config._read_mylar_ini(mylar_ini)
    except OSError:
        return {"indexers": [], "sab_url": "", "sab_key": ""}
    parts = [p.strip() for p in m.get("extra_newznabs", "").split(",")] if m.get("extra_newznabs") else []
    size = 7 if len(parts) % 7 == 0 else 6 if len(parts) % 6 == 0 else 0
    indexers = []
    for n in range(0, len(parts) if size else 0, size):
        name, url, key, enabled = parts[n], parts[n + 1], parts[n + 3], parts[n + 5]
        if name and url.startswith(("http://", "https://")):
            indexers.append({"name": name, "url": url, "key": key, "enabled": enabled.lower() in ("1", "true", "yes")})
    host = m.get("sab_host", "")
    if host and not host.startswith(("http://", "https://")):
        host = "http://" + host
    return {"indexers": indexers, "sab_url": host, "sab_key": m.get("sab_apikey", "")}


def indexer_from_file(name, url, key_file) -> dict:
    """A Newznab indexer whose API key is the first line of key_file (never printed)."""
    try:
        with open(key_file, encoding="utf-8-sig") as f:
            key = (f.readline() or "").strip()
    except OSError as e:
        raise SystemExit("Couldn't read the key file %s (%s)" % (key_file, type(e).__name__)) from None
    if not key:
        raise SystemExit("The key file %s is empty" % key_file)
    if not url.startswith(("http://", "https://")):
        raise SystemExit("The indexer's address must start with https://")
    return {"name": name, "url": url, "key": key, "enabled": True}


def build_body(user, password, indexers, sab_url, sab_key, category) -> dict:
    """The settings to send. A source with nothing given is left out, so what's saved for it stays."""
    if not category or category.strip().lower() == MYLAR_CATEGORY:
        category = DEFAULT_CATEGORY
    body = {}
    if user:
        body["easynews"] = {"enabled": bool(password), "user": user}
        if password:
            body["easynews"]["password"] = password
    if indexers:
        body["usenet"] = {"enabled": True, "indexers": indexers,
                          "sab": {"url": sab_url or "http://localhost:8085", "category": category}}
        if sab_key:
            body["usenet"]["sab"]["key"] = sab_key
    return body


def post(base, path, body):
    req = urllib.request.Request(base.rstrip("/") + path, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read()).get("error")
        except ValueError:
            msg = None
        raise SystemExit("The finder said no: %s" % (msg or "HTTP %d" % e.code)) from None
    except OSError as e:
        raise SystemExit("Couldn't reach the finder at %s (%s) — is it running?" % (base, type(e).__name__)) from None


def ask_yes(question):
    return input(question + " [Y/n] ").strip().lower() in ("", "y", "yes")


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--url", default="http://127.0.0.1:8095", help="the finder (default %(default)s)")
    ap.add_argument("--category", default=DEFAULT_CATEGORY, help="SABnzbd category for the finder's downloads "
                                                                   "(default %(default)s; never Mylar's comic-related)")
    ap.add_argument("--indexer", nargs=3, metavar=("NAME", "URL", "KEYFILE"),
                    help="use this Newznab indexer, its API key read from KEYFILE, instead of Mylar's")
    a = ap.parse_args()
    if not a.url.startswith(("http://127.0.0.1", "http://localhost")):
        raise SystemExit("Only a finder on this machine (127.0.0.1 or localhost) gets your keys.")

    print("Easynews — leave the username blank to skip it.")
    user = input("  username: ").strip()
    password = getpass.getpass("  password (not shown): ") if user else ""

    mylar = mylar_secrets(config.load().mylar_ini)
    indexers, sab_url, sab_key = [], "", ""
    if a.indexer:
        indexers = [indexer_from_file(*a.indexer)]
        print("Newznab indexer: %s at %s (key read from %s)" % (a.indexer[0], a.indexer[1], a.indexer[2]))
    elif mylar["indexers"]:
        print("Mylar's Newznab indexers: " + ", ".join("%s (%s)" % (i["name"], "on" if i["enabled"] else "off")
                                                       for i in mylar["indexers"]))
        if ask_yes("Use them, with the keys from Mylar's config.ini?"):
            indexers = mylar["indexers"]
    if not indexers and ask_yes("Add a Newznab indexer by hand?"):
        name = input("  name: ").strip()
        url = input("  address (https://…): ").strip()
        key = getpass.getpass("  API key (not shown): ").strip()
        if name and url and key:
            indexers = [{"name": name, "url": url, "key": key, "enabled": True}]
    if indexers:
        if mylar["sab_key"] and ask_yes("Use SABnzbd at %s with the key from Mylar's config.ini?" % (mylar["sab_url"] or "localhost:8085")):
            sab_url, sab_key = mylar["sab_url"], mylar["sab_key"]
        else:
            sab_url = input("  SABnzbd address [http://localhost:8085]: ").strip() or "http://localhost:8085"
            sab_key = getpass.getpass("  SABnzbd API key (not shown): ").strip()
        print("  SABnzbd category for the finder's downloads: %s" % (a.category if a.category.lower() != MYLAR_CATEGORY
                                                                     else DEFAULT_CATEGORY))
        print("  (SABnzbd needs that category set up under Config → Categories, or it uses its default.)")

    body = build_body(user, password, indexers, sab_url, sab_key, a.category)
    out = post(a.url, "/api/settings/sources", body)
    print("\nSaved. Sources now: " + ", ".join("%s %s" % kv for kv in out["statuses"].items()))
    for name in ("dc", "easynews", "usenet"):
        if out["statuses"].get(name) != "off":
            t = post(a.url, "/api/sources/%s/test" % name, {})
            print("  test %-8s %s %s" % (name, "✓" if t["ok"] else "✗", t["message"]))


if __name__ == "__main__":
    main()
