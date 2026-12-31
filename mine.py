"""What the person thinks of a comic: stars, tags of their own and a note, on an issue or on a whole series (issue_id "").
Kept when a series is taken out of the library, like the diary, so it's there again if the series comes back."""
import json
import re
import time

import store

TAG_MAX, TAGS_MOST, NOTE_MAX = 40, 30, 5000
KEEP = object()  # leave it as it is


class MineError(Exception):
    pass


def _stars(v):
    if v is not None and (type(v) is not int or not 1 <= v <= 5):
        raise MineError("Stars go from 1 to 5")
    return v


def _tags(v, known) -> list:
    if not isinstance(v, list) or not all(isinstance(t, str) for t in v):
        raise MineError("Expected a list of tags")
    out = {}
    for t in v:
        t = re.sub(r"\s+", " ", t).strip()
        if len(t) > TAG_MAX:
            raise MineError("A tag can be %d letters at most" % TAG_MAX)
        if t:
            out.setdefault(t.casefold(), known.get(t.casefold(), t))
    if len(out) > TAGS_MOST:
        raise MineError("That's more than %d tags" % TAGS_MOST)
    return list(out.values())


def _note(v) -> str:
    if not isinstance(v, str) or len(v) > NOTE_MAX:
        raise MineError("A note can be %d letters at most" % NOTE_MAX)
    return v.strip()


class Mine:
    def __init__(self, db_path, clock=time.time):
        self.db_path, self.clock = db_path, clock

    def _q(self, fn, write=False):
        c = store.open_db(self.db_path)
        try:
            if write:
                with c:
                    return fn(c)
            return fn(c)
        finally:
            c.close()

    def series(self, comic_id) -> dict:
        """{series: what's said of the series itself or None, issues: {"issue_id:annual": {stars, tags, note}}}."""
        rows = self._q(lambda c: c.execute("select issue_id, annual, stars, tags, note from mine where comic_id = ?", (str(comic_id),)).fetchall())
        got = {(i, a): {"stars": s, "tags": json.loads(t), "note": n} for i, a, s, t, n in rows}
        return {"series": got.pop(("", 0), None), "issues": {"%s:%d" % k: v for k, v in got.items()}}

    def tags(self) -> list:
        """Every tag in use, by name, with how many things have it."""
        rows = self._q(lambda c: c.execute("select tag, count(*) from mine_tags group by tag").fetchall())
        return [{"tag": t, "count": n} for t, n in sorted(rows, key=lambda r: r[0].casefold())]

    def keep(self, comic_id, issue_id, annual, stars=KEEP, tags=KEEP, note=KEEP):
        """Change what's given and leave the rest; what is kept now, or None when nothing is left."""
        if stars is tags is note:
            raise MineError("Expected stars, tags or a note")
        k = (str(comic_id), str(issue_id), 1 if annual and issue_id else 0)

        def w(c):
            there = c.execute("select 1 from issues where comic_id = ? and issue_id = ? and annual = ?", k) if issue_id else \
                c.execute("select 1 from series where comic_id = ?", k[:1])
            if there.fetchone() is None:
                raise MineError("That comic isn't in the library")
            was = c.execute("select stars, tags, note from mine where comic_id = ? and issue_id = ? and annual = ?", k).fetchone()
            now = {"stars": was[0], "tags": json.loads(was[1]), "note": was[2]} if was else {"stars": None, "tags": [], "note": ""}
            if stars is not KEEP:
                now["stars"] = _stars(stars)
            if tags is not KEEP:
                now["tags"] = _tags(tags, {r[0].casefold(): r[0] for r in c.execute("select distinct tag from mine_tags")})
            if note is not KEEP:
                now["note"] = _note(note)
            c.execute("delete from mine_tags where comic_id = ? and issue_id = ? and annual = ?", k)
            if not any(now.values()):
                c.execute("delete from mine where comic_id = ? and issue_id = ? and annual = ?", k)
                return None
            c.execute("insert or replace into mine (comic_id, issue_id, annual, stars, tags, note, at) values (?, ?, ?, ?, ?, ?, ?)",
                      k + (now["stars"], json.dumps(now["tags"]), now["note"], self.clock()))
            c.executemany("insert into mine_tags (comic_id, issue_id, annual, tag) values (?, ?, ?, ?)", [k + (t,) for t in now["tags"]])
            return now
        return self._q(w, write=True)
