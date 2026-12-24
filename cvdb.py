"""SQL for ComicVine's credits in the app database (the cv_* tables): who worked on, and appears in, which series."""
import re
import sqlite3

import store

_LIKE_SPECIAL = re.compile(r"([\\%_])")
KINDS = ("person", "character", "team", "location", "concept", "object")


class CvStore:
    def __init__(self, db_path: str):
        self.db_path = db_path

    def _conn(self):
        return store.open_db(self.db_path)

    def _read(self, fn):
        c = self._conn()
        try:
            return fn(c)
        finally:
            c.close()

    def _write(self, fn):
        """fn(c) in one transaction: all of it happens or none of it."""
        c = self._conn()
        try:
            with c:
                return fn(c)
        finally:
            c.close()

    @staticmethod
    def touch_entities(c, rows) -> None:
        """Make sure each (kind, entity_id, name) is known. An unknown entity gets just its name (fetched_at stays
        null); a known one is renamed only while it has never been fetched, so a fetched entity's details stay as
        they are. The same entity twice in rows is stored once."""
        c.executemany(
            "insert into cv_entity (kind, entity_id, name) values (?, ?, ?) "
            "on conflict (kind, entity_id) do update set name = coalesce(excluded.name, cv_entity.name) "
            "where cv_entity.fetched_at is null", [(k, str(i), n) for k, i, n in rows])

    # ---------- the volume pass ----------

    def save_volume_credits(self, volume_id: str, credits: dict, now: float) -> None:
        """Replace this volume's credit rows with credits ({kind: [{"entity_id", "name", "count"}]}) and mark the
        volume fetched."""
        volume_id = str(volume_id)

        def w(c):
            c.execute("delete from cv_volume_credit where volume_id = ?", (volume_id,))
            for kind, items in credits.items():
                self.touch_entities(c, [(kind, it["entity_id"], it.get("name")) for it in items])
                c.executemany("insert into cv_volume_credit (volume_id, kind, entity_id, count) values (?, ?, ?, ?) "
                              "on conflict do nothing",
                              [(volume_id, kind, str(it["entity_id"]), int(it.get("count") or 0)) for it in items])
            c.execute("insert into cv_volume_fetch (volume_id, fetched_at, cv_error) values (?, ?, null) "
                      "on conflict (volume_id) do update set fetched_at = excluded.fetched_at, cv_error = null",
                      (volume_id, now))
        self._write(w)

    def volume_failed(self, volume_id: str, now: float, message: str) -> None:
        """Note a failed fetch (its time and message); the volume's earlier credits are kept."""
        self._write(lambda c: c.execute(
            "insert into cv_volume_fetch (volume_id, fetched_at, cv_error) values (?, ?, ?) "
            "on conflict (volume_id) do update set fetched_at = excluded.fetched_at, cv_error = excluded.cv_error",
            (str(volume_id), now, message)))

    def volume_fetches(self) -> dict:
        """{volume_id: (fetched_at, cv_error)}"""
        return self._read(lambda c: {v: (at, err) for v, at, err in c.execute(
            "select volume_id, fetched_at, cv_error from cv_volume_fetch")})

    def library_series(self) -> list:
        """[(comic_id, name)] for every series, in comic_id order."""
        return self._read(lambda c: [(i, n) for i, n in c.execute("select comic_id, name from series order by comic_id")])

    # ---------- reading ----------

    def entity_series(self, kind: str, entity_id: str) -> list:
        """The library's series this entity is credited in, most issues first."""
        return self._read(lambda c: [
            {"comic_id": i, "name": n, "year": y, "count": cnt or 0} for i, n, y, cnt in c.execute(
                "select s.comic_id, s.name, s.year, v.count from cv_volume_credit v "
                "join series s on s.comic_id = v.volume_id where v.kind = ? and v.entity_id = ? "
                "order by v.count desc, s.name, s.comic_id", (kind, str(entity_id)))])

    def series_credits(self, comic_id: str, top: int = 6) -> dict:
        """A series' top people and characters by issue count."""
        def q(c):
            out = {}
            for key, kind in (("people", "person"), ("characters", "character")):
                out[key] = [{"entity_id": i, "name": n or "", "count": cnt or 0} for i, n, cnt in c.execute(
                    "select v.entity_id, e.name, v.count from cv_volume_credit v "
                    "left join cv_entity e on e.kind = v.kind and e.entity_id = v.entity_id "
                    "where v.volume_id = ? and v.kind = ? order by v.count desc, e.name, v.entity_id limit ?",
                    (str(comic_id), kind, top))]
            return out
        return self._read(q)

    def search_names(self, q: str, kind: str, limit: int = 20) -> list:
        """Entities of this kind whose name contains q (any case, wildcards taken literally): names starting with
        q first, then the most issues in the library, then by name."""
        esc = _LIKE_SPECIAL.sub(r"\\\1", q)

        def run(c):
            return [{"kind": k, "entity_id": i, "name": n, "issue_count": ic, "library_count": lc, "fetched": bool(f)}
                    for k, i, n, ic, lc, f in c.execute(
                        "select e.kind, e.entity_id, e.name, e.issue_count, coalesce(sum(v.count), 0) as lib, "
                        "e.fetched_at is not null from cv_entity e "
                        "left join cv_volume_credit v on v.kind = e.kind and v.entity_id = e.entity_id "
                        "where e.kind = ? and e.name like ? escape '\\' "
                        "group by e.kind, e.entity_id "
                        "order by e.name like ? escape '\\' desc, lib desc, e.name, e.entity_id limit ?",
                        (kind, "%" + esc + "%", esc + "%", limit))]
        return self._read(run)
