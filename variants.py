"""Variant covers and cover-only files, told apart from full issues by name and size.

The patterns are ported unchanged from the Mylar fork (mylar/variant_covers.py on wip/variant-covers-uncommitted)
and tested against its list of 729 real names (tests/fixtures/variant_filenames.txt).
"""
import os
import re

# Cover-only variant scans are small; full issues are rarely under this size.
MAX_VARIANT_BYTES = 13 * 1024 * 1024
# a series folder's subfolder of variants, by any of these names, compared case-insensitively
VARIANT_FOLDERS = ("variants", "variant covers", "variant")


def is_variant_folder(name: str) -> bool:
    """Whether a folder's own name marks it as a series folder's subfolder of variant covers."""
    return (name or "").strip().lower() in VARIANT_FOLDERS


VARIANT_EXCLUDE_RE = re.compile(
    r'''(?ix)
    (?:^|[\s\-])(?:the\s+)?variants?\s*[-–]\s|
    \bvariant\s+covers?\s+guide\b|
    \bthe\s+variant\s+covers\b|
    \baction\s+figure\s+variant\s+covers\b|
    \bhip-?hop\s+variant\s+guide\b|
    \bvariant\s+edition\b
    ''',
)

VARIANT_DETECT_RE = re.compile(
    r'''(?ix)
    \(
        (?:
              VC\s*-\s*[^)]+
            | \d+(?:st|nd|rd|th)\s+print(?:ing)?\s+(?:cover|variant)(?:\s+only)?
            | (?:1-in-\d+|I\s*\(\s*\d+\s*\))
            | incentive\s+.+?\s+variant(?:\s+cover)?
            | cover\s+[A-Z](?:\s+[\w.'\u2019-]+){0,4}\s+variant
            | (?:blank|virgin|sketch|foil|lenticular|connecting|nude|adult|spicy)
              (?:\s+[\w.'\u2019-]+){0,4}\s+variant
            | (?:movie|photo)(?:\s+photo)?\s+variant
            | (?:sub(?:scription)?|RI)\s+(?:cover|variant)
            | \d+\s+(?:RI\s+)?covers?\s+only
            | RI\s+cover\s+only
            | variant\s+covers?(?:\s+only|\s+pack)?
            | [^)]{2,120}?\s+variant(?:\s+only)?(?:\s+cover)?
        )
    \)
    |
    (?:
          \b(?:cover|covers)\s+only\b
        | \bvariant\s+cover(?:s)?(?:\s+only|\s+pack)?\b
        | \b\d+(?:st|nd|rd|th)\s+print(?:ing)?\s+(?:cover|variant)\b
        | \b1-in-\d+\b
        | \bVC\s*-\s*\w
        | \b(?:blank|virgin|sketch|foil)\s+(?:cover\s+)?variant\b
        | \b(?:movie|photo)(?:\s+photo)?\s+variant\b
        | \b(?:sub(?:scription)?|RI)\s+variant\b
        | \bTV\s+variant\b
        | \bwith\s+\d+\s+variant\s+covers?\b
        | \b[\w.'\u2019-]+(?:\s+[\w.'\u2019-]+){0,6}\s+variant(?:\s+only)?(?:\s+cover)?\b
    )
    ''',
    re.VERBOSE,
)

VARIANT_DESCRIPTOR_RE = re.compile(
    r'''(?ix)
    \(
        (?P<descriptor>
              VC\s*-\s*(?P<vc_artist>[^)]+)
            | (?P<ratio>1-in-\d+|I\s*\(\s*\d+\s*\))
              (?:\s+(?P<ratio_tail>[^)]+))?
            | (?P<type_variant>(?:blank|virgin|sketch|foil|connecting|movie(?:\s+photo)?|photo)
              (?:\s+[\w.'\u2019-]+){0,4}\s+variant(?:\s+only)?(?:\s+cover)?)
            | cover\s+(?P<cover_letter>[A-Z])(?:\s+(?P<cover_artist>[\w.'\u2019-]+(?:\s+[\w.'\u2019-]+){0,3}))?
              \s+variant
            | (?P<printing>\d+(?:st|nd|rd|th)\s+print(?:ing)?)\s+(?:cover|variant)(?:\s+only)?
            | (?P<artist_variant>[^)]+?\s+variant(?:\s+only)?(?:\s+cover)?)
        )
    \)
    |
    (?P<trailing_artist>[\w.'\u2019-]+(?:\s+[\w.'\u2019-]+){0,6})\s+variant(?:\s+only)?(?:\s+cover)?\b
    |
    (?P<cover_only>\b(?:cover|covers)\s+only\b)
    ''',
    re.VERBOSE,
)

COVER_ONLY_RE = re.compile(
    r'''(?ix)
    \b(?:cover|covers)\s+only\b
    | \bvariant\s+cover(?:s)?\s+only\b
    | \bRI\s+cover\s+only\b
    | \b\d+\s+RI\s+covers?\s+only\b
    ''',
)


def _stem(name: str) -> str:
    return os.path.splitext(os.path.basename(name))[0]


def is_variant_name(name: str) -> bool:
    """The name looks like a variant cover or a cover-only file (before the size rule)."""
    stem = _stem(name)
    return not VARIANT_EXCLUDE_RE.search(stem) and bool(VARIANT_DETECT_RE.search(stem))


_GROUP = re.compile(r"\(([^()]*)\)")
_MARKED = re.compile(r"\bvariant\b|\bVC\s*-|\b1-in-\d+|\bRI\b|\bprint(?:ing)?\s+(?:cover|variant)", re.I)
_TRAILING = re.compile(r"(?:^|\s)#?\d+(?:\.\w+)?\s+((?:[\w.'\u2019-]+\s+){0,6}?variant(?:\s+only)?(?:\s+cover)?)\b", re.I)


def label(name: str):
    """A short description of the variant from its name ("Artgerm Variant", "VC - Greg Capullo"), or None.

    Display only. In order: a bracketed group naming the variant; the words between the issue number and
    "Variant"; a bracketed "cover only" group; then the fork's own descriptor pattern.
    """
    stem = _stem(name)
    groups = [g.strip() for g in _GROUP.findall(stem)]
    for g in groups:
        if _MARKED.search(g) and not VARIANT_EXCLUDE_RE.search(g):
            return g
    m = _TRAILING.search(_GROUP.sub(" ", stem))
    if m:
        return m.group(1).strip()
    for g in groups:
        if COVER_ONLY_RE.search(g):
            return g
    m = VARIANT_DESCRIPTOR_RE.search(stem)
    if not m:
        return None
    if m.group("descriptor"):
        return m.group("descriptor").strip()
    if m.group("trailing_artist"):
        return "%s Variant" % m.group("trailing_artist").strip()
    if m.group("cover_only"):
        return "cover only"
    return None


def is_variant(name: str, size) -> bool:
    """A variant: named like one and small enough to be one (a full issue named "... Variant" stays an issue)."""
    return is_variant_name(name) and size is not None and size <= MAX_VARIANT_BYTES


def held_labels(rows, issue_id, annual) -> set:
    """The lowercased labels of the variant covers already held for one issue, from LibraryIndex.variants() rows:
    a search's variant result with one of these labels isn't downloaded again."""
    return {(r.get("label") or "variant").lower() for r in rows
            if r.get("issue_id") == issue_id and bool(r.get("annual")) == bool(annual)}
