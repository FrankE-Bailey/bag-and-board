"""Key issues: a comic where someone first appears who then turns up often. The person's copy of the Grand Comics Database
(gcd.py) notes first appearances, of everyone down to the doorman, so only somebody with OFTEN stories or more counts."""
import logging
import os
import re
import sqlite3

import catalogue
import gcd
import store

log = logging.getLogger(__name__)
OFTEN = 30  # stories. On a library of 21,000 comics this makes 1 in 65 a key; 10 would add many nobody knows
MOST = 5000  # stories counted at most
LATE = 1  # years after GCD's own year for somebody that a plain "introduction" is still believed: later it's a slip, or a reprint
_FIRST = re.compile(r"\bintroduction\b|\bfirst (full )?appearance\b", re.I)
_UNREAL = re.compile(r"\b(dream|flashback|vision|hallucination|illusion|introduction to|mentions?|as a team|corpse)\b", re.I)
_PLAIN = re.compile(r"\b(introduction|first appearance|villain|antagonist|guest|cameo|supporting|featured|unnamed|not named|origin|death|dies)\b|[\s,;.]+", re.I)


def first(note) -> tuple:
    """(whether the note says somebody first appears here, what it says beyond that)."""
    note = re.sub(r"[,;]?\s*also (origin )?in flashback\b", "", re.sub(r"\s+", " ", note or "")).strip()
    if not _FIRST.search(note) or _UNREAL.search(note):
        return False, ""
    note = re.sub(r",? ?see notes?$", "", note)
    return True, re.sub(r"^(introduction|first appearance)\b[,;]? ?", "", note, flags=re.I)[:80] if _PLAIN.sub("", note) else ""


def _same(a, b) -> bool:
    """Two names of one person: each says who the other is ("Mystique", also "Raven Darkholme")."""
    return a["name"].lower() in b["also"].lower() and b["name"].lower() in a["also"].lower()


