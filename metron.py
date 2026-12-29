"""Metron (metron.cloud): pictures of an issue's variant covers, for the ones that aren't in the library.

It needs the person's own free account and its API token. It is asked only about an issue whose covers are being looked
at, two small requests, and its answer is kept; it slows down or stops when Metron says to. The token goes to Metron's
API and nowhere else: a redirect isn't followed, and the pictures are fetched without it (covers.metron)."""
import json
import logging
import re
import threading
import time
import urllib.error
import urllib.request

import agent
import gcd
import store

log = logging.getLogger(__name__)

SETTING = "metron_token"
API = "https://metron.cloud/api/"
PICTURE = re.compile(r"^https://static\.metron\.cloud/media/[A-Za-z0-9_./%-]+$")
TOKEN = re.compile(r"[\x21-\x7e]{8,300}")
CREDIT = "Pictures from Metron (metron.cloud)"
TIMEOUT = 20
MAX_BYTES = 4 << 20
GAP = 1  # seconds between two requests
PATIENCE = 8  # seconds a page waits for its turn
KEEP = 90 * 86400  # an answer with pictures
KEEP_NONE = 14 * 86400  # one without


class MetronError(Exception):
    """Why Metron gave no answer, said for the page."""


class Refused(MetronError):
    """The token isn't one Metron takes."""


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a):  # so the token can't follow one to another site
        return None


class Metron:
    def __init__(self, token_fn, opener=None, wall=time.time, sleep=time.sleep):
        self.token_fn, self.wall, self.sleep = token_fn, wall, sleep
        self.opener = opener or urllib.request.build_opener(NoRedirect).open
        self.lock = threading.Lock()
        self.last = self.until = 0.0  # the last request; nothing is asked before `until`

    def _ask(self, path, token):
        left = self.until - self.wall()
        if left > 0:
            raise MetronError("Metron asks for a pause: try again in %s" % (
                "a minute" if left <= 60 else "%d minutes" % -(-left // 60)))
        wait = self.last + GAP - self.wall()
        if 0 < wait <= GAP:
            self.sleep(wait)
        self.last = self.wall()
        try:
            req = agent.request(API + path, headers={"Authorization": "Bearer " + token, "Accept": "application/json"})
            with self.opener(req, timeout=TIMEOUT) as r:
                if r.headers.get("X-RateLimit-Burst-Remaining") == "0":
                    self._pause(r.headers.get("X-RateLimit-Burst-Reset"), self.wall())
                raw = r.read(MAX_BYTES + 1)
            return json.loads(raw) if len(raw) <= MAX_BYTES else None
        except urllib.error.HTTPError as e:
            if e.code in (401, 403):
                raise Refused("Metron refused the token (Settings → Connections)") from None
            if e.code == 429:
                self._pause((e.headers or {}).get("Retry-After"), 0)
                raise MetronError("Metron asks for a pause: try again in a few minutes") from None
            raise MetronError("Metron answered with error %d" % e.code) from None
        except ValueError:
            return None
        except OSError:
            raise MetronError("Metron didn't answer") from None

    def _pause(self, said, base):
        """Nothing more is asked until the time Metron gave (seconds from now, or a time of day less base)."""
        try:
            s = float(said) - base
        except (TypeError, ValueError):
            s = 60
        self.until = self.wall() + max(1, min(s, 86400))

    def check(self, token):
        """Raises MetronError unless Metron takes this token."""
        with self.lock:
            self._ask("issue/?cv_id=1", token)

    def issue(self, cv_id) -> tuple:
        """(its number at Metron or None, [{name, image}] of the variant covers it has a picture of)."""
        if not re.fullmatch(r"[0-9]{1,12}", str(cv_id)):
            return None, []
        if not self.lock.acquire(timeout=PATIENCE):
            raise MetronError("Metron is still answering about another issue: open this page again in a moment")
        try:
            token = self.token_fn()
            got = self._ask("issue/?cv_id=%s" % cv_id, token)
            rows = got.get("results") if isinstance(got, dict) else None
            if rows == []:
                return None, []
            mid = rows[0].get("id") if isinstance(rows, list) and isinstance(rows[0], dict) else None
            if not isinstance(mid, int):
                raise MetronError("Metron sent something unexpected")
            got = self._ask("issue/%d/" % mid, token)
        finally:
            self.lock.release()
        found = (got.get("variants") if isinstance(got, dict) else None) or []
        return mid, [{"name": re.sub(r"\s+", " ", str(v.get("name") or "")).strip()[:200], "image": v["image"]}
                     for v in (found if isinstance(found, list) else [])
                     if isinstance(v, dict) and isinstance(v.get("image"), str) and PICTURE.match(v["image"])]


class CoverPictures:
    """The pictures of each issue's variant covers, asked for once and kept in the app's database."""

    def __init__(self, db_path, client, wall=time.time):
        self.db_path, self.client, self.wall = db_path, client, wall

    def _q(self, sql, args=()):
        c = store.open_db(self.db_path)
        try:
            with c:
                return c.execute(sql, args).fetchall()
        finally:
            c.close()

    def _kept(self, issue_id):
        rows = self._q("select json, at from metron_covers where issue_id = ?", (str(issue_id),))
        return (json.loads(rows[0][0]), rows[0][1]) if rows else (None, 0)

    def url(self, issue_id, n):
        """The address of an issue's nth picture, or None."""
        kept, _ = self._kept(issue_id)
        return kept[n]["image"] if kept and 0 <= n < len(kept) else None

    def issue(self, comic_id, issue_id, known, missing, held) -> dict:
        """The pictures of covers that aren't in the library: {on, pictures: [{n, name, image, called}], error}. known: the listed
        names of the issue's covers, missing: those not in the library, held: what the library's own are called. called: the
        listed name a picture can be tied to, else None (it may then be one the library has)."""
        if not self.client.token_fn():
            return {"on": False, "pictures": [], "error": None}
        kept, at = self._kept(issue_id)
        error = None
        if kept is None or self.wall() - at > (KEEP if kept else KEEP_NONE):
            try:
                _, kept = self.client.issue(issue_id)
                self._q("insert or replace into metron_covers (issue_id, comic_id, json, at) values (?, ?, ?, ?)",
                        (str(issue_id), str(comic_id), json.dumps(kept), self.wall()))
            except MetronError as e:
                error = str(e) if kept is None else None
                log.info("Metron: %s", e)
        kept = kept or []
        names = [p["name"] for p in kept]
        ties = gcd.pair(names, known)
        if len(kept) == len(known) == 1 and not ties and gcd.says_nothing(names[0]):
            ties = {0: 0}  # one picture, one listed cover, and nothing said against it
        rest = [n for n in range(len(kept)) if n not in ties]
        have = {rest[i] for i in gcd.pair([names[n] for n in rest], held)}
        return {"on": True, "error": error, "pictures": [
            {"n": n, "name": names[n], "image": kept[n]["image"], "called": known[ties[n]] if n in ties else None} for n in range(len(kept))
            if n not in have and (n not in ties or known[ties[n]] in missing)]}
