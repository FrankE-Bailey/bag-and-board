"""Load the app's config.ini."""
import configparser
import os
from dataclasses import dataclass, field

HERE = os.path.dirname(os.path.abspath(__file__))
# Points for the auto-download pick: the highest total per issue is the one downloaded
SCORING_DEFAULTS = {"digital": 10, "empire": 10, "largest": 10}


@dataclass(frozen=True)
class Config:
    port: int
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
    comicvine_from: str = ""  # "app" (this config.ini) or "" (none)
    library_roots: tuple = ()  # empty: the deepest folder holding every series folder
    airdc_staging: str = ""  # [airdcpp] staging_dir: staging as AirDC++ sees it, when it runs on another computer
    listen_network: bool = False  # [app] listen = network: other devices on the network can open the app


def load(tool_ini: str = os.path.join(HERE, "config.ini")) -> Config:
    cp = configparser.RawConfigParser()
    if not cp.read(tool_ini, encoding="utf-8"):
        raise FileNotFoundError(tool_ini)
    g = lambda s, k, d=None: cp.get(s, k, fallback=d)
    own_cv = (g("comicvine", "api_key", "") or "").strip()
    return Config(
        port=int(g("app", "port", "8095")),
        listen_network=(g("app", "listen", "") or "").strip().lower() == "network",
        annuals_on=(g("app", "annuals_on", "") or "false").strip().lower() in ("true", "1", "yes"),
        airdc_url=g("airdcpp", "url", "http://127.0.0.1:5600").rstrip("/"),
        airdc_user=g("airdcpp", "user", ""),
        airdc_pass=g("airdcpp", "password", ""),
        staging_dir=os.path.expanduser((g("app", "staging_dir", "") or "").strip()) or os.path.join(HERE, "data", "staging"),
        airdc_staging=(g("airdcpp", "staging_dir", "") or "").strip(),
        search_gap=float(g("app", "search_gap_seconds", "10")),
        collect_wait=float(g("app", "collect_wait_seconds", "5")),
        scoring={k: int(g("scoring", k, str(v))) for k, v in SCORING_DEFAULTS.items()},
        app_db=os.path.expanduser(g("app", "app_db", "") or "") or os.path.join(HERE, "data", "app.db"),
        comicvine_key=own_cv,
        comicvine_from="app" if own_cv else "",
        library_roots=tuple(os.path.expanduser(r.strip()) for r in (g("library", "roots", "") or "").split(";") if r.strip()),
    )
