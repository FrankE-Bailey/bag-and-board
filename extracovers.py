"""Extra covers: comics that hold more than one cover, and copying the covers picked from them into the series' Variants
folder, each as a one-page .cbz. A comic is listed when its name says so ("(3 covers)", "both covers") or a page of it is
named as another cover ("cover-b"); any other comic can be opened by hand.

The comic itself is only read, never changed. Which pages are covers is a guess (an ad can sit among them), so nothing
is saved until the pages are picked by hand."""
import functools
import os
import re
import shutil

import library
import reader as reader_mod
import variants
from reader import ReadError

SPARE = 200 * 1024 * 1024  # bytes left free on the drive after saving
SHOW_MORE = 3              # pages shown past the advertised number: ads sit among the covers
_WORDS = dict(two=2, three=3, four=4, five=5, six=6, seven=7, eight=8, nine=9, ten=10, both=2)
_KIND = r"(?:variant|alternate|alt|extra|bonus|different|incentive)"
_COUNT = re.compile(r"(?P<plus>\+\s*)?(?<![\w.#])(?P<n>\d{1,2}|%s)\s+(?P<kind>%s\s+)?covers?\b" % ("|".join(_WORDS), _KIND), re.I)
_LETTERS = re.compile(r"\bcovers\s+([a-z](?:\s*(?:,|&|and)\s*[a-z])+)\b", re.I)
_SOME = re.compile(r"[(\[](?:[^)\]]*\s)?(?:all|multiple|with|%s)\s+(?:the\s+)?covers\b" % _KIND, re.I)
_NOT = re.compile(r"\bcovers?\s+only\b|\bcover\s+gallery\b|\b\d+\s+of\s+\d+\s+covers?\b", re.I)
_PAGE_COVER = re.compile(r"\b(?:variant|virgin|incentive|alt(?:ernate)?[\s-]+cover|cover[\s-]*[b-hj-z]|\d+(?:st|nd|rd|th)\s+print\w*)\b", re.I)
_PAGE_NOT = re.compile(r"inside|inner|incover|back|\bbk|rear|\br[\s-]*cover|\bi[fb]c\b", re.I)


@functools.lru_cache(maxsize=100000)  # asked of every file's name each time the page opens
def count_in(name: str):
    """How many covers a file's name says it holds: 0 for "all covers" and the like (more than one, no number), None
    when it says nothing of the kind or is a pack of covers rather than a comic."""
    stem = re.sub(r"[_.]+", " ", os.path.splitext(os.path.basename(name))[0])
    if _NOT.search(stem) or variants.VARIANT_EXCLUDE_RE.search(stem):
        return None
    m = _COUNT.search(stem)
    if m:
        w = m.group("n").lower()
        n = _WORDS.get(w) or int(w)
        if m.group("plus") or m.group("kind"):  # "+ 2 covers", "4 variant covers": besides the main one
            n += 1
        return n if n > 1 else None
    m = _LETTERS.search(stem)
    if m:
        return len(re.findall(r"\b(?!and\b)[a-z]\b", m.group(1), re.I))
    return 0 if _SOME.search(stem) else None


def named_covers(pages: list, letters: bool = False) -> list:
    """The page numbers (from 0) whose own names mark them as another front cover: "cover-b", "000b (Lee variant)", or a
    run of cover pages after the first. Inside and back covers aren't. letters: count "000b" after "000" too; in many
    scans that's an inside cover or an ad, so only for a comic known to hold more covers."""
    stems = [os.path.splitext(p.rsplit("/", 1)[-1])[0].replace("_", " ") for p in pages]
    if not stems:
        return []
    number = lambda s, end: re.search(r"(\d+)%s$" % end, re.sub(r"\s*[(\[].*", "", s), re.I)  # noqa: E731
    first = number(stems[0], "[a-z]?")
    title = len(os.path.commonprefix(stems)) if len(stems) > 1 else 0  # "Back to the Future" isn't a back cover
    other = [bool(_PAGE_NOT.search(s[title:])) for s in stems]
    covers = [bool(re.search(r"cover", s, re.I)) and not o for s, o in zip(stems, other)]
    out, run = [], covers[0]
    for i, s in enumerate(stems[1:], 1):
        lettered = number(s, "[a-z]") if letters else None
        run = run and covers[i]
        if not other[i] and (run or _PAGE_COVER.search(s) or (lettered and first and lettered.group(1) == first.group(1))):
            out.append(i)
    return out if len(out) * 4 <= len(stems) * 3 else []  # a word of the comic's own title, on every page


