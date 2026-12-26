"""In-memory feed of what the backend is doing, for the page's Activity pane."""
import collections
import json
import logging
import re
import threading
import time

log = logging.getLogger("activity")
_SECRET_KEY = re.compile(r"token|password|passwd|apikey|api_key|secret", re.I)


def redact(value):
    """Copy of a JSON-like value with anything secret-looking replaced."""
    if isinstance(value, dict):
        return {k: ("•••" if _SECRET_KEY.search(str(k)) else redact(v)) for k, v in value.items()}
    if isinstance(value, list):
        return [redact(v) for v in value]
    return value


def brief(value, limit=160) -> str:
    """One-line summary of a response body."""
    if value is None:
        return "empty"
    if isinstance(value, list):
        return "%d item%s" % (len(value), "" if len(value) == 1 else "s")
    txt = value if isinstance(value, str) else json.dumps(redact(value), ensure_ascii=False)
    txt = " ".join(txt.split())
    return txt if len(txt) <= limit else txt[: limit - 1] + "…"


def pretty(value, limit=3000) -> list:
    """Detail lines for a request or response body (secrets redacted, size capped)."""
    if value is None:
        return []
    txt = value if isinstance(value, str) else json.dumps(redact(value), ensure_ascii=False, indent=1)
    if len(txt) > limit:
        txt = txt[:limit] + "\n… (%d more characters)" % (len(txt) - limit)
    return txt.splitlines()


class Activity:
    def __init__(self, maxlen: int = 600):
        self._items = collections.deque(maxlen=maxlen)
        self._seq = 0
        self._lock = threading.Lock()
        self._listeners = []

    def listen(self, fn):
        """fn(entry) after each entry is added (notifications); a listener that fails is ignored."""
        self._listeners.append(fn)

    def add(self, src: str, msg: str, detail=None, poll: bool = False, level: str = "info", event=None) -> int:
        """event names what happened for notifications: filed, failed, new_issues, backup_failed,
        source_down:<source> or source_up:<source>."""
        with self._lock:
            self._seq += 1
            entry = dict(seq=self._seq, t=time.time(), src=src, msg=msg, detail=list(detail or []), poll=poll,
                         level=level, event=event)
            self._items.append(entry)
            seq = self._seq
        for fn in list(self._listeners):
            try:
                fn(dict(entry, detail=list(entry["detail"])))
            except Exception:  # noqa: BLE001 - a notification problem never stops the app saying things
                log.exception("activity listener failed")
        # the pane only keeps the last few hundred entries (mostly polling): keep everything else in the log file
        if not poll:
            if level == "error":
                log.error("[%s] %s%s", src, msg, "".join("\n    " + d for d in (detail or [])[:40]))
            else:
                log.info("[%s] %s", src, msg)
        return seq

    def since(self, after: int = 0) -> list:
        with self._lock:
            return [dict(e, detail=list(e["detail"])) for e in self._items if e["seq"] > after]


FEED = Activity()
