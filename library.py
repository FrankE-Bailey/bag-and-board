"""Page measuring for the library index: whether a comic is a scan or digital, judged by the size of its pages.

DC and Marvel digital pages are about 1988 x 3056; the scans in the library are about 950 x 1450. The second page
of each file is measured (a cover can be any size), and the result is cached by path, size and modification time,
so later passes only open files that changed (library_index.py keeps the results).

Reading one page cheaply: a .cbz's zip directory says where each page is. For a .cbr this module reads the RAR
headers itself (RAR4 and RAR5): a page stored without compression is read straight off the disk, and a compressed
one is cut out into a tiny one-page archive (its own header bytes, so the checksums still hold) and unpacked from
there: unrar reads through the whole archive it's given, so handing it a 100 MB comic for one page costs seconds.
A "solid" archive can't be cut up (each page depends on the ones before it), so unrar gets all of it; taking the
second page rather than one from the middle keeps that cheap too."""
import logging
import os
import re
import shutil
import struct
import subprocess
import threading
import zipfile

import pdf

log = logging.getLogger(__name__)
DIGITAL_HEIGHT = 2000  # pages at least this tall count as digital
IMAGE = re.compile(r"\.(jpe?g|png|webp|gif|bmp)$", re.I)
UNRAR_TIMEOUT = 60  # seconds for one page out of a RAR
UNRAR = next((p for p in (shutil.which("unrar"), r"D:\Programs\WinRAR\unrar.exe", r"C:\Program Files\WinRAR\UnRAR.exe",
                          "/opt/homebrew/bin/unrar", "/usr/local/bin/unrar")
              if p and os.path.isfile(p)), None)
HEAD = 1 << 16  # bytes of a page read to find its size
SLICE = 1 << 19  # compressed bytes of a page copied into the one-page archive: plenty to unpack its first 64 KB


def is_scan(height) -> bool:
    return height is not None and height < DIGITAL_HEIGHT


def _size(b: bytes):
    """(width, height) from the start of a JPEG, PNG or WebP file, else None."""
    if b[:8] == b"\x89PNG\r\n\x1a\n" and len(b) >= 24:
        return struct.unpack(">II", b[16:24])
    if b[:4] == b"RIFF" and b[8:12] == b"WEBP" and len(b) >= 30:
        kind = b[12:16]
        if kind == b"VP8X":
            return (int.from_bytes(b[24:27], "little") + 1, int.from_bytes(b[27:30], "little") + 1)
        if kind == b"VP8 ":
            w, h = struct.unpack("<HH", b[26:30])
            return (w & 0x3FFF, h & 0x3FFF)
        if kind == b"VP8L":
            v = int.from_bytes(b[21:25], "little")
            return ((v & 0x3FFF) + 1, ((v >> 14) & 0x3FFF) + 1)
        return None
    if b[:2] != b"\xff\xd8":
        return None
    i = 2
    while i + 9 < len(b):
        if b[i] != 0xFF:
            i += 1
            continue
        m = b[i + 1]
        if m == 0xFF:
            i += 1
            continue
        if m in (0x01, 0xD8) or 0xD0 <= m <= 0xD7:  # markers without a length
            i += 2
            continue
        if m in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
            h, w = struct.unpack(">HH", b[i + 5:i + 9])
            return (w, h)
        i += 2 + struct.unpack(">H", b[i + 2:i + 4])[0]
    return None


def _pick(pages, idx=1):
    """The page to measure: the second (idx 1), so the cover, often a different size, is skipped; a one-page file
    gives its only page. idx 2 is the third page, or None."""
    if idx == 1 and len(pages) == 1:
        return pages[0]
    return pages[idx] if len(pages) > idx else None


def _middle(names, idx=1):
    return _pick(sorted(n for n in names if IMAGE.search(n) and not n.endswith("/")), idx)


RAR4_SIG, RAR5_SIG = b"Rar!\x1a\x07\x00", b"Rar!\x1a\x07\x01\x00"
MAX_BLOCKS = 20000


def _vint(b, i):
    v = shift = 0
    while True:
        if i >= len(b) or shift > 63:
            raise ValueError("bad RAR5 number")
        c = b[i]
        i += 1
        v |= (c & 0x7F) << shift
        shift += 7
        if not c & 0x80:
            return v, i