PACK_PAGES = 20  # a variant file with more pages than this is a comic, not covers
_CREDIT = re.compile(r"^\W*zz", re.I)  # the scanner's own page, named to come last


def fronts(pages: list) -> list:
    """The front covers in a variant's file, as (page number from 0, its name or None): every page but the scanner's
    credit page and back or inside covers. The first page alone when that leaves none, or it's no pack of covers."""
    stems = [os.path.splitext(p.rsplit("/", 1)[-1])[0] for p in pages]
    keep = [n for n, s in enumerate(stems) if not _CREDIT.search(s)]
    if len(keep) > 1:
        same = len(os.path.commonprefix([stems[n] for n in keep]))
        keep = [n for n in keep if not _PAGE_NOT.search(stems[n][same:])]
    if not keep or len(keep) > PACK_PAGES:
        return [(0, None)] if pages else []
    return [(n, variants.label(stems[n].replace("_", " ") + ".cbz")) for n in keep]


def likely(pages: list, count, ad_second: bool = False) -> list:
    """The page numbers (from 0) to tick first: those named as covers, else the ones right after the first, as many as
    the file's name says. ad_second: the second page is an ad (DC's digital comics put one between the main cover and
    the others). count is None when its name says nothing, 0 when it says "all covers"."""
    start = 2 if ad_second else 1
    return named_covers(pages, letters=count is not None) or (list(range(start, min(start + count - 1, len(pages)))) if count else [])


