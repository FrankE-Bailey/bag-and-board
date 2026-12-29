"""Add a cover: a picture the person found (pasted, dropped, or by its address) saved as one of an issue's variant
covers: a new one-page .cbz in the series' Variants folder, named like the others. Nothing already there is changed."""
import ipaddress
import os
import shutil
import socket
import urllib.parse
import urllib.request

import agent
import covers
import library
from extracovers import SPARE, cover_label

MAX_BYTES = 30 << 20
MIN_HEIGHT = 700  # the smallest variants release groups put out are about this tall
TIMEOUT = 30
TYPES = ("jpg", "png", "webp")


def _addresses(host):
    return [a[4][0] for a in socket.getaddrinfo(host, None)]


def _there(folder):
    """The folder, or the nearest one above it that exists."""
    while not os.path.isdir(folder) and os.path.dirname(folder) != folder:
        folder = os.path.dirname(folder)
    return folder


class Redirects(urllib.request.HTTPRedirectHandler):
    """Every address a picture is redirected to is checked like the first."""

    def __init__(self, check):
        self.check = check

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        self.check(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class AddCover:
    def __init__(self, filer, opener=None, resolve=_addresses, free=lambda folder: shutil.disk_usage(folder).free):
        self.filer, self.resolve, self.free = filer, resolve, free
        self.opener = opener or urllib.request.build_opener(Redirects(self._check)).open

    def _check(self, url) -> str:
        """The address if it's a page on the open web: never this computer or another on the home network."""
        bad = ValueError("That isn't the address of a picture on the web")
        try:
            u = urllib.parse.urlsplit(url.strip() if isinstance(url, str) else "")
            if u.scheme not in ("http", "https") or not u.hostname or u.username or u.password or u.port not in (None, 80, 443):
                raise bad
            found = [ipaddress.ip_address(a.split("%")[0]) for a in self.resolve(u.hostname)]
        except OSError:
            raise ValueError("That site can't be found") from None
        except ValueError:
            raise bad from None
        if not found or not all((getattr(a, "ipv4_mapped", None) or a).is_global for a in found):
            raise bad
        return u.geturl()

    def fetch(self, url) -> tuple:
        """(a picture's bytes, its extension) from its address. ValueError says why not."""
        url = self._check(url)
        try:
            with self.opener(agent.request(url, headers={"Accept": "image/jpeg,image/png,image/webp"}), timeout=TIMEOUT) as r:
                data = r.read(MAX_BYTES + 1)
        except OSError:
            raise ValueError("That site didn't give the picture. Save it and drop the file here instead") from None
        return data, self._kind(data)

    @staticmethod
    def _kind(data) -> str:
        if len(data) > MAX_BYTES:
            raise ValueError("That picture is too big (over %d MB)" % (MAX_BYTES >> 20))
        ext = covers.image_ext(data)
        if ext not in TYPES:
            raise ValueError("That isn't a JPEG, PNG or WebP picture: use the picture's own address, not its page's")
        return ext

    def save(self, comic_id, issue_id, annual, name, data) -> dict:
        """{saved, skipped: [why], failed, batch, name: the file's}. ValueError says why not."""
        ext = self._kind(data)
        size = library._size(data)
        if not size or size[1] < MIN_HEIGHT:
            raise ValueError("That picture is too small for a cover: it should be at least %d tall" % MIN_HEIGHT)
        label = cover_label(name) if isinstance(name, str) else None
        if label is None:
            raise ValueError("Say which cover it is, like \"Cover B Audrey Mok\"")
        row = dict(comic_id=comic_id, issue_id=issue_id, annual=bool(annual), kind="digital", path=None)
        return self.filer.save_covers(row, [dict(data=data, ext="." + ext, height=size[1], label=label)],
                                      room=lambda folder: self.free(_there(folder)) >= len(data) + SPARE)
