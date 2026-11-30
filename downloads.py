"""Queue picked results in AirDC++, watch their bundles, and hand finished files to Mylar."""
import logging
import os
import threading
import time

import matcher
import mylar_db
from airdcpp import AirDCError
from mylar_api import MylarApiError

log = logging.getLogger(__name__)
ACTIVE = ("queued", "downloading")


def _comic_files(folder):
    try:
        names = sorted(os.listdir(folder))
    except OSError:
        return []
    return [n for n in names if n.rpartition(".")[2].lower() in matcher.EXTENSIONS
            and os.path.isfile(os.path.join(folder, n))]


class DownloadManager:
    def __init__(self, airdc, mylar_api, runner, staging_dir: str, db_path: str, poll: float = 10):
        self.airdc, self.mylar, self.runner = airdc, mylar_api, runner
        self.staging, self.db, self.poll = staging_dir, db_path, poll
        self.items_by_issue = {}
        self.lock = threading.Lock()

    def _sub(self, issue_id):
        return os.path.join(self.staging, issue_id)

    # --- public ----------------------------------------------------------
    def queue(self, job_id: str, rids: list) -> list:
        out = []
        for rid in rids:
            try:
                inst, res, iss = self.runner.lookup(job_id, rid)
            except KeyError:
                out.append(dict(rid=rid, issue_id=None, ok=False, error="Result not found — search this series again."))
                continue
            iid = iss["issue_id"]
            with self.lock:
                cur = self.items_by_issue.get(iid)
                busy = cur is not None and not cur["filed"] and cur["state"] != "failed"
            if busy:
                out.append(dict(rid=rid, issue_id=iid, ok=False,
                                error="#%s is already queued — one download per issue." % iss["number"]))
                continue
            try:
                os.makedirs(self._sub(iid), exist_ok=True)
                self.airdc.download(inst, res, self._sub(iid) + os.sep)
            except AirDCError as e:
                msg = "Search expired — search this series again." if e.kind == "expired" else str(e)
                out.append(dict(rid=rid, issue_id=iid, ok=False, error=msg))
                continue
            except OSError as e:
                out.append(dict(rid=rid, issue_id=iid, ok=False, error="Can't create staging folder: %s" % e))
                continue
            with self.lock:
                self.items_by_issue[iid] = dict(issue_id=iid, comic_id=iss["comic_id"], series=iss["series"],
                                                number=iss["number"], name=iss.get("result_name", ""),
                                                state="queued", progress=0.0, error=None, filed=False, mylar_msg=None)
            out.append(dict(rid=rid, issue_id=iid, ok=True, error=None))
        return out

    def items(self) -> list:
        with self.lock:
            return [dict(i) for i in self.items_by_issue.values()]

    def start(self):
        threading.Thread(target=self._loop, daemon=True, name="downloads").start()

    def tick(self):
        try:
            bundles = self.airdc.bundles()
        except AirDCError as e:
            log.info("bundle refresh skipped: %s", e)
            return
        by_folder = {}
        for b in bundles:
            folder = os.path.normcase(os.path.dirname(b.target.rstrip("\\/")))
            by_folder.setdefault(folder, []).append(b)
        with self.lock:
            tracked = list(self.items_by_issue.values())
        for item in tracked:
            if item["filed"]:
                continue
            sub = self._sub(item["issue_id"])
            bs = by_folder.get(os.path.normcase(sub), [])
            if bs:
                b = bs[0]
                with self.lock:
                    item.update(state=b.state, progress=b.progress, error=b.error)
            elif _comic_files(sub):
                with self.lock:
                    item.update(state="finished", progress=1.0)
            if item["state"] == "finished":
                self._file(item)
        self._orphans(by_folder)

    # --- internals -------------------------------------------------------
    def _loop(self):
        while True:
            try:
                self.tick()
            except Exception:
                log.exception("download watcher pass failed")
            time.sleep(self.poll)

    def _file(self, item):
        sub = self._sub(item["issue_id"])
        files = _comic_files(sub)
        if not files:
            return
        try:
            for f in files:
                msg = self.mylar.force_process(sub, f, item["issue_id"], item["comic_id"])
            with self.lock:
                item.update(filed=True, mylar_msg=msg)
        except MylarApiError as e:
            with self.lock:
                if e.unreachable:
                    item["mylar_msg"] = "%s — will retry" % e
                else:
                    item.update(state="failed", error="Mylar refused it: %s" % e, mylar_msg=None)

    def _orphans(self, by_folder):
        try:
            subs = sorted(os.listdir(self.staging))
        except OSError:
            return
        for iid in subs:
            sub = self._sub(iid)
            with self.lock:
                if iid in self.items_by_issue or not os.path.isdir(sub):
                    continue
            if any(b.state in ACTIVE for b in by_folder.get(os.path.normcase(sub), [])):
                continue
            files = _comic_files(sub)
            if not files:
                continue
            try:
                cid = mylar_db.comic_for_issue(self.db, iid)
            except mylar_db.MylarDbError:
                continue
            if cid is None:
                continue
            item = dict(issue_id=iid, comic_id=cid, series="", number="", name=files[0], state="finished",
                        progress=1.0, error=None, filed=False, mylar_msg=None)
            with self.lock:
                self.items_by_issue[iid] = item
            self._file(item)