class ExtraCovers:
    def __init__(self, cat, lib, filer, rdr, journal):
        self.cat, self.lib, self.filer, self.reader, self.journal = cat, lib, filer, rdr, journal
        self.finder = None  # cover_finder.CoverFinder: which comics have pages named as another cover
        self.cover_names = None  # gcd.CoverNames, when a copy of the Grand Comics Database was read
        self.free = lambda folder: shutil.disk_usage(folder).free

    def _row(self, key) -> tuple:
        """(the file's row, the number of covers its name gives or None), or ReadError."""
        row = next((r for r in self.lib.rows_for() if r["key"] == key), None) if isinstance(key, str) else None
        if row is None or not row.get("issue_id") or row.get("variant"):
            raise ReadError(404, "That file isn't one of the library's comics")
        if not os.path.isfile(row["path"]):
            raise ReadError(404, "That file isn't there any more")
        return row, count_in(row["path"])

    def files(self, reviewed: bool = False, key=None) -> list:
        """The comics that hold more than one cover by their name or their pages' names, those already seen to only when
        asked for. key: that comic alone, whatever its names say."""
        found = self.finder.found() if self.finder is not None else {}
        if key is not None:
            self._row(key)
        done, info, series = self._reviewed(), self.cat.issue_info(), self.cat.comics_info()
        out = []
        for r in self.lib.rows_for():
            if not r.get("issue_id") or r.get("variant") or (key is not None and r["key"] != key):
                continue
            n, inside = count_in(r["path"]), found.get(r["key"], 0)
            seen, listed = r["key"] in done, n is not None or inside > 0
            if key is None and (not listed or (seen and not reviewed)):
                continue
            s = series.get(r["comic_id"]) or {}
            i = info.get((r["comic_id"], r["issue_id"], r["annual"])) or {}
            out.append(dict(key=r["key"], name=os.path.basename(r["path"]), path=r["path"], covers=n, inside=inside, listed=listed, reviewed=seen,
                            comic_id=r["comic_id"], issue_id=r["issue_id"], annual=bool(r["annual"]),
                            series=s.get("name") or "", year=s.get("year"), number=i.get("number")))
        return sorted(out, key=lambda f: (f["series"].lower(), f["year"] or "", reader_mod._natural(str(f["number"] or ""))))

    def _reviewed(self) -> set:
        """Keys seen to: nothing to save, or saved in a batch that hasn't been undone."""
        return self.cat.extra_covers_done()

    def pages(self, key) -> dict:
        row, n = self._row(key)
        names = self.reader.pages(row["path"])
        dc = (self.cat.comics_info().get(row["comic_id"]) or {}).get("publisher") == "DC Comics"
        called = []
        if self.cover_names is not None and not row.get("annual"):
            i = self.cat.issue_info().get((row["comic_id"], row["issue_id"], row["annual"])) or {}
            called = self.cover_names.names(row["comic_id"], i.get("number"))
        ticked = likely(names, n, dc and row.get("kind") == "digital")
        return {"names": called, "pages": len(names), "likely": ticked,
                "show": min(len(names), max((n or 0) + SHOW_MORE, 6, *(t + 2 for t in ticked)))}

    def progress(self):
        """How far the look inside the library's comics has got: {checked, total}, or None without one."""
        return self.finder.progress() if self.finder is not None else None

    def page(self, key, n) -> tuple:
        return self.reader.page(self._row(key)[0]["path"], n)

    def save(self, key, picks) -> dict:
        """Copy the picked pages ([{n, name}]) into Variants: {saved, skipped: [why], batch}. ValueError for bad
        picks or too little room."""
        row, _count = self._row(key)
        total = len(self.reader.pages(row["path"]))
        if not isinstance(picks, list) or not picks:
            raise ValueError("Tick at least one page")
        items = []
        for p in picks:
            n = p.get("n") if isinstance(p, dict) else None
            name = p.get("name", "") if isinstance(p, dict) else None
            if type(n) is not int or not 0 <= n < total or not isinstance(name or "", str):
                raise ValueError("Expected pages like {n: 1, name: \"Kubert\"}")
            data, ctype = self.reader.page(row["path"], n)
            size = library._size(data[:library.HEAD])
            ext = next((e for e, t in reader_mod.CTYPES.items() if t == ctype), "jpg")
            items.append(dict(data=data, ext="." + ext, height=size[1] if size else None))
            items[-1]["label"] = cover_label(name)
        used = 1
        for it in items:
            if it["label"] is None:
                used += 1
                it["label"] = "Extra Cover %d Variant" % used
        if self.free(os.path.dirname(row["path"])) < sum(len(i["data"]) for i in items) + SPARE:
            raise ValueError("There isn't enough free space on the library's drive")
        out = self.filer.save_covers(row, items)
        if out["batch"] or not out["failed"]:
            self.cat.extra_covers_mark(key, out["batch"])
        return out

    def dismiss(self, key, done: bool) -> None:
        self._row(key)
        if done:
            self.cat.extra_covers_mark(key, None)
        else:
            self.cat.extra_covers_unmark(key)


def cover_label(name):
    """A cover's name as its file says it ("Kubert Variant"), or None when it wasn't given one."""
    s = re.sub(r"\s+", " ", re.sub(r'[()\[\]<>:"/\\|?*\x00-\x1f]+', "", name or "")).strip(" .")[:60].strip()
    s = re.sub(r"(?:\s*\bvariant(?:\s+covers?)?(?:\s+only)?|\s+cover|(?:^|\s+)covers?\s+only)$", "", s, flags=re.I).strip(" .-")
    return s + " Variant" if s else None
