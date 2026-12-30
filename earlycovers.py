"""Covers for the week's comics that ComicVine doesn't list yet, from those who sell them: Image Comics' own page of the
week, Penguin Random House's comics pages (Marvel, Dark Horse, IDW, Boom!, Oni and more) and Metron, with the person's
own account.

Each is asked once a day about this week and next, and only while something lacks a cover. A cover is used only when the
series' name and the issue's number are both the same. Nothing here is needed: a site that is away, or has changed its
pages, leaves its last list in place, and a comic without a cover shows its number as before."""
import datetime
import html
import logging
import re
import threading
import time
import urllib.request

import agent
import metron
from matcher import normalise_issue, normalise_series

log = logging.getLogger(__name__)

SOURCES = (("image", "Image Comics"), ("prh", "Penguin Random House"), ("metron", "Metron"))  # the first is preferred
IMAGE_WEEK = "https://imagecomics.com/comics/releases/%s"  # a week goes by its Wednesday
PRH_PAGES = ("https://prhcomics.com/", "https://prhcomics.com/marvel/", "https://prhcomics.com/dark-horse-comics/",
             "https://prhcomics.com/idw/")
PRH_COVER = "https://images.penguinrandomhouse.com/cover/%s"
NO_COVER = {"88f89a9e1a6667e18528f8031425f8c85a1a4bde"}  # sha1 of the picture Penguin gives for a cover it hasn't got
PICTURES = (re.compile(r"https://cdn\.imagecomics\.com/assets/i/releases/[0-9]+/[A-Za-z0-9_-][A-Za-z0-9_.-]*\.(?:jpe?g|png|webp)"),
            re.compile(r"https://images\.penguinrandomhouse\.com/cover/[0-9]{1,20}"))
DAILY = 86400.0
RETRY = 3600.0  # one that failed is left alone this long
GAP = 2  # seconds between two of a site's pages
TIMEOUT = 30
MAX_BYTES = 12 << 20  # Penguin's biggest page is about 3 MB

_TITLE = re.compile(r"(.+?)\s*#\s*(-?\d[\w./]*)(.*)", re.S)
_YEAR = re.compile(r"\s*\((?:19|20)\d\d\)$")
_AGAIN = re.compile(r"\bprinting\b|\bfacsimile\b|\breprint\b", re.I)
_PLAIN = re.compile(r"\bcover a\b|\bcvr a\b|\bmain cover\b", re.I)
_OTHER = re.compile(r"\bvariant\b|\bfoil\b|\bvirgin\b|\bincentive\b|\bcover [b-z]\b|\bcvr [b-z]\b|\bblank\b", re.I)
_IMG = re.compile(r"<img\b[^>]*>", re.S)
_ONSALE = re.compile(r"On sale\s*(?:<[^>]*>\s*)*([A-Z][a-z]{2} \d{1,2}, \d{4})")


class EarlyCoverError(Exception):
    pass


def is_picture(url) -> bool:
    return isinstance(url, str) and (any(p.fullmatch(url) for p in PICTURES)
                                     or (metron.PICTURE.match(url) is not None and not url.endswith("\n")))


def _attr(tag: str, name: str) -> str:
    m = re.search(r'\b%s\s*=\s*"([^"]*)"' % name, tag)
    return html.unescape(m.group(1)).strip() if m else ""


def _row(title: str, image: str):
    """A shop's title ("Venom #3 Cover B Someone Variant") as {name, number, image, rank}, the plainest cover ranked 0;
    None for a book, a later printing or a picture from elsewhere."""
    m = _TITLE.fullmatch(re.sub(r"\s+", " ", title).strip())
    if not m or _AGAIN.search(m.group(3)) or not is_picture(image):
        return None
    rest = m.group(3)
    rank = 0 if _PLAIN.search(rest) else 2 if _OTHER.search(rest) else 0
    return {"name": _YEAR.sub("", m.group(1)), "number": m.group(2), "image": image, "rank": rank}


def read_image(page: str) -> list:
    """The covers on Image Comics' page of a week."""
    rows = [_row(re.sub(r"\s*cover$", "", _attr(t, "alt")), _attr(t, "src")) for t in _IMG.findall(page)]
    return [r for r in rows if r]


