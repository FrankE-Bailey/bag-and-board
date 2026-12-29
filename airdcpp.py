"""AirDC++ Web API client (search, download, queue)."""
import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass

import activity
import agent
from sources import SourceError


class AirDCError(SourceError):
    def __init__(self, kind: str, message: str = ""):
        super().__init__(kind, message)  # kind: unreachable | login_failed | expired | api


@dataclass
class Result:
    id: str
    name: str
    size: int
    tth: str
    sources: int
    free_slots: int
    path: str = ""  # where the (first) user shares it: "/Marvel/Avengers/West Coast Avengers (1985-1993)/x.cbr"
    user: dict | None = None  # that user: {cid, hub_url, nicks}


def _user(u) -> dict | None:
    return {"cid": u.get("cid"), "hub_url": u.get("hub_url"), "nicks": u.get("nicks") or ""} if u and u.get("cid") else None


@dataclass
class Bundle:
    id: int
    name: str
    target: str
    state: str  # queued | downloading | finished | failed
    progress: float
    error: str | None


def _bundle_state(b: dict) -> str:
    sid = str((b.get("status") or {}).get("id", "")).lower()
    if sid in ("completed", "shared"):
        return "finished"
    if "fail" in sid or "error" in sid or (b.get("status") or {}).get("failed"):
        return "failed"
    return "downloading" if (b.get("downloaded_bytes") or 0) > 0 else "queued"


