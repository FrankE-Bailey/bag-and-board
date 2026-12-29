"""SABnzbd's API: hand it an NZB link, then watch its queue and history.

Its API key and the NZB link (which holds the indexer's key) are redacted from every error."""
import json
import urllib.error
import urllib.parse
import urllib.request

import agent
from newznab import redact
from sources import SourceError

TIMEOUT = 15


def _urllib_http(url, headers):
    req = agent.request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            return r.status, dict(r.headers), r.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers or {}), b""


class SAB:
    def __init__(self, url, key, category="", http=None):
        self.url, self.key, self.category = (url or "").rstrip("/"), key or "", category or ""
        self.http = http or _urllib_http

    def _call(self, mode, secrets=(), **params):
        hide = [self.key, *secrets]
        q = urllib.parse.urlencode(dict(mode=mode, **params, output="json", apikey=self.key))
        try:
            status, _, body = self.http(self.url + "/api?" + q, {"Accept": "application/json"})
        except Exception as e:  # noqa: BLE001 - its text may hold the URL, so only its type is said
            raise SourceError("unreachable", "SABnzbd didn't answer (%s)" % type(e).__name__) from None
        if status in (401, 403):
            raise SourceError("auth", "SABnzbd refused the API key (HTTP %d)" % status)
        if status != 200:
            raise SourceError("unreachable", "SABnzbd answered HTTP %d" % status)
        try:
            out = json.loads(body.decode("utf-8", "replace"))
            if not isinstance(out, dict):
                raise ValueError
        except ValueError:
            raise SourceError("unreachable", "SABnzbd sent something that isn't an API answer") from None
        if out.get("status") is False or out.get("error"):
            err = redact(str(out.get("error") or "refused")[:200], hide)
            kind = "auth" if "api key" in err.lower() else "other"
            raise SourceError(kind, "SABnzbd: " + err)
        return out

    def add_url(self, nzb_url, nzbname) -> str:
        params = dict(name=nzb_url, nzbname=nzbname)
        if self.category:
            params["cat"] = self.category
        out = self._call("addurl", secrets=[nzb_url], **params)
        ids = out.get("nzo_ids") or []
        if not ids:
            raise SourceError("other", "SABnzbd didn't take the NZB")
        return str(ids[0])

    def queue(self) -> dict:
        slots = (self._call("queue").get("queue") or {}).get("slots") or []
        return {s["nzo_id"]: {"percentage": s.get("percentage"), "status": s.get("status"), "name": s.get("filename")}
                for s in slots if isinstance(s, dict) and s.get("nzo_id")}

    def history(self) -> dict:
        slots = (self._call("history", limit=200).get("history") or {}).get("slots") or []
        return {s["nzo_id"]: {"status": s.get("status"), "storage": s.get("storage"), "fail_message": s.get("fail_message"),
                              "name": s.get("name")}
                for s in slots if isinstance(s, dict) and s.get("nzo_id")}

    def remove(self, nzo_id: str) -> None:
        """Take a job out of SAB's queue and history, with what it downloaded (a failed or stalled download)."""
        self._call("queue", name="delete", value=nzo_id, del_files=1)
        self._call("history", name="delete", value=nzo_id, del_files=1)

    def version(self) -> str:
        return str(self._call("version").get("version") or "")
