"""Load the tool's config.ini plus the values it still borrows from Mylar's config.ini. Mylar's file is optional:
without it the app starts on its own settings (its own ComicVine key and annuals setting), as at switchover
position 3 with Mylar gone."""
import configparser
import os
from dataclasses import dataclass, field

HERE = os.path.dirname(os.path.abspath(__file__))
# Points for the auto-download pick: the highest total per issue is the one downloaded
SCORING_DEFAULTS = {"digital": 10, "empire": 10, "largest": 10}


@dataclass(frozen=True)
class Config:
    port: int
    mylar_db: str
    mylar_base: str
    mylar_api_key: str
    annuals_on: bool
    airdc_url: str
    airdc_user: str
    airdc_pass: str
    staging_dir: str
    search_gap: float
    collect_wait: float
    scoring: dict = field(default_factory=lambda: dict(SCORING_DEFAULTS))
    app_db: str = os.path.join(HERE, "data", "app.db")
    comicvine_key: str = ""
    comicvine_from: str = ""  # "app" (this config.ini), "mylar" (borrowed from Mylar's) or "" (none)
    library_roots: tuple = ()  # empty: the deepest folder holding every series folder
    mylar_ini: str = ""  # Mylar's config.ini, for the names and addresses of its indexers (never their keys)


def _read_mylar_ini(path: str) -> dict:
    # Mylar's ini is read line by line: values may contain '%' and sections are irrelevant here.
    out = {}
    if not path or not os.path.isfile(path):
        return out  # no Mylar: nothing borrowed
    with open(path, encoding="utf-8") as f:
        for line in f:
            if "=" in line and not line.lstrip().startswith(("[", "#", ";")):
                k, v = line.split("=", 1)
                out.setdefault(k.strip().lower(), v.strip())
    return out


def load(tool_ini: str = os.path.join(HERE, "config.ini"), mylar_ini: str | None = None) -> Config:
    cp = configparser.RawConfigParser()
    if not cp.read(tool_ini, encoding="utf-8"):
        raise FileNotFoundError(tool_ini)
    g = lambda s, k, d=None: cp.get(s, k, fallback=d)
    mylar_ini = mylar_ini or g("mylar", "config_ini", r"Q:\Mylar3\config.ini")
    m = _read_mylar_ini(mylar_ini)
    own_cv = (g("comicvine", "api_key", "") or "").strip()
    return Config(
        port=int(g("app", "port", "8095")),
        mylar_db=g("mylar", "db", r"Q:\Mylar3\mylar.db"),
        mylar_base="http://%s:%s" % (m.get("http_host", "127.0.0.1"), m.get("http_port", "8090")),
        mylar_api_key=m.get("api_key", ""),
        # this config.ini's [app] annuals_on wins; Mylar's only counts while this one doesn't say
        annuals_on=(g("app", "annuals_on", "") or m.get("annuals_on", "false")).strip().lower() in ("true", "1", "yes"),
        airdc_url=g("airdcpp", "url", "http://127.0.0.1:5600").rstrip("/"),
        airdc_user=g("airdcpp", "user", ""),
        airdc_pass=g("airdcpp", "password", ""),
        staging_dir=g("app", "staging_dir", r"q:\Media\mylar_airdc"),
        search_gap=float(g("app", "search_gap_seconds", "10")),
        collect_wait=float(g("app", "collect_wait_seconds", "5")),
        scoring={k: int(g("scoring", k, str(v))) for k, v in SCORING_DEFAULTS.items()},
        app_db=g("app", "app_db", "") or os.path.join(HERE, "data", "app.db"),
        # optional: Mylar's own ComicVine key is used when this one is blank
        comicvine_key=own_cv or m.get("comicvine_api", ""),
        comicvine_from="app" if own_cv else ("mylar" if m.get("comicvine_api") else ""),
        library_roots=tuple(r.strip() for r in (g("library", "roots", "") or "").split(";") if r.strip()),
        mylar_ini=mylar_ini,
    )


def mylar_indexers(mylar_ini: str) -> list:
    """Mylar's Newznab indexers as [{name, url, enabled}], to show in Settings. Their API keys are skipped:
    Frank types keys into this app himself."""
    try:
        raw = _read_mylar_ini(mylar_ini).get("extra_newznabs", "")
    except OSError:
        return []
    parts = [p.strip() for p in raw.split(",")] if raw else []
    # (name, host, verify, apikey, uid, enabled[, priority]): seven per indexer in Mylar 3, six in older ones
    size = 7 if len(parts) % 7 == 0 else 6 if len(parts) % 6 == 0 else 0
    out = []
    for n in range(0, len(parts) if size else 0, size):
        name, url, enabled = parts[n], parts[n + 1], parts[n + 5]
        if name and url.startswith(("http://", "https://")):
            out.append({"name": name, "url": url, "enabled": enabled.lower() in ("1", "true", "yes")})
    return out
