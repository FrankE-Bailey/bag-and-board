"""Soulseek as a source: comics other people share, straight from their computers (slsk_client does the talking).

The same file from several users is one result: the best placed is asked first, and the others when that one doesn't
come through."""
import hashlib

from easynews import safe_name
from sources import Batch, Hit, SourceError

PEERS = 10  # users kept for one file


def query(pattern: str) -> str:
    """A search as Soulseek takes it: words alone. A word starting with "-" would leave results out."""
    words = (t.strip("".join(c for c in t if not c.isalnum())) for t in pattern.split())
    return " ".join(t for t in words if t)


class SoulseekSource:
    name = "soulseek"

    def __init__(self, client, auto=False):
        self.client, self.auto_ok = client, bool(auto)  # auto_ok: whether automatic search may use it

    def search(self, pattern, limit, cancelled):
        q = query(pattern)
        if not q:
            return Batch(None, [])
        found = self.client.search(q, limit, cancelled)
        if found is None:
            return None
        hits = []
        for name, size, peers in found:
            key = hashlib.sha1(("%s|%d" % (name.lower(), size)).encode("utf-8", "replace")).hexdigest()
            hits.append(Hit("soulseek", key, safe_name(name), size, sources=len(peers), free_slots=sum(1 for p in peers if p[2]),
                            key=key, mirrors=tuple((p[0], p[1]) for p in peers[:PEERS])))
        return Batch(None, hits)

    def download(self, hit, target_dir):
        if not hit.mirrors:
            raise SourceError("expired")
        self.client.download(target_dir.rstrip("\\/"), hit.name, hit.size, list(hit.mirrors))

    def forget(self, folder):
        self.client.forget(folder.rstrip("\\/"))

    def progress(self):
        return self.client.progress()

    def busy(self):
        return self.client.busy()

    def release(self, handle):
        pass

    def status(self):
        return self.client.status()

    def info(self):
        return self.client.info()

    def unblock(self, name):
        return self.client.unblock(name)

    def wake(self):
        self.client.wake()

    def switch(self, on):
        self.client.want(on)
