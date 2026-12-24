"""Packs: one download holding several issues (a GetComics "#1 - 6" post), split into each wanted issue's staging
folder so the filer files them one by one.

A pack downloads into staging\\pack.<hash>\\ beside a ".pack" manifest naming the issues it was queued for. Once it
is whole, split() unpacks it (filing.unpack: a zip of comics is a container, so each comic's bytes stay the same),
moves the best file for each issue into staging\\<issue id>\\, and sends everything else to the Recycle Bin."""
import hashlib
import json
import os

import filing
import matcher

PACK_MARK = ".pack"
PREFIX = "pack."


def folder_name(source: str, key: str) -> str:
    return PREFIX + hashlib.sha1(("%s:%s" % (source, key)).encode("utf-8")).hexdigest()[:8]


def is_pack(folder: str) -> bool:
    return os.path.basename(folder.rstrip("\\/")).startswith(PREFIX) and os.path.isfile(os.path.join(folder, PACK_MARK))


def write_manifest(folder: str, data: dict):
    tmp = os.path.join(folder, PACK_MARK + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f)
    os.replace(tmp, os.path.join(folder, PACK_MARK))


def read_manifest(folder: str):
    try:
        with open(os.path.join(folder, PACK_MARK), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and isinstance(data.get("issues"), list) else None


def split(folder: str, staging: str, recycle=None, unrar=None, run=None) -> dict:
    """{issue id: file name moved into its staging folder, or None}. Raises filing.FilingError when the pack can't
    be unpacked; the folder is then left as it is."""
    if recycle is None:
        from downloads import recycle  # late: downloads imports this module
    kw = {k: v for k, v in (("unrar", unrar), ("run", run)) if v is not None}
    manifest = read_manifest(folder) or {"issues": []}
    comics = filing.unpack(folder, recycle=recycle, **kw)
    free = {os.path.basename(p): p for p in comics}
    out = {}
    for iss in manifest["issues"]:
        iid = iss["issue_id"]
        scored = [(matcher.judge(matcher.as_comic(n), iss, 0, 0)[0], n) for n in free]
        scored = [(s, n) for s, n in scored if s is not None]
        if not scored:
            out[iid] = None
            continue
        best = max(scored)[1]
        target = os.path.join(staging, iid)
        os.makedirs(target, exist_ok=True)
        if filing.staged(target):
            out[iid] = None  # its folder already holds a download: never mix two
            continue
        os.replace(free.pop(best), os.path.join(target, best))
        out[iid] = best
    for name in sorted(os.listdir(folder)):
        if name != PACK_MARK:
            recycle(os.path.join(folder, name))
    os.remove(os.path.join(folder, PACK_MARK))
    os.rmdir(folder)
    return out
