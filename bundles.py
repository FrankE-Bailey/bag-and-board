"""Bundles: one comic file holding several issues, as release groups put out ("c001-c004" in the page names, or
"001-004" in the file name). The app records which issues a file covers; the archive itself is never touched.
Pure functions: ranges like "1-4, 6", and a guess at a file's range from its name and page names."""
import re

MAX_SPAN = 200  # a range wider than this is a typo or a year
_PART = re.compile(r"^#?\s*(\d+(?:\.\d+)?)\s*(?:-\s*#?\s*(\d+(?:\.\d+)?))?$")
_CHAPTER = re.compile(r"(?:^|[\s_\-\[(])c(\d{1,4})(?=[\s_\-\])]|$)", re.I)
_NAME_RANGE = re.compile(r"(?:^|[\s#_])#?0*(\d{1,4})\s*-\s*#?0*(\d{1,4})(?=[\s_.(\[]|$)")
_YEAR = range(1930, 2100)


def parse(spec: str) -> list:
    """[(first, last), ...] of a range like "1-4, 6"; [] for an empty one. ValueError when it can't be read."""
    out = []
    for part in (spec or "").split(","):
        part = part.strip()
        if not part:
            continue
        m = _PART.match(part)
        if not m:
            raise ValueError('"%s" isn\'t an issue number or a range like 1-4' % part)
        a, b = m.group(1), m.group(2) or m.group(1)
        if float(b) < float(a) or float(b) - float(a) > MAX_SPAN:
            raise ValueError('"%s" isn\'t a range of issues' % part)
        out.append((a, b))
    return out


def _num(n):
    try:
        return float(str(n).strip().lstrip("#"))
    except (TypeError, ValueError):
        return None


def covers(spans: list, number) -> bool:
    """Whether an issue number falls in the ranges: whole numbers between the ends, or one of the ends exactly."""
    x = _num(number)
    if x is None:
        return False
    for a, b in spans:
        lo, hi = float(a), float(b)
        if x in (lo, hi) or (lo < x < hi and x.is_integer()):
            return True
    return False


def suggest(name: str, pages: list):
    """A range like "1-4" the file looks like it holds: chapters c001..c004 in its page names, or "001-004" in its
    name. None when neither says so."""
    chapters = {int(m.group(1)) for p in pages or () for m in [_CHAPTER.search(p.rsplit("/", 1)[-1])] if m}
    if len(chapters) >= 2:
        return "%d-%d" % (min(chapters), max(chapters))
    for m in _NAME_RANGE.finditer(name or ""):
        a, b = int(m.group(1)), int(m.group(2))
        if a < b and b - a <= MAX_SPAN and not (a in _YEAR and b in _YEAR):
            return "%d-%d" % (a, b)
    return None


def parts(pages: list, numbers: list):
    """Each covered issue's pages in the file, as [(start, end)] in the order of numbers (its issues, in issue
    order): chapters c003, c004... named for the issues, or c001, c002... in order. None when the chapters don't
    line up with the issues, or run out of order."""
    firsts = []  # (chapter, first page), as they come
    for n, p in enumerate(pages or ()):
        m = _CHAPTER.search(p.rsplit("/", 1)[-1])
        if not m:
            continue
        ch = int(m.group(1))
        if not firsts or firsts[-1][0] != ch:
            if any(ch <= c for c, _ in firsts):
                return None
            firsts.append((ch, n))
    nums = [_num(x) for x in numbers]
    if len(firsts) != len(nums) or len(nums) < 2 or None in nums:
        return None
    starts = [0] + [s for _, s in firsts[1:]]  # anything before the first chapter (a cover) goes with it
    if sorted(c for c, _ in firsts) != sorted(nums) and [c for c, _ in firsts] != list(range(1, len(nums) + 1)):
        return None
    ends = starts[1:] + [len(pages)]
    return list(zip(starts, ends))
