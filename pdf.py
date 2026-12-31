"""Comics that are PDFs, opened with pypdfium2 (Chrome's PDF engine), an add-on: without it nothing here works and
available() says so. A PDF has no picture files to hand out, so each page is drawn, as tall as the picture on it, when
it's asked for; the file itself is only ever read. The engine does one thing at a time, so everything holds one lock."""
import io
import os
import struct
import threading
import zlib
from contextlib import contextmanager

try:
    import pypdfium2 as engine
except Exception:  # noqa: BLE001 - not installed, or not for this computer
    engine = None
try:
    from PIL import Image
except ImportError:
    Image = None

TALL = (1600, 3200)  # a page is drawn at its picture's own height, within these
WIDEST = 6400
NO_PICTURE = 2400  # the height of a page that is all drawing and type
PASSWORD = 4  # the engine's code for a locked file
_lock = threading.RLock()


class PdfError(Exception):
    pass


def available() -> bool:
    return engine is not None


def is_pdf(path: str) -> bool:
    return path.lower().endswith(".pdf")


@contextmanager
def _open(path):
    """The document, closed again after; PdfError, in words, when it can't be opened or read."""
    if engine is None:
        raise PdfError("Reading a PDF needs pypdfium2, and it isn't installed")
    with _lock:
        try:
            doc = engine.PdfDocument(path)
        except engine.PdfiumError as e:
            raise PdfError("it's password-protected" if e.err_code == PASSWORD else "it can't be opened") from None
        try:
            yield doc
        except engine.PdfiumError as e:
            raise PdfError("a page can't be read: %s" % e) from None
        finally:
            doc.close()


def _picture(page):
    """The height in pixels the page's main picture would have if it filled the page, or None without a picture."""
    best, tall = 0, None
    for o in page.get_objects(filter=[engine.raw.FPDF_PAGEOBJ_IMAGE], max_depth=3):
        left, bottom, right, top = o.get_bounds()
        w, h = abs(right - left), abs(top - bottom)
        if w * h > best:
            best = w * h
            turned = (w > h) != (o.get_px_size()[0] > o.get_px_size()[1])  # drawn on its side
            tall = o.get_px_size()[0 if turned else 1] * page.get_height() / h
    return round(tall) if tall else None


def _ext():
    return ".jpg" if Image is not None else ".png"


def names(path: str) -> list:
    """A name for each page, in order, as an archive's pages have."""
    with _open(path) as doc:
        return ["page %03d%s" % (n + 1, _ext()) for n in range(len(doc))]


def sizes(path: str) -> list:
    """Each page's (width, height), in points: enough to tell a double page."""
    with _open(path) as doc:
        return [doc.get_page_size(n) for n in range(len(doc))]


def height(path: str, n: int):
    """The height in pixels of the picture on page n (from 0), or None: no such page, or nothing but drawing."""
    with _open(path) as doc:
        return _picture(doc[n]) if n < len(doc) else None


def page(path: str, n: int) -> tuple:
    """Page n (from 0) as (bytes, content type): a JPEG, or a PNG without Pillow."""
    with _open(path) as doc:
        p = doc[n]
        w, h = p.get_size()
        tall = min(max(_picture(p) or NO_PICTURE, TALL[0]), TALL[1])
        bitmap = p.render(scale=min(tall / h, WIDEST / w), rev_byteorder=True)
        if Image is not None:
            out = io.BytesIO()
            bitmap.to_pil().convert("RGB").save(out, "JPEG", quality=92)
            return out.getvalue(), "image/jpeg"
        return _png(bitmap), "image/png"


def _png(b) -> bytes:
    kind = {1: 0, 3: 2, 4: 6}[b.n_channels]
    raw, row = bytes(b.buffer), b.width * b.n_channels
    rows = b"".join(b"\0" + raw[y * b.stride:y * b.stride + row] for y in range(b.height))

    def part(name, data):
        return struct.pack(">I", len(data)) + name + data + struct.pack(">I", zlib.crc32(name + data))
    return b"\x89PNG\r\n\x1a\n" + part(b"IHDR", struct.pack(">IIBBBBB", b.width, b.height, 8, kind, 0, 0, 0)) + \
        part(b"IDAT", zlib.compress(rows, 1)) + part(b"IEND", b"")


def wrong_with(path: str):
    """What's wrong with a PDF, in words, or None. A picture that is damaged inside its page isn't noticed: a PDF has no
    checksums to tell by. OSError when the file can't be read, PdfError without the add-on."""
    if engine is None:
        raise PdfError("Reading a PDF needs pypdfium2, and it isn't installed")
    with open(path, "rb") as f:
        f.seek(max(0, os.path.getsize(path) - (1 << 16)))
        if b"%%EOF" not in f.read():  # every PDF's last line; the engine would patch up what's left and say nothing
            return "it's cut short"
    try:
        with _open(path) as doc:
            for n in range(len(doc)):
                doc[n].close()
            return None if len(doc) else "there are no pages in it"
    except PdfError as e:
        return str(e)