def _rar4(f):
    """RAR4 files as (name, header offset, data offset, packed size, stored, encrypted), header to header."""
    pos = len(RAR4_SIG)
    for _ in range(MAX_BLOCKS):
        f.seek(pos)
        h = f.read(7)
        if len(h) < 7:
            return
        _, typ, flags, size = struct.unpack("<HBHH", h)
        if size < 7:
            raise ValueError("bad RAR4 header")
        if typ == 0x73 and flags & 0x80:
            raise ValueError("encrypted RAR headers")
        add = 0
        if typ == 0x74:
            rest = f.read(size - 7)
            pack, _, _, _, _, _, method, nsize, _ = struct.unpack("<IIBIIBBHI", rest[:25])
            i = 25
            if flags & 0x100:  # files over 4 GB
                pack |= struct.unpack("<I", rest[25:29])[0] << 32
                i = 33
            name = rest[i:i + nsize]
            if flags & 0x200 and b"\0" in name:  # an ASCII name, then the Unicode one encoded
                name = name.split(b"\0")[0]
            yield (name.decode("utf-8", "replace").replace("\\", "/"), pos, pos + size, pack, method == 0x30,
                   bool(flags & 0x04))
            add = pack
        elif flags & 0x8000:
            add = struct.unpack("<I", f.read(4))[0]
        if typ == 0x7B:  # end of archive
            return
        pos += size + add


def pages_all_there(path) -> bool:
    """Whether a clipped RAR4 archive lost nothing but what comes after its files: the recovery record, which WinRAR
    writes last, or a scrap too short to be another file. False when that can't be told."""
    try:
        with open(path, "rb") as f:
            if f.read(7) != RAR4_SIG:
                return False
            end = f.seek(0, os.SEEK_END)
            pos, files = len(RAR4_SIG), 0
            for _ in range(MAX_BLOCKS):
                f.seek(pos)
                h = f.read(34)
                if end - pos < 32:  # a file's own header is longer; this one may be the start of it
                    return bool(files) and len(h) > 2 and h[2] != 0x74
                _, typ, flags, size = struct.unpack("<HBHH", h[:7])
                if files and (typ == 0x78 or typ == 0x7A and h[32:34] == b"RR"):
                    return True
                if size < 7 or not 0x72 <= typ <= 0x7B:
                    return False
                files += typ == 0x74
                pos += size
                if flags & 0x8000:
                    pos += struct.unpack("<I", h[7:11])[0]
                if typ == 0x74 and flags & 0x100:  # files over 4 GB
                    return False
    except (OSError, struct.error):
        pass
    return False


def _rar5(f):
    pos = len(RAR5_SIG)
    for _ in range(MAX_BLOCKS):
        f.seek(pos)
        b = f.read(16)
        if len(b) < 6:
            return
        hs, i = _vint(b, 4)
        start = pos + i
        f.seek(start)
        hdr = f.read(hs)
        if len(hdr) < hs:
            return
        typ, j = _vint(hdr, 0)
        hflags, j = _vint(hdr, j)
        extra = data = 0
        if hflags & 1:
            extra, j = _vint(hdr, j)
        if hflags & 2:
            data, j = _vint(hdr, j)
        if typ == 4:
            raise ValueError("encrypted RAR headers")
        if typ == 2:
            fflags, j = _vint(hdr, j)
            _, j = _vint(hdr, j)  # unpacked size
            _, j = _vint(hdr, j)  # attributes
            j += 4 * bool(fflags & 2) + 4 * bool(fflags & 4)  # mtime, CRC
            comp, j = _vint(hdr, j)
            _, j = _vint(hdr, j)  # host OS
            nlen, j = _vint(hdr, j)
            name = hdr[j:j + nlen].decode("utf-8", "replace")
            enc = False
            k = hs - extra
            while extra and k < hs:  # extra records: an encryption record is type 1
                rsize, k2 = _vint(hdr, k)
                rtype, _ = _vint(hdr, k2)
                enc = enc or rtype == 1
                k = k2 + rsize
            if not fflags & 1:  # not a folder
                yield name.replace("\\", "/"), pos, start + hs, data, (comp >> 7) & 7 == 0, enc
        if typ == 5:
            return
        pos = start + hs + data


