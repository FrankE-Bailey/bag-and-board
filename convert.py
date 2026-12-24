"""CBR → CBZ (spec 2b): what a file really is, its name put right, and a verified, uncompressed CBZ made from a
RAR. Nothing here deletes or moves the source: the filer and the library tools decide what happens to it."""
import os
import shutil
import subprocess
import tempfile
import zipfile

import library

MAGIC = ((b"PK\x03\x04", "zip"), (b"PK\x05\x06", "zip"), (b"Rar!\x1a\x07", "rar"))
EXT = {"zip": ".cbz", "rar": ".cbr"}
TIMEOUT = 600  # seconds for unrar to unpack one whole comic


class ConvertError(Exception):
    pass


def sniff(path: str):
    """"zip", "rar" or None, from the file's first bytes."""
    try:
        with open(path, "rb") as f:
            head = f.read(8)
    except OSError:
        return None
    return next((kind for magic, kind in MAGIC if head.startswith(magic)), None)


def fix_extension(path: str) -> str:
    """Rename a .cbz that is really a RAR to .cbr, and the other way round; returns the path it is at now. A
    clash with an existing file leaves it as it is."""
    stem, ext = os.path.splitext(path)
    want = EXT.get(sniff(path))
    if ext.lower() not in (".cbz", ".cbr") or want is None or ext.lower() == want:
        return path
    target = stem + want
    if os.path.exists(target):
        return path
    os.rename(path, target)
    return target


def _run(run, args, timeout=TIMEOUT):
    return run(args, capture_output=True, timeout=timeout, stdin=subprocess.DEVNULL,
               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def _listing(run, unrar, path) -> list:
    r = _run(run, [unrar, "lb", "-p-", path], timeout=60)  # never waits for a password
    if r.returncode != 0:
        raise ConvertError("unrar couldn't list it (it said %d)" % r.returncode)
    out = r.stdout.decode("utf-8", "replace") if isinstance(r.stdout, bytes) else (r.stdout or "")
    return [line.strip().replace("\\", "/") for line in out.splitlines() if line.strip()]


def to_cbz(path: str, workdir: str, unrar=library.UNRAR, run=subprocess.run) -> str:
    """Make <stem>.cbz beside path from the RAR at path; returns its path. The source is left untouched; on any
    failure nothing new is left behind and ConvertError says why."""
    name = os.path.basename(path)
    stem = os.path.splitext(path)[0]
    target, partial = stem + ".cbz", stem + ".cbz.partial"
    if os.path.exists(target):
        raise ConvertError("%s already exists" % os.path.basename(target))
    if not unrar:
        raise ConvertError("unrar isn't installed")
    tmp = tempfile.mkdtemp(prefix="cbr-", dir=workdir)
    try:
        try:
            order = _listing(run, unrar, path)
            r = _run(run, [unrar, "x", "-p-", "-inul", "-y", path, tmp + os.sep])
        except (OSError, subprocess.SubprocessError) as e:
            raise ConvertError("unrar couldn't be run: %s" % e) from None
        if r.returncode != 0:
            raise ConvertError("unrar couldn't unpack %s (it said %d)" % (name, r.returncode))
        found = []
        for base, dirs, files in os.walk(tmp):
            for f in files:
                found.append(os.path.relpath(os.path.join(base, f), tmp).replace(os.sep, "/"))
        if not any(library.IMAGE.search(f) for f in found):
            raise ConvertError("%s holds no pages" % name)
        rank = {n: i for i, n in enumerate(order)}
        found.sort(key=lambda f: (rank.get(f, len(rank)), f))
        try:
            with zipfile.ZipFile(partial, "w", zipfile.ZIP_STORED) as z:
                for f in found:
                    z.write(os.path.join(tmp, *f.split("/")), f)
            with zipfile.ZipFile(partial) as z:
                if z.testzip() is not None or len(z.namelist()) != len(found):
                    raise ConvertError("the new CBZ didn't check out")
            os.replace(partial, target)
        except (OSError, zipfile.BadZipFile) as e:
            raise ConvertError("couldn't write the CBZ: %s" % e) from None
        return target
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        if os.path.exists(partial):
            try:
                os.remove(partial)
            except OSError:
                pass