def read_prh(page: str) -> dict:
    """{Monday: covers} from one of Penguin Random House's pages, by each comic's day on sale."""
    out = {}
    for part in page.split('class="carousel-book"')[1:]:
        code, tag, day = re.search(r"\?isbn=([0-9]{1,20})\b", part), _IMG.search(part), _ONSALE.search(part)
        row = _row(_attr(tag.group(0), "alt"), PRH_COVER % code.group(1)) if code and tag and day else None
        if not row:
            continue
        try:
            d = datetime.datetime.strptime(day.group(1), "%b %d, %Y").date()
        except ValueError:
            continue
        out.setdefault((d - datetime.timedelta(days=d.weekday())).isoformat(), []).append(row)
    return out


def _key(name, number):
    return normalise_series(str(name or "")), normalise_issue(str(number or ""))


def finder(lists: dict):
    """(series name, number) -> {"image", "from"} or None, over {source: covers}: the plainest cover, then the first source."""
    best = {}
    for order, (source, label) in enumerate(SOURCES):
        for r in lists.get(source) or []:
            rank = (r.get("rank", 0), order)
            k = _key(r["name"], r["number"])
            if all(k) and is_picture(r["image"]) and (k not in best or rank < best[k][0]):
                best[k] = (rank, {"image": r["image"], "from": label})

    def find(name, number):
        return best.get(_key(name, number), (None, None))[1]
    return find


class EarlyCovers:
    def __init__(self, cat, metron_client, opener=urllib.request.urlopen, clock=time.time, sleep=time.sleep):
        self.cat, self.metron, self.opener, self.clock, self.sleep = cat, metron_client, opener, clock, sleep
        self._failed = {}  # (source, week) -> when
        self._lock = threading.Lock()  # one round at a time: two weeks' threads share Penguin's pages

    def _due(self, source, mon, kept) -> bool:
        if source == "metron" and not self.metron.token_fn():
            return False
        now = self.clock()
        if now - self._failed.get((source, mon), -RETRY) < RETRY:
            return False
        return source not in kept or now - kept[source]["fetched_at"] >= DAILY

    def due(self, mon: str) -> bool:
        kept = self.cat.early_covers(mon)
        return any(self._due(s, mon, kept) for s, _ in SOURCES)

    def fetch(self, mon: str, weeks) -> None:
        """Ask those that are due about the week. weeks: this one and next, which Penguin's pages hold together."""
        with self._lock:
            for source, label in SOURCES:
                if not self._due(source, mon, self.cat.early_covers(mon)):
                    continue
                try:
                    got = getattr(self, "_" + source)(mon, weeks)
                except (EarlyCoverError, metron.MetronError, OSError) as e:
                    log.info("no covers from %s: %s", label, e)
                    self._failed[source, mon] = self.clock()
                    continue
                self._failed.pop((source, mon), None)
                for week, rows in got.items():
                    self.cat.save_early_covers(source, week, rows, self.clock())

    def find(self, mon: str):
        return finder({s: v["covers"] for s, v in self.cat.early_covers(mon).items()})

    def _page(self, url) -> str:
        with self.opener(agent.request(url, headers={"Accept": "text/html"}), timeout=TIMEOUT) as r:
            return r.read(MAX_BYTES).decode("utf-8", "replace")

    def _image(self, mon, weeks) -> dict:
        rows = read_image(self._page(IMAGE_WEEK % (datetime.date.fromisoformat(mon) + datetime.timedelta(days=2))))
        if not rows:
            raise EarlyCoverError("its page has none")
        return {mon: rows}

    def _prh(self, mon, weeks) -> dict:
        out, error = {w: [] for w in {mon, *weeks}}, None
        for n, url in enumerate(PRH_PAGES):
            if n:
                self.sleep(GAP)
            try:
                found = read_prh(self._page(url))
            except OSError as e:
                error = e
                continue
            for week in out:
                out[week] += found.get(week, [])
        if not any(out.values()):
            raise error or EarlyCoverError("its pages have none")
        return out

    def _metron(self, mon, weeks) -> dict:
        last = (datetime.date.fromisoformat(mon) + datetime.timedelta(days=6)).isoformat()
        return {mon: self.metron.week(mon, last)}