def _rar_main(f, sig):
    """The archive's main header, as raw bytes, and whether the archive is solid."""
    if sig == RAR4_SIG:
        f.seek(len(sig))
        _, typ, flags, size = struct.unpack("<HBHH", f.read(7))
        if typ != 0x73 or size < 7:
            raise ValueError("no RAR4 main header")
        if flags & 0x80:
            raise ValueError("encrypted RAR headers")
        f.seek(len(sig))
        return f.read(size), bool(flags & 0x08)
    pos = len(sig)
    f.seek(pos)
    b = f.read(16)
    hs, i = _vint(b, 4)
    f.seek(pos)
    raw = f.read(i + hs)
    hdr = raw[i:]
    typ, j = _vint(hdr, 0)
    if typ != 1:
        raise ValueError("encrypted RAR headers" if typ == 4 else "no RAR5 main header")
    hflags, j = _vint(hdr, j)
    if hflags & 1:
        _, j = _vint(hdr, j)
    if hflags & 2:
        _, j = _vint(hdr, j)
    archive_flags, _ = _vint(hdr, j)
    return raw, bool(archive_flags & 4)


def _rar_head(path, unrar_page, unrar_slice, idx=1):
    """The start of the second page of a RAR archive, or [] if it has no pages.
    Raises ValueError (or struct.error) for an archive this reader doesn't understand."""
    with open(path, "rb") as f:
        sig = f.read(8)
        sig = RAR4_SIG if sig[:7] == RAR4_SIG else RAR5_SIG if sig == RAR5_SIG else None
        if sig is None:
            raise ValueError("not a RAR archive")
        main, solid = _rar_main(f, sig)
        pages = []
        for entry in (_rar4 if sig == RAR4_SIG else _rar5)(f):
            if IMAGE.search(entry[0]):
                pages.append(entry)
                if len(pages) > idx:
                    break
        page = _pick(pages, idx)
        if page is None:
            return []
        name, hstart, offset, size, stored, encrypted = page
        if stored and not encrypted:
            f.seek(offset)
            return [f.read(min(HEAD, size))]
        if not solid and not encrypted:
            f.seek(hstart)
            header = f.read(offset - hstart)
            f.seek(offset)
            return [unrar_slice(sig + main + header + f.read(min(SLICE, size)))]
    return [unrar_page(path, name)]


def _unrar_slice(archive: bytes):
    """Unpack the one page of a cut-out archive: the first 64 KB, or b"" if unrar can't."""
    import tempfile
    fd, tmp = tempfile.mkstemp(suffix=".rar", prefix="page-")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(archive)
        return _unrar_page(tmp, "*")
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass


def _unrar_page(path, name):
    """The first 64 KB of one file in a RAR archive, from unrar (stopped as soon as they're out)."""
    if not UNRAR:
        return b""
    try:
        p = subprocess.Popen([UNRAR, "p", "-inul", path, name], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        try:
            return p.stdout.read(HEAD)
        finally:
            p.kill()
            p.wait()
    except (OSError, subprocess.SubprocessError):
        return b""


def _rar_pages(path):
    """Fallback for archives the header reader doesn't understand: unrar lists them, then reads the page."""
    if not UNRAR:
        return []
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        names = subprocess.run([UNRAR, "lb", path], capture_output=True, timeout=60, creationflags=flags)
        page = _middle(names.stdout.decode("utf-8", "replace").splitlines())
        if not page:
            return []
        p = subprocess.Popen([UNRAR, "p", "-inul", path, page], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                             creationflags=flags)
        try:
            data = p.stdout.read(HEAD)
        finally:
            p.kill()
            p.wait()
        return [data]
    except (OSError, subprocess.SubprocessError):
        return []


MAX_COVER = 20 << 20  # a first page bigger than this isn't served as a cover


def _first(names):
    pages = sorted((n for n in names if IMAGE.search(n) and not n.endswith("/")), key=str.lower)
    return pages[0] if pages else None


def _unrar_whole(path, name):
    """One file of a RAR archive, whole (up to MAX_COVER), from unrar, or b"". An unrar still running after
    UNRAR_TIMEOUT seconds is killed, so a stuck one can't hold a server thread (and its cover's lock) for good."""
    if not UNRAR:
        return b""
    try:
        p = subprocess.Popen([UNRAR, "p", "-inul", "-p-", path, name], stdin=subprocess.DEVNULL,
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        timer = threading.Timer(UNRAR_TIMEOUT, p.kill)
        timer.start()
        try:
            data = p.stdout.read(MAX_COVER)
            return data if timer.is_alive() else b""  # killed midway: whatever came is a partial page
        finally:
            timer.cancel()
            p.kill()
            p.wait()
    except (OSError, subprocess.SubprocessError):
        return b""


def _unrar_names(path):
    if not UNRAR:
        return []
    try:
        r = subprocess.run([UNRAR, "lb", path], capture_output=True, timeout=60,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return r.stdout.decode("utf-8", "replace").splitlines()
    except (OSError, subprocess.SubprocessError):
        return []


def cover_image(path: str, unrar=None):
    """The first page, in name order, of a .cbz or .cbr, or of a PDF, as its bytes, or None if it can't be read."""
    if pdf.is_pdf(path):
        try:
            return pdf.page(path, 0)[0]
        except (pdf.PdfError, OSError, IndexError, ValueError):
            return None
    if path.rpartition(".")[2].lower() not in ("cbz", "cbr", "zip", "rar"):
        return None
    try:
        with zipfile.ZipFile(path) as z:
            name = _first(z.namelist())
            if not name or z.getinfo(name).file_size > MAX_COVER:
                return None
            return z.read(name)
    except zipfile.BadZipFile:
        pass
    except (OSError, RuntimeError, ValueError, EOFError):  # missing, encrypted or damaged
        return None
    name = None
    try:
        with open(path, "rb") as f:
            sig = f.read(8)
            sig = RAR4_SIG if sig[:7] == RAR4_SIG else RAR5_SIG if sig == RAR5_SIG else None
            if sig is None:
                return None
            _rar_main(f, sig)
            pages = [e for e in (_rar4 if sig == RAR4_SIG else _rar5)(f) if IMAGE.search(e[0])]
            if not pages:
                return None
            name, _, offset, size, stored, encrypted = min(pages, key=lambda e: e[0].lower())
            if size > MAX_COVER:
                return None
            if encrypted:  # unrar would wait at a password prompt, and the page couldn't be shown anyway
                return None
            if stored:
                f.seek(offset)
                return f.read(size)
    except FileNotFoundError:
        return None
    except (ValueError, struct.error, IndexError, OSError):
        name = _first(_unrar_names(path))  # an archive the header reader can't follow
    if not name:
        return None
    # the header reader spells folders with "/"; unrar on Windows only finds the file as "dir\\page.jpg"
    return (unrar or _unrar_whole)(path, name.replace("/", os.sep)) or None


def page_height(path: str, read_rar=None, unrar_page=None, unrar_slice=None):
    """Height in pixels of the second page of a .cbz/.cbr/.pdf, or None if it can't be read. When that page is
    scan-sized the third is measured too and the larger counts: some digital releases have a small title page."""
    if path.rpartition(".")[2].lower() not in ("cbz", "cbr", "zip", "rar", "pdf"):
        return None
    if pdf.is_pdf(path):
        try:
            h = pdf.height(path, 1)
            return max(h, pdf.height(path, 2) or 0) if is_scan(h) else h
        except (pdf.PdfError, OSError, ValueError):
            return None
    h = _height_at(path, 1, read_rar, unrar_page, unrar_slice)
    if is_scan(h):
        third = _height_at(path, 2, read_rar, unrar_page, unrar_slice)
        if third:
            h = max(h, third)
    return h


def _height_at(path, idx, read_rar, unrar_page, unrar_slice):
    try:
        with zipfile.ZipFile(path) as z:
            page = _middle(z.namelist(), idx)
            if not page:
                return None
            with z.open(page) as f:
                heads = [f.read(HEAD)]
    except zipfile.BadZipFile:
        try:
            heads = _rar_head(path, unrar_page or _unrar_page, unrar_slice or _unrar_slice, idx)
        except (ValueError, struct.error, IndexError, OSError):
            heads = []
        if not any(_size(h) for h in heads) and idx == 1:
            heads = (read_rar or _rar_pages)(path)  # an archive the header reader can't follow
    except (OSError, RuntimeError, ValueError, EOFError):  # missing, encrypted or damaged
        return None
    for h in heads:
        s = _size(h)
        if s:
            return s[1]
    return None