class Keys:
    def __init__(self, db_path, cat):
        self.db_path, self.cat = db_path, cat

    def run_once(self) -> int:
        """Read the series that are new, or have more issues, since they were last read: how many."""
        path = self.cat.settings_get(gcd.SETTING, "") or ""
        if not path or not os.path.isfile(path):
            return 0
        copy, c = gcd.mark(path), store.open_db(self.db_path)
        try:
            todo = []
            for cid, sid, n, was in c.execute(
                    "select g.comic_id, g.gcd_id, (select count(*) from issues i where i.comic_id = g.comic_id), d.mark "
                    "from gcd_series g left join gcd_keys_done d on d.comic_id = g.comic_id where g.gcd_id is not null").fetchall():
                mark = "%s:%d:%d:%d.3" % (copy, sid, n, OFTEN)
                if mark != was:
                    todo.append((cid, sid, mark))
            if not todo:
                return 0
            g, often = gcd._open(path), {}
            try:
                for i in range(0, len(todo), gcd.BATCH):
                    ready = [(cid, mark, self._read(g, c, cid, sid, often)) for cid, sid, mark in todo[i:i + gcd.BATCH]]
                    with c:
                        for cid, mark, rows in ready:
                            if c.execute("select 1 from series where comic_id = ?", (cid,)).fetchone() is None:
                                continue  # taken out meanwhile
                            c.execute("delete from gcd_keys where comic_id = ?", (cid,))
                            c.executemany("insert into gcd_keys (comic_id, issue_id, who, said, stories) values (?, ?, ?, ?, ?)", [(cid,) + r for r in rows])
                            c.execute("insert or replace into gcd_keys_done (comic_id, mark) values (?, ?)", (cid, mark))
            finally:
                g.close()
            return len(todo)
        except sqlite3.Error as e:
            log.warning("GCD copy: first appearances couldn't be read: %s", e)
            return 0
        finally:
            c.close()

    @staticmethod
    def _read(g, c, cid, sid, often) -> list:
        """[(issue_id, who, said, stories)] of one series. often: how many stories each person met so far is in."""
        ids = {gcd._number(n): i for i, n in g.execute(
            "select id, number from gcd_issue where series_id = ? and +deleted = 0 and +variant_of_id is null order by id desc", (sid,))}
        out = []
        dates = {i: d for i, d in g.execute("select id, key_date from gcd_issue where series_id = ?", (sid,)) if d and d[:4].isdigit()}
        years = {i: int(d[:4]) for i, d in dates.items()}
        for iid, number in c.execute("select issue_id, number from issues where comic_id = ? and annual = 0 and deleted = 0", (cid,)).fetchall():
            gid, met = ids.get(gcd._number(number)), {}
            if gid is None:
                continue
            for who, name, also, born, note in g.execute(
                    "select ch.id, n.name, ch.disambiguation, ch.year_first_published, sc.notes from gcd_story s join gcd_story_character sc on sc.story_id = s.id "
                    "join gcd_character_name_detail n on n.id = sc.character_id join gcd_character ch on ch.id = n.character_id "
                    "where s.issue_id = ? and +s.deleted = 0 and +sc.deleted = 0 and +sc.notes <> ''", (gid,)):
                is_first, said = first(note)
                if not is_first or who in met or (born and not said and years.get(gid, 0) > born + LATE):
                    continue
                if born and not said and years.get(gid, 0) > born and Keys._before(g, who, dates[gid]):
                    continue
                if who not in often:
                    often[who] = g.execute("select count(*) from (select 1 from gcd_character_name_detail n join gcd_story_character sc "
                                           "on sc.character_id = n.id where n.character_id = ? limit ?)", (who, MOST)).fetchone()[0]
                if often[who] >= OFTEN:
                    met[who] = dict(name=name, also=also or "", said=said, stories=often[who])
            kept = []
            for x in sorted(met.values(), key=lambda x: -x["stories"]):
                if not any(_same(x, k) for k in kept):
                    kept.append(x)
            out += [(iid, x["name"], x["said"], x["stories"]) for x in kept]
        return out

    @staticmethod
    def _before(g, who, date) -> bool:
        """Whether somebody was in several comics dated before this one."""
        return g.execute("select count(*) from (select 1 from gcd_character_name_detail n join gcd_story_character sc on sc.character_id = n.id "
                         "join gcd_story s on s.id = sc.story_id join gcd_issue i on i.id = s.issue_id where n.character_id = ? and i.key_date <> '' "
                         "and i.key_date < ? and +sc.deleted = 0 limit 3)", (who, date)).fetchone()[0] == 3

    # --- what the pages ask for
    def of(self, comic_id) -> dict:
        """issue_id -> who first appears in it, the best known first."""
        out = {}
        for iid, who in self._q("select issue_id, " + _WHO + " from gcd_keys where comic_id = ? order by stories desc, rowid", (comic_id,)):
            out.setdefault(iid, []).append(who)
        return out

    def all(self) -> list:
        """Every key issue of the library's series, the best known first."""
        c = store.open_db(self.db_path)
        try:
            have = catalogue._ON_DISK if catalogue._indexed(c) else "issues.location is not null and issues.location <> ''"
            rows = c.execute("select k.comic_id, k.issue_id, " + _WHO + ", k.stories, issues.series_name, s.year, issues.number, issues.issue_date, "
                             "issues.status, " + have + " from gcd_keys k join issues on issues.issue_id = k.issue_id and issues.comic_id = k.comic_id "
                             "and issues.annual = 0 and issues.deleted = 0 join series s on s.comic_id = k.comic_id order by k.stories desc, k.rowid").fetchall()
        finally:
            c.close()
        out = {}
        for cid, iid, who, stories, series, year, number, date, status, held in rows:
            x = out.setdefault((cid, iid), dict(comic_id=cid, issue_id=iid, series=series, year=year, number=number, date=date, status=status,
                                                have=bool(held), stories=0, who=[]))
            x["who"].append(who)
            x["stories"] = max(x["stories"], stories)
        return sorted(out.values(), key=lambda x: (-x["stories"], x["series"] or "", x["date"] or ""))

    def _q(self, sql, args=()):
        c = store.open_db(self.db_path)
        try:
            return c.execute(sql, args).fetchall()
        finally:
            c.close()


_WHO = "who || case when said <> '' then ' (' || said || ')' else '' end"
