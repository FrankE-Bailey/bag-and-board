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
BASIC = "[basic]"  # Notes of tags written before ComicVine's details came: still to be filled in
_BAD = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")  # not allowed in XML 1.0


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
               ("Notes", "Tagged by Bag & Board on %s %s%s]%s" % (today.isoformat(), MARK, issue_id,
                                                                  "" if cv else " " + BASIC))]
    root = ET.Element("ComicInfo", {"xmlns:xsi": "http://www.w3.org/2001/XMLSchema-instance",
                                    "xmlns:xsd": "http://www.w3.org/2001/XMLSchema"})
    for k, v in fields:
        v = _BAD.sub("", str(v)).strip() if v else ""
        if v:
            ET.SubElement(root, k).text = v
    ET.indent(root)
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def ours(xml) -> bool:
    """Whether a ComicInfo.xml is this app's full tagging (its Notes carry the ComicVine id mark, and it isn't the
    basic one written before ComicVine's details came)."""
    if not xml:
        return False
    try:
        notes = ET.fromstring(xml).findtext("Notes") or ""
    except ET.ParseError:
        return False
    return MARK in notes and BASIC not in notes


def _entry(z):
    return next((n for n in z.namelist() if n.lower() == NAME.lower()), None)


def read(zip_path: str):
    """The ComicInfo.xml bytes in a CBZ, or None."""
    try:
        with zipfile.ZipFile(zip_path) as z:
            n = _entry(z)
            return z.read(n) if n else None
    except Exception as e:  # noqa: BLE001 - any odd archive (encrypted, Deflate64, corrupt) is one file's problem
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
    except TagError:
        raise
    except Exception as e:  # noqa: BLE001 - any odd archive (encrypted, Deflate64, corrupt) is one file's problem
        raise TagError("couldn't write ComicInfo.xml into %s: %s" % (os.path.basename(zip_path), e)) from None
    finally:
        if os.path.exists(partial):
            try:
                os.remove(partial)
            except OSError:
                pass


def write(zip_path: str, xml: bytes) -> None:
    restore(zip_path, xml)


class Tagger:
    """ComicVine's issue details fetched when a download is queued (spec 2c), so filing never waits on ComicVine,
    and the ComicInfo.xml built from them at filing time."""

    def __init__(self, cat, cv, clock=None, today=None, inline=False):
        import datetime
        import queue
        import threading
        import time
        self.cat, self.cv = cat, cv
        self.clock, self.today = clock or time.time, today or datetime.date.today
        self.inline = inline
        self._q, self._started, self._lock = queue.Queue(), False, threading.Lock()
        self._threading = threading

    def _fetch(self, issue_id):
        import comicvine
        if not comicvine.ready(self.cv):
            return
        try:
            if self.cat.cv_issue_cached(issue_id) is not None:
                return
            self.cat.cache_cv_issue(issue_id, self.cv.issue(issue_id, priority="filing"), self.clock())
        except Exception as e:  # noqa: BLE001 - a missing detail only means basic tags now and full ones later
            import logging
            logging.getLogger("mylar-airdcpp").info("ComicVine details for issue %s not fetched: %s", issue_id, e)

    def prefetch(self, issue_id: str) -> None:
        if self.inline:
            return self._fetch(str(issue_id))
        with self._lock:
            if not self._started:
                self._started = True
                self._threading.Thread(target=self._worker, name="tagger", daemon=True).start()
        self._q.put(str(issue_id))

    def _worker(self):
        while True:
            self._fetch(self._q.get())

    def xml(self, info, comic_id, issue_id, annual, page_count, fmt):
        """(ComicInfo.xml bytes, full): full is False when ComicVine's details aren't cached yet."""
        try:
            cv = self.cat.cv_issue_cached(issue_id)
        except Exception:  # noqa: BLE001 - the catalogue being busy only means basic tags
            cv = None
        return build(info, cv, info.get("count"), page_count, fmt, self.today(), str(issue_id)), cv is not None
