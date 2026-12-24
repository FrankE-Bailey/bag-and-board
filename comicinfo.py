"""ComicInfo.xml (spec 2c): built from the catalogue and ComicVine's issue details, and written into a CBZ."""
import html
import os
import re
import xml.etree.ElementTree as ET
import zipfile

NAME = "ComicInfo.xml"
ROLES = (("writer", "Writer"), ("penciler", "Penciller"), ("penciller", "Penciller"), ("artist", "Penciller"),
         ("inker", "Inker"), ("colorist", "Colorist"), ("letterer", "Letterer"), ("cover", "CoverArtist"),
         ("editor", "Editor"))
CREDIT_ORDER = ("Writer", "Penciller", "Inker", "Colorist", "Letterer", "CoverArtist", "Editor")
FORMATS = {"trade": "TPB", "hc": "Hardcover", "gn": "Graphic Novel", "oneshot": "One-Shot"}
MARK = "[CVDB"


class TagError(Exception):
    pass


def _text(desc) -> str:
    """ComicVine's HTML description as plain text."""
    t = re.sub(r"(?i)</?(p|br|div|li|ul|ol|h\d|table|tr|td|blockquote)\b[^>]*>", " ", desc or "")
    t = re.sub(r"<[^>]+>", "", t)
    return re.sub(r"\s+", " ", html.unescape(t)).strip()


def _names(items) -> str:
    seen = []
    for i in items or ():
        n = (i or {}).get("name")
        if n and n not in seen:
            seen.append(n)
    return ", ".join(seen)


def _credits(people) -> dict:
    out = {}
    for p in people or ():
        name = (p or {}).get("name")
        roles = [r.strip().lower() for r in ((p or {}).get("role") or "").split(",")]
        for role, field in ROLES:
            if name and role in roles and name not in out.setdefault(field, []):
                out[field].append(name)
    return {k: ", ".join(v) for k, v in out.items()}


def build(info: dict, cv, count, page_count: int, fmt: str, today, issue_id: str) -> bytes:
    """ComicInfo.xml for one issue. info is Catalogue.filing_info; cv ComicVine's issue details (None: basics)."""
    fields = [("Series", info.get("series")), ("Number", info.get("number"))]
    if cv:
        fields.append(("Title", cv.get("name")))
    if count and fmt == "issues":
        fields.append(("Count", str(count)))
    vol = re.sub(r"^[Vv]", "", str(info.get("volume") or ""))
    if vol.isdigit():
        fields.append(("Volume", vol))
    date = (cv or {}).get("cover_date") or info.get("cover_date") or ""
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})", date)
    if m:
        y, mo, d = (int(g) for g in m.groups())
        fields += [("Year", str(y))] + ([("Month", str(mo))] if mo else []) + ([("Day", str(d))] if d else [])
    if cv:
        fields.append(("Summary", _text(cv.get("description")) or None))
        cr = _credits(cv.get("person_credits"))
        fields += [(f, cr.get(f)) for f in CREDIT_ORDER]
    fields.append(("Publisher", info.get("publisher")))
    if cv:
        fields += [("Characters", _names(cv.get("character_credits"))), ("Teams", _names(cv.get("team_credits"))),
                   ("Locations", _names(cv.get("location_credits"))),
                   ("StoryArc", _names(cv.get("story_arc_credits"))), ("Web", cv.get("site_detail_url"))]
    fields += [("PageCount", str(page_count) if page_count else None), ("LanguageISO", "en"),
               ("Format", FORMATS.get(fmt)),
               ("Notes", "Tagged by Bag & Board on %s %s%s]" % (today.isoformat(), MARK, issue_id))]
    root = ET.Element("ComicInfo", {"xmlns:xsi": "http://www.w3.org/2001/XMLSchema-instance",
                                    "xmlns:xsd": "http://www.w3.org/2001/XMLSchema"})
    for k, v in fields:
        if v:
            ET.SubElement(root, k).text = str(v)
    ET.indent(root)
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def ours(xml) -> bool:
    """Whether a ComicInfo.xml was written by this app (its Notes carry the ComicVine id mark)."""
    if not xml:
        return False
    try:
        notes = ET.fromstring(xml).findtext("Notes") or ""
    except ET.ParseError:
        return False
    return MARK in notes


def _entry(z):
    return next((n for n in z.namelist() if n.lower() == NAME.lower()), None)


def read(zip_path: str):
    """The ComicInfo.xml bytes in a CBZ, or None."""
    try:
        with zipfile.ZipFile(zip_path) as z:
            n = _entry(z)
            return z.read(n) if n else None
    except (zipfile.BadZipFile, OSError, KeyError) as e:
        raise TagError("%s can't be read: %s" % (os.path.basename(zip_path), e)) from None


def restore(zip_path: str, xml) -> None:
    """Put xml in as the CBZ's ComicInfo.xml (None: take it out). Rewrites via <path>.partial, checks, replaces."""
    partial = zip_path + ".partial"
    try:
        with zipfile.ZipFile(zip_path) as src, zipfile.ZipFile(partial, "w") as dst:
            for item in src.infolist():
                if item.filename.lower() == NAME.lower():
                    continue
                dst.writestr(item, src.read(item.filename), compress_type=item.compress_type)
            if xml is not None:
                dst.writestr(NAME, xml, compress_type=zipfile.ZIP_DEFLATED)
            want = len(dst.infolist())
        with zipfile.ZipFile(partial) as z:
            if z.testzip() is not None or len(z.namelist()) != want:
                raise TagError("the rewritten %s didn't check out" % os.path.basename(zip_path))
        os.replace(partial, zip_path)
    except (zipfile.BadZipFile, OSError) as e:
        raise TagError("couldn't write ComicInfo.xml into %s: %s" % (os.path.basename(zip_path), e)) from None
    finally:
        if os.path.exists(partial):
            try:
                os.remove(partial)
            except OSError:
                pass


def write(zip_path: str, xml: bytes) -> None:
    restore(zip_path, xml)
