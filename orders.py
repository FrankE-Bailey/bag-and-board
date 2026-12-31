"""Reading orders from elsewhere: .cbl files (ComicRack's reading lists) the person picks, read here; Metron's lists come
through metron.py. Either way: {name, source, items: [{issue_id (ComicVine's, or None), series, number, year (the series' first),
volume_id, role, date}]}, which reading_lists.bring_in keeps."""
import re
import xml.etree.ElementTree as ET

from reading_lists import ListError

MAX_CBL = 5 << 20
MOST = 5000  # issues


def _id(v):
    return v if isinstance(v, str) and re.fullmatch(r"[0-9]{1,12}", v) else None


def parse_cbl(text: str) -> dict:
    """ListError for anything that isn't a reading list. A document type is refused: entities can blow a small file up."""
    if not isinstance(text, str) or len(text) > MAX_CBL:
        raise ListError(400, "That file is too big to be a reading list")
    if re.search(r"<!\s*(DOCTYPE|ENTITY)", text, re.I):
        raise ListError(400, "That isn't a reading list this app can read")
    try:
        root = ET.fromstring(re.sub(r"^\s*(\ufeff)?\s*<\?xml[^>]*\?>", "", text))
    except (ET.ParseError, ValueError):
        raise ListError(400, "That isn't a reading list this app can read") from None
    if root.tag.split("}")[-1] != "ReadingList":
        raise ListError(400, "That isn't a reading list (.cbl)")
    items = []
    for b in root.iter("Book"):
        series, number = (b.get("Series") or "").strip()[:300], (b.get("Number") or "").strip()[:20]
        if not series or not number:
            continue
        db = next((d for d in b.iter("Database") if (d.get("Name") or "").lower() in ("cv", "comicvine")), None)
        year = re.fullmatch(r"\d{4}", (b.get("Volume") or "").strip())
        items.append(dict(issue_id=_id(db.get("Issue")) if db is not None else None, series=series, number=number.lstrip("0") or "0",
                          year=int(year.group()) if year else None, volume_id=_id(db.get("Series")) if db is not None else None, role=None, date=None))
    if not items:
        raise ListError(400, "There are no issues in that reading list")
    if len(items) > MOST:
        raise ListError(400, "That reading list is too long (%d issues)" % len(items))
    return dict(name=(root.findtext("Name") or "").strip()[:100] or "Reading order", source=None, items=items)
