"""What a comic archive really is, from its first bytes, and its extension put right to match. Only a rename: the
file's contents (and so its DC++ hash) never change."""
import os

MAGIC = ((b"PK\x03\x04", "zip"), (b"PK\x05\x06", "zip"), (b"Rar!\x1a\x07", "rar"))
EXT = {"zip": ".cbz", "rar": ".cbr"}


def sniff(path: str):
    """"zip", "rar" or None."""
    try:
        with open(path, "rb") as f:
            head = f.read(8)
    except OSError:
        return None
    return next((kind for magic, kind in MAGIC if head.startswith(magic)), None)


def fix_extension(path: str) -> str:
    """Rename a .cbz that is really a RAR to .cbr, and the other way round; returns the path it is at now. A clash
    with an existing file leaves it as it is."""
    stem, ext = os.path.splitext(path)
    want = EXT.get(sniff(path))
    if ext.lower() not in (".cbz", ".cbr") or want is None or ext.lower() == want:
        return path
    target = stem + want
    if os.path.exists(target):
        return path
    os.rename(path, target)
    return target
