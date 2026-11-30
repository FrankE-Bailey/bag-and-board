"""Capture real AirDC++ Web API responses into tests/fixtures/airdcpp/ (auth token redacted).

Run from the project folder once the AirDC++ Web Server is on and config.ini is filled in:
    D:\\Programs\\Python310\\python.exe tools\\probe_airdcpp.py
"""
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import config  # noqa: E402
from airdcpp import AirDC  # noqa: E402

OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tests", "fixtures", "airdcpp", "live")


def save(name, data, secrets):
    txt = json.dumps(data, indent=1, ensure_ascii=False)
    for s in secrets:
        if s:
            txt = txt.replace(s, "X")
    with open(os.path.join(OUT, name + ".json"), "w", encoding="utf-8") as f:
        f.write(txt)
    print("saved", name)


def main():
    cfg = config.load()
    os.makedirs(OUT, exist_ok=True)
    c = AirDC(cfg.airdc_url, cfg.airdc_user, cfg.airdc_pass)
    st, auth = c._raw("POST", "/sessions/authorize", {"username": cfg.airdc_user, "password": cfg.airdc_pass}, auth=False)
    if st != 200:
        sys.exit("authorize failed: %s %s" % (st, auth))
    c.token = auth["auth_token"]
    secrets = [c.token, cfg.airdc_pass]
    save("authorize", auth, secrets)
    save("hubs", c._call("GET", "/hubs"), secrets)
    inst = c._call("POST", "/search", {"expiration_minutes": 10})
    save("create_instance", inst, secrets)
    save("hub_search", c._call("POST", "/search/%d/hub_search" % inst["id"],
                               {"query": {"pattern": "Hellblazer 001", "extensions": ["cbr", "cbz"], "file_type": "any"}}), secrets)
    time.sleep(6)
    save("results", c._call("GET", "/search/%d/results/0/50" % inst["id"]), secrets)
    save("bundles", c._call("GET", "/queue/bundles/0/50"), secrets)
    c.delete_instance(inst["id"])
    print("status():", c.status())


if __name__ == "__main__":
    main()
