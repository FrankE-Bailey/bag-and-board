"""Replace single issues with the trade that holds them, or a trade with its single issues.

Nothing goes until what replaces it is on the shelf and sound. Whole issues only (collected.py); files go to the Recycle
Bin with an undo record, and what's replaced is marked Skipped so it isn't fetched again. Variant covers stay."""
import os
import threading

import collected
import gcd
import store
from remover import _inside, _key

KNOWN = 0.6  # the share of a trade's pages the database must trace to single issues before the trade can go: well-recorded
#              ones come to 0.7-0.9 (covers and credits are the rest), badly recorded ones to 0.0-0.4
SHORT = 0.7  # a trade's file with fewer than this share of the book's pages isn't the whole book


class SwapRefused(ValueError):
    pass


class Swapper:
    def __init__(self, cat, lib, journal, roots, busy, books, editor, damaged=lambda path: False, feed=None):
        """books: collected.Books; editor: editing.Editor; the rest as in remover.SeriesRemover."""
        self.cat, self.lib, self.journal, self.roots, self.busy = cat, lib, journal, roots, busy
        self.books, self.editor, self.damaged, self.feed = books, editor, damaged, feed
        self._lock = threading.Lock()

    def _q(self, sql, args=()):
        c = store.open_db(self.cat.path)
        try:
            return c.execute(sql, args).fetchall()
        finally:
            c.close()

    # --- what could go
    def plan(self, cid) -> dict:
        """{way: "trades"|"issues" (what the series' files would be replaced with), busy, books, kept}: each book with the
        files that would go, and `problem` when it can't replace them yet."""
        r = self._q("select format from series where comic_id = ?", (cid,))
        if not r:
            raise KeyError(cid)
        whole = r[0][0] not in collected.FORMATS
        out = dict(way="trades" if whole else "issues", busy=bool(self.busy(cid)), kept=[])
        files, numbers = self._files(cid)
        out["books"] = self._to_trades(cid, files, numbers, out) if whole else self._to_issues(cid, files, numbers)
        return out

    def _files(self, cid):
        """The series' own files, no variants, each with every issue it holds; and issue_id -> number."""
        numbers = dict(self._q("select issue_id, number from issues where comic_id = ? and annual = 0 and deleted = 0", (cid,)))
        held = {}
        for key, c2, iid, annual in self._q("select key, comic_id, issue_id, annual from bundles where key in "
                                            "(select key from files where comic_id = ?)", (cid,)):
            held.setdefault(key, set()).add(iid if c2 == cid and not annual else None)  # None: something of another series
        files = [dict(key=f["key"], path=f["path"], bytes=f.get("size") or 0, issues=held.get(f["key"], set()) | {f["issue_id"]})
                 for f in self.lib.rows_for(cid) if f.get("issue_id") and not f.get("annual") and not f.get("variant")]
        for f in files:
            mine = sorted((str(numbers[i]) for i in f["issues"] if i in numbers), key=collected._order)
            f["number"] = mine[0] if len(mine) == 1 else "%s-%s" % (mine[0], mine[-1]) if mine else ""
        return files, numbers

    @staticmethod
    def _lacking(o):
        """Why a trade can't go yet, or None."""
        if not o["pages"] or o["known"] < KNOWN * o["pages"]:
            return "The Grand Comics Database says where only %d of about %d pages come from, so there's no telling whether you have it all" % (o["known"], o["pages"])
        gone = sum(not x["here"] for x in o["issues"])
        if gone:
            return "%d issue%s of it %s here yet" % (gone, "" if gone == 1 else "s", "isn't" if gone == 1 else "aren't")
        if o["own"]:
            return "It has %d page%s of comics that aren't in any single issue" % (o["own"], "" if o["own"] == 1 else "s")
        return None

    def _wrong(self, key, pages):
        """What's wrong with a trade's file, or None."""
        r = self._q("select f.path, p.pages from files f left join page_counts p on p.key = f.key where f.key = ?", (key,))
        if not r or not os.path.isfile(r[0][0]):
            return "The trade's file isn't there right now"
        if self.damaged(r[0][0]):
            return "The trade's file is damaged"
        if pages and r[0][1] and r[0][1] < SHORT * pages:
            return "The trade's file has only %d of about %d pages" % (r[0][1], pages)
        return None

    def _to_trades(self, cid, files, numbers, out) -> list:
        books, used = [], set()
        for b in self.books.of(cid)["books"]:
            if not b["have"] or b["have"]["format"] not in collected.FORMATS:
                continue
            inside = set(b["issues"])
            mine = [f for f in files if f["issues"] <= inside and f["key"] != b["have"]["key"] and f["key"] not in used]
            problem = self._wrong(b["have"]["key"], b["pages"])
            if not problem:
                used |= {f["key"] for f in mine}
            books.append(dict(id=b["id"], name=b["name"], number=b["number"], title=b["title"], have=b["have"], problem=problem,
                              files=self._shown(mine), bytes=sum(f["bytes"] for f in mine)))
        out["kept"] = [f["number"] for f in sorted(files, key=lambda f: collected._order(f["number"])) if f["key"] not in used]
        return books

    def _to_issues(self, cid, files, numbers) -> list:
        books = []
        for iid, ids in self.books.own(cid).items():
            mine = [f for f in files if f["issues"] == {iid}]
            for i in ids:
                o = self.books.originals(i, cid)
                if not mine or not o or not o["issues"]:
                    continue
                for x in o["issues"]:
                    x["here"] = any(os.path.isfile(p) and not self.damaged(p) for p in x.pop("paths"))
                books.append(dict(id=i, number=numbers.get(iid), issues=o["issues"], files=self._shown(mine), bytes=sum(f["bytes"] for f in mine),
                                  problem=self._lacking(o)))
                break
        return books

    @staticmethod
    def _shown(files) -> list:
        return [dict(key=f["key"], name=os.path.basename(f["path"]), number=f["number"], bytes=f["bytes"])
                for f in sorted(files, key=lambda f: collected._order(f["number"]))]

    def ready(self) -> list:
        """The replacements asked for (swap_get) that can go ahead now."""
        out = []
        for cid, name in self._q("select distinct w.comic_id, s.name from swaps w join series s on s.comic_id = w.comic_id order by s.name"):
            asked = {b for b, in self._q("select book from swaps where comic_id = ?", (cid,))}
            p = self.plan(cid)
            if not p["busy"] and any(b["id"] in asked and b["files"] and not b["problem"] for b in p["books"]):
                out.append(dict(comic_id=cid, name=name, way=p["way"]))
        return out

    # --- doing it
    def run(self, cid, keys) -> dict:
        """Send these files to the Recycle Bin and mark their issues Skipped. Worked out afresh, so only files that can
        still go do: {recycled, bytes, problems}."""
        with self._lock:
            p = self.plan(cid)
            if p["busy"]:
                raise SwapRefused("A download for this series hasn't been filed yet; let it finish first")
            fine = {f["key"] for b in p["books"] if not b["problem"] for f in b["files"]}
            keys = set(keys)
            if not keys or not keys <= fine:
                raise SwapRefused("Something has changed since; look at the list again")
            files = [f for f in self._files(cid)[0] if f["key"] in keys]
            roots = [_key(r) for r in self.roots()]
            for f in files:
                if not _inside(f["path"], roots):
                    raise SwapRefused("%s isn't inside a library folder; nothing was changed" % f["path"])
            name = self._q("select name from series where comic_id = ?", (cid,))[0][0]
            batch = self.journal.batch("replace", "Replaced %d file%s of %s with %s" % (
                len(files), "" if len(files) == 1 else "s", name, "trades" if p["way"] == "trades" else "single issues"))
            gone, problems = [], []
            for f in files:
                try:
                    if os.path.exists(f["path"]):
                        self.journal.recycle(batch, f["path"])
                    gone.append(f)
                except Exception as e:  # noqa: BLE001 - the Recycle Bin's own failures too; the rest still go
                    problems.append("Couldn't send %s to the Recycle Bin: %s" % (f["path"], e))
            self.lib.forget([f["key"] for f in gone])
            if gone:
                self.editor.set_issues(cid, [(i, 0) for f in gone for i in sorted(f["issues"])], "Skipped")
            self.lib.wake()
            if self.feed is not None:
                self.feed.add("library", "%s: %d file%s replaced with %s, to the Recycle Bin" % (
                    name, len(gone), "" if len(gone) == 1 else "s", "trades" if p["way"] == "trades" else "single issues"),
                    level="error" if problems else "info")
            return dict(recycled=len(gone), bytes=sum(f["bytes"] for f in gone), problems=problems)
