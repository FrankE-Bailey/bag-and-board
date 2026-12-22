"""Thin wrapper over Mylar's /api."""
import json
import urllib.error
import urllib.parse
import urllib.request

import activity


class MylarApiError(Exception):
    def __init__(self, message: str, unreachable: bool = False):
        super().__init__(message)
        self.unreachable = unreachable  # True: worth retrying; False: Mylar refused the request


class MylarApi:
    def __init__(self, base: str, api_key: str, timeout: float = 30, feed=None):
        self.base, self.key, self.timeout = base.rstrip("/"), api_key, timeout
        self.feed = feed or activity.FEED

    def _call(self, cmd: str, **params) -> str:
        shown = "%s %s" % (cmd, " ".join("%s=%s" % kv for kv in params.items())) if params else cmd
        try:
            body = self._call_raw(cmd, **params)
        except MylarApiError as e:
            self.feed.add("mylar", "%s → %s" % (shown, e), level="error", poll=cmd == "getVersion")
            raise
        self.feed.add("mylar", "%s → %s" % (shown, activity.brief(body)), activity.pretty(body),
                      poll=cmd == "getVersion")
        return body

    def _call_raw(self, cmd: str, **params) -> str:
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

    def recheck_files(self, comic_id: str) -> str:
        """Ask Mylar to rescan a series folder and mark the issues it finds there."""
        return self._call("recheckFiles", id=comic_id)

    def add_comic(self, comic_id: str) -> str:
        """Ask Mylar to add a series by its ComicVine volume ID. Returns Mylar's message; raises unless it says yes."""
        body = self._call("addComic", id=comic_id)
        try:
            data = json.loads(body)
        except ValueError:
            data = None
        if not (isinstance(data, dict) and data.get("success") is True):
            raise MylarApiError("Mylar didn't accept the series: %s" % activity.brief(body))
        msg = data.get("data")
        return msg if isinstance(msg, str) else "Mylar is adding the series"

    def force_process(self, folder: str, filename: str, issue_id: str, comic_id: str) -> str:
        return self._call("forceProcess", nzb_name=filename, nzb_folder=folder, issueid=issue_id, comicid=comic_id)
