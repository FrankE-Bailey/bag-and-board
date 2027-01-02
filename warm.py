"""The biggest counts made ready before they're asked for: at start-up, and again once a change has settled, so the
library page doesn't have to wait for them."""
import logging
import threading
import time

log = logging.getLogger("mylar-airdcpp")

EVERY = 5   # seconds between looks at whether anything changed
QUIET = 15  # seconds without a change before the counts are made again


class Warm:
    def __init__(self, version, jobs, quiet=QUIET, clock=time.monotonic):
        """version(): a number that moves with every change; jobs: what to work out, each remembered by itself."""
        self.version, self.jobs, self.quiet, self.clock = version, list(jobs), quiet, clock
        self._made = self._seen = None  # the version the counts were made for, and the last one seen
        self._since = 0.0

    def look(self):
        now = self.version()
        if now != self._seen:
            self._seen, self._since = now, self.clock()
        if now == self._made or (self._made is not None and self.clock() - self._since < self.quiet):
            return
        self._made = now
        for job in self.jobs:
            try:
                job()
            except Exception as e:  # noqa: BLE001 - whoever asks for it will be told
                log.warning("counting ahead failed: %s", e)

    def start(self):
        def loop():
            while True:
                try:
                    self.look()
                except Exception:  # noqa: BLE001 - the next look tries again
                    log.exception("counting ahead failed")
                time.sleep(EVERY)
        threading.Thread(target=loop, daemon=True, name="warm").start()
