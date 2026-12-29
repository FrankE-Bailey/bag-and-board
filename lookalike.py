"""Whether two pictures show the same cover, whatever their size or quality.

Each is shrunk to 24 by 36 and their colours compared, place by place: 1 is the same, 0 nothing alike. Measured on the
library's variants and Metron's pictures of the same issues: the same cover scored 0.98 and up, the same art without its
logo or in black and white 0.69 to 0.88, other covers under 0.2. Needs Pillow; without it nothing is said."""
import io
import math

try:
    from PIL import Image as _Image
except ImportError:
    _Image = None

SAME, ART = 0.95, 0.6
W, H = 24, 36


def sign(data):
    """What a picture is compared by, or None when it can't be read or is all one colour. A wraparound counts by its front,
    the right half."""
    if _Image is None or not data:
        return None
    try:
        with _Image.open(io.BytesIO(data)) as im:
            im.draft("RGB", (W * 8, H * 8))  # a JPEG decodes at a smaller scale: much faster
            pic = im.convert("RGB")
        if pic.width > pic.height:
            pic = pic.crop((pic.width // 2, 0, pic.width, pic.height))
        v = pic.resize((W, H), _Image.BOX).tobytes()
    except Exception:  # damaged, huge or unknown
        return None
    mean = sum(v) / len(v)
    size = math.sqrt(sum((x - mean) ** 2 for x in v))
    return [(x - mean) / size for x in v] if size > len(v) ** 0.5 else None


def _alike(a, b) -> float:
    return sum(x * y for x, y in zip(a, b))


def _word(score) -> str:
    return "same" if score >= SAME else "art" if score >= ART else "different"


def compare(a, b):
    """"same", "art" (the same art in another version) or "different"; None when either couldn't be read."""
    return _word(_alike(a, b)) if a and b else None


def nearest(it, others):
    """(name, "same" or "art") of the most alike of [(name, signature)], or None."""
    if not it:
        return None
    best = max(((_alike(it, s), n) for n, (_, s) in enumerate(others) if s), default=(0, 0))
    return (others[best[1]][0], _word(best[0])) if best[0] >= ART else None