class AirDC:
    def __init__(self, url: str, user: str, password: str, timeout: float = 15, feed=None, folders=("", "")):
        """folders: (the staging folder here, the same folder as AirDC++ knows it), when AirDC++ runs on another
        computer or in a container and calls it something else."""
        self.here, self.there = (f.rstrip("\\/") for f in folders)
        self.base = url.rstrip("/") + "/api/v1"
        self.feed = feed or activity.FEED
        self.user, self.password, self.timeout = user, password, timeout
        self.token = None
        self._lock = threading.Lock()

    def _to_airdc(self, path: str) -> str:
        """A path under staging, as AirDC++ knows it."""
        rest = path[len(self.here):]
        if not self.there or not self.here or not path.startswith(self.here) or rest[:1] not in ("", "/", "\\"):
            return path
        sep = "\\" if "\\" in self.there or self.there[1:2] == ":" else "/"
        return self.there + re.sub(r"[\\/]", lambda m: sep, rest)

    def _from_airdc(self, path: str) -> str:
        """AirDC++'s own path for something under staging, as it is here."""
        rest = path[len(self.there):]
        if not self.there or not self.here or path[:len(self.there)].lower() != self.there.lower() \
                or rest[:1] not in ("", "/", "\\"):
            return path
        return self.here + re.sub(r"[\\/]", lambda m: os.sep, rest)

    # --- transport -------------------------------------------------------
    def _raw(self, method, path, body=None, auth=True):
        t0 = time.monotonic()
        poll = method == "GET" and (path == "/hubs" or path.startswith("/queue/bundles"))
        try:
            st, out = self._send(method, path, body, auth)
        except AirDCError as e:
            self.feed.add("airdc", "%s %s → unreachable" % (method, path), [str(e)], poll=poll, level="error")
            raise
        self._log(method, path, body, st, out, time.monotonic() - t0, poll)
        return st, out

    def _log(self, method, path, body, st, out, secs, poll):
        if path == "/sessions/authorize":
            summary, detail = ("logged in" if st == 200 else "login refused"), []
        else:
            summary = activity.brief(out)
            detail = (["request:"] + activity.pretty(body) + ["response:"] if body is not None else []) + activity.pretty(out)
        self.feed.add("airdc", "%s %s → %s · %d ms · %s" % (method, path, st, secs * 1000, summary), detail,
                      poll=poll, level="error" if st >= 400 else "info")

    def _send(self, method, path, body, auth):
        data = json.dumps(body).encode() if body is not None else None
        req = agent.request(self.base + path, data=data, method=method)
        req.add_header("Content-Type", "application/json")
        if auth and self.token:
            req.add_header("Authorization", self.token)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                txt = r.read().decode("utf-8", "replace")
                return r.status, (json.loads(txt) if txt.strip() else None)
        except urllib.error.HTTPError as e:
            txt = e.read().decode("utf-8", "replace")
            try:
                msg = (json.loads(txt) or {}).get("message", txt)
            except ValueError:
                msg = txt
            return e.code, {"message": msg}
        except (urllib.error.URLError, OSError) as e:
            raise AirDCError("unreachable", "AirDC++ isn't reachable: %s" % getattr(e, "reason", e)) from e

    def _login(self):
        st, body = self._raw("POST", "/sessions/authorize",
                             {"username": self.user, "password": self.password}, auth=False)
        if st != 200 or not body or "auth_token" not in body:
            raise AirDCError("login_failed", "AirDC++ login failed (check config.ini)")
        self.token = body["auth_token"]

    def _call(self, method, path, body=None):
        with self._lock:
            if not self.token:
                self._login()
        st, out = self._raw(method, path, body)
        if st == 401:
            with self._lock:
                self._login()
            st, out = self._raw(method, path, body)
        if st == 404 and re.match(r"/search/\d+", path):
            raise AirDCError("expired", "Search expired")
        if st >= 400:
            raise AirDCError("api", "AirDC++ %s %s: %s" % (method, path, (out or {}).get("message", st)))
        return out

    # --- API -------------------------------------------------------------
    def status(self) -> str:
        try:
            hubs = self._call("GET", "/hubs") or []
        except AirDCError as e:
            return e.kind if e.kind in ("unreachable", "login_failed") else "unreachable"
        ok = any((h.get("connect_state") or {}).get("id") == "connected" for h in hubs)
        return "ok" if ok else "no_hubs"

    def create_instance(self, expiry_min: int = 120) -> int:
        return int(self._call("POST", "/search", {"expiration": expiry_min})["id"])

    def delete_instance(self, instance_id: int) -> None:
        try:
            self._call("DELETE", "/search/%d" % instance_id)
        except AirDCError as e:
            if e.kind != "expired":
                raise

    def hub_search(self, instance_id: int, pattern: str, extensions: list) -> float:
        out = self._call("POST", "/search/%d/hub_search" % instance_id,
                         {"query": {"pattern": pattern, "extensions": list(extensions), "file_type": "any"}})
        return float((out or {}).get("queue_time") or 0) / 1000.0

    def results(self, instance_id: int, count: int = 200) -> list:
        out = []
        for r in self._call("GET", "/search/%d/results/0/%d" % (instance_id, count)) or []:
            if (r.get("type") or {}).get("id") != "file":
                continue
            out.append(Result(id=str(r["id"]), name=str(r.get("name", "")), size=int(r.get("size") or 0),
                              tth=str(r.get("tth") or ""), sources=int((r.get("users") or {}).get("count") or 0),
                              free_slots=int((r.get("slots") or {}).get("free") or 0), path=str(r.get("path") or ""),
                              user=_user((r.get("users") or {}).get("user"))))
        return out

    # --- one folder of a user's filelist (a partial list: just that folder, a few seconds) ---
    def open_list(self, user: dict, directory: str) -> tuple:
        """(session id, previous folder): previous is None when this opened the list, else the folder the
        already-open list was showing, which this moved to directory (put it back with list_go)."""
        try:
            out = self._call("POST", "/filelists", {"user": {"cid": user["cid"], "hub_url": user["hub_url"]},
                                                    "directory": directory})
            return str(out["id"]), None
        except AirDCError as e:
            if "open already" not in str(e):
                raise
        sid = user["cid"]  # an open list's session is its user
        was = ((self._call("GET", "/filelists/%s" % sid) or {}).get("location") or {}).get("path") or "/"
        self.list_go(sid, directory)
        return sid, was

    def list_go(self, sid: str, directory: str) -> None:
        self._call("POST", "/filelists/%s/directory" % sid, {"list_path": directory})

    def list_ready(self, sid: str, directory: str) -> bool:
        """The list has loaded and shows all of directory."""
        st = self._call("GET", "/filelists/%s" % sid) or {}
        loc = st.get("location") or {}
        return (st.get("state") or {}).get("id") == "loaded" and loc.get("path") == directory and bool(loc.get("complete"))

    def list_items(self, sid: str, count: int = 1000) -> list:
        """The files of the folder the list was opened at, as Results with no search id."""
        out = self._call("GET", "/filelists/%s/items/0/%d" % (sid, count)) or {}
        items = out.get("items", []) if isinstance(out, dict) else out
        return [Result(id=str(i.get("tth") or i.get("id")), name=str(i.get("name", "")), size=int(i.get("size") or 0),
                       tth=str(i.get("tth") or ""), sources=1, free_slots=0, path=str(i.get("path") or ""))
                for i in items if (i.get("type") or {}).get("id") == "file"]

    def close_list(self, sid: str) -> None:
        try:
            self._call("DELETE", "/filelists/%s" % sid)
        except AirDCError as e:
            if e.kind != "expired":
                raise

    def download_from(self, user: dict, tth: str, size: int, name: str, target_dir: str) -> None:
        """Queue one file from one user by its TTH (a file seen in their filelist, not in search results)."""
        self._call("POST", "/queue/bundles/file", {
            "target_name": name, "target_directory": self._to_airdc(target_dir), "size": int(size), "tth": tth, "priority": 3,
            "user": {"cid": user["cid"], "hub_url": user["hub_url"]}})

    def download(self, instance_id: int, result_id: str, target_dir: str) -> None:
        self._call("POST", "/search/%d/results/%s/download" % (instance_id, result_id),
                   {"target_directory": self._to_airdc(target_dir), "priority": 3})

    def forget(self, folder: str) -> None:
        """Remove from the queue every bundle downloading into folder (a failed or stalled download)."""
        want = os.path.normcase(os.path.normpath(folder))
        for b in self.bundles():
            if os.path.normcase(os.path.normpath(os.path.dirname(b.target.rstrip("\\/")))) == want:
                self._call("POST", "/queue/bundles/%s/remove" % b.id, {"remove_finished": False})

    def bundles(self) -> list:
        out = []
        for b in self._call("GET", "/queue/bundles/0/500") or []:
            size = b.get("size") or 0
            st = _bundle_state(b)
            out.append(Bundle(id=b.get("id"), name=str(b.get("name", "")), target=self._from_airdc(str(b.get("target", ""))),
                              state=st, progress=(b.get("downloaded_bytes") or 0) / size if size else 0.0,
                              error=(b.get("status") or {}).get("str") if st == "failed" else None))
        return out
