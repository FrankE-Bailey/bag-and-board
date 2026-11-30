"""Thin wrapper over Mylar's /api."""
import json
import urllib.error
import urllib.parse
import urllib.request


class MylarApiError(Exception):
    def __init__(self, message: str, unreachable: bool = False):
        super().__init__(message)
        self.unreachable = unreachable  # True: worth retrying; False: Mylar refused the request


class MylarApi:
    def __init__(self, base: str, api_key: str, timeout: float = 30):
        self.base, self.key, self.timeout = base.rstrip("/"), api_key, timeout

    def _call(self, cmd: str, **params) -> str:
        url = self.base + "/api?" + urllib.parse.urlencode(dict(apikey=self.key, cmd=cmd, **params))
        try:
            with urllib.request.urlopen(url, timeout=self.timeout) as r:
                body = r.read().decode("utf-8", "replace")
        except (urllib.error.URLError, OSError) as e:
            raise MylarApiError("Mylar not reachable: %s" % getattr(e, "reason", e), unreachable=True) from e
        try:
            data = json.loads(body)
        except ValueError:
            return body
        if isinstance(data, dict) and data.get("success") is False:
            err = data.get("error") or {}
            raise MylarApiError(err.get("message") if isinstance(err, dict) else str(err))
        return body

    def ping(self) -> bool:
        try:
            self._call("getVersion")
            return True
        except MylarApiError:
            return False

    def force_process(self, folder: str, filename: str, issue_id: str, comic_id: str) -> str:
        return self._call("forceProcess", nzb_name=filename, nzb_folder=folder, issueid=issue_id, comicid=comic_id)
