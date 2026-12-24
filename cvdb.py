"""SQL for ComicVine's credits in the app database (the cv_* tables): who worked on, and appears in, which series."""
import re
import sqlite3

import catalogue  # catalogue imports this module too; only its names are used, and only at call time
import store

_LIKE_SPECIAL = re.compile(r"([\\%_])")
KINDS = ("person", "character", "team", "location", "concept", "object")
ENTITY_COLS = ("kind", "entity_id", "name", "site_url", "image_url", "issue_count", "fetched_at", "date_last_updated",
               "cv_error")
STUB_COLS = ("volume_id", "volume_name", "number", "int_number", "cover_date", "name")
GROUPS = ("have", "wanted", "skipped")  # best first: an issue the catalogue holds twice takes its better row
# have by the catalogue's own record, before the library index has run
_HAVE_RECORDED = "(issues.status = 'Downloaded' or issues.status = 'Archived') and issues.location <> ''"
# a catalogue row that counts: an annual removed from its series doesn't
_COUNTS = "not (issues.annual = 1 and issues.deleted = 1)"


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

    # ---------- entities (Explore) ----------

    def save_entity(self, detail: dict, now: float) -> None:
        """Store a fetched person, character or team (ComicVine.entity's dict): its row, its full issue list (an id
        listed twice is stored once) and, by name only, the story arcs it is credited in."""
        kind, eid = detail["kind"], str(detail["entity_id"])

        def w(c):
            c.execute(
                "insert into cv_entity (kind, entity_id, name, site_url, image_url, issue_count, date_last_updated, "
                "fetched_at, cv_error) values (?, ?, ?, ?, ?, ?, ?, ?, null) on conflict (kind, entity_id) do update "
                "set name = excluded.name, site_url = excluded.site_url, image_url = excluded.image_url, "
                "issue_count = excluded.issue_count, date_last_updated = excluded.date_last_updated, "
                "fetched_at = excluded.fetched_at, cv_error = null",
                (kind, eid, detail.get("name"), detail.get("site_url"), detail.get("image_url"),
                 int(detail.get("issue_count") or 0), detail.get("date_last_updated"), now))
            c.execute("delete from cv_entity_issue where kind = ? and entity_id = ?", (kind, eid))
            c.executemany("insert or ignore into cv_entity_issue (kind, entity_id, issue_id) values (?, ?, ?)",
                          [(kind, eid, str(i)) for i in detail.get("issue_ids") or []])
            self.touch_entities(c, [("arc", a["entity_id"], a.get("name")) for a in detail.get("arcs") or []])
        self._write(w)

    def entity_failed(self, kind: str, entity_id: str, now: float, message: str) -> None:
        """Note a failed fetch's (redacted) message. fetched_at stays the time of the last good fetch, so what was
        fetched before, and how old it is, still show; now is taken for symmetry with volume_failed."""
        self._write(lambda c: c.execute(
            "insert into cv_entity (kind, entity_id, cv_error) values (?, ?, ?) "
            "on conflict (kind, entity_id) do update set cv_error = excluded.cv_error", (kind, str(entity_id), message)))

    def save_names(self, rows: list, now: float) -> None:
        """Keep ComicVine search results ({kind, entity_id, name, issue_count, image_url}) so the local search finds
        them next time. An entity that has been fetched keeps its own details."""
        def w(c):
            self.touch_entities(c, [(r["kind"], r["entity_id"], r.get("name")) for r in rows])
            c.executemany("update cv_entity set issue_count = ?, image_url = coalesce(?, image_url) "
                          "where kind = ? and entity_id = ? and fetched_at is null",
                          [(int(r.get("issue_count") or 0), r.get("image_url"), r["kind"], str(r["entity_id"]))
                           for r in rows])
        self._write(w)

    def entity(self, kind: str, entity_id: str):
        def q(c):
            r = c.execute("select %s, (select count(*) from cv_entity_issue i where i.kind = e.kind "
                          "and i.entity_id = e.entity_id) from cv_entity e where kind = ? and entity_id = ?"
                          % ", ".join(ENTITY_COLS), (kind, str(entity_id))).fetchone()
            return None if r is None else dict(zip(ENTITY_COLS + ("listed",), r))
        return self._read(q)

    def entity_groups(self, kind: str, entity_id: str) -> dict:
        """The entity's ComicVine issues sorted against the catalogue: have, wanted and skipped rows (each by series
        name, then number) and the ids it doesn't hold ("missing", with a stub once fetched). All joins on
        cv_entity_issue, so a list of thousands of issues never becomes an IN (...) list."""
        eid = str(entity_id)

        def q(c):
            have = catalogue._ON_DISK if catalogue._indexed(c) else _HAVE_RECORDED
            rows = c.execute(
                "select ei.issue_id, issues.comic_id, issues.series_name, s.year, issues.number, issues.int_number, "
                "issues.annual, issues.issue_date, issues.status, %s, "
                "exists (select 1 from cv_issue_details d where d.issue_id = ei.issue_id), %s "
                "from cv_entity_issue ei "
                "left join issues on issues.issue_id = ei.issue_id and %s "
                "left join series s on s.comic_id = issues.comic_id "
                "left join cv_issue_stub st on st.issue_id = ei.issue_id "
                "where ei.kind = ? and ei.entity_id = ?"
                % ("issues.comic_id is not null and " + have, ", ".join("st." + k for k in STUB_COLS) +
                   ", st.issue_id is not null", _COUNTS), (kind, eid)).fetchall()
            roles = {}
            if kind == "person":
                for iid, role in c.execute(
                        "select cr.issue_id, cr.role from cv_entity_issue ei join cv_issue_credit cr "
                        "on cr.issue_id = ei.issue_id and cr.kind = ei.kind and cr.entity_id = ei.entity_id "
                        "where ei.kind = ? and ei.entity_id = ? and cr.role <> ''", (kind, eid)):
                    roles.setdefault(iid, set()).add(role)
            return rows, roles
        rows, roles = self._read(q)
        best, missing = {}, {}
        for r in rows:
            iid, cid, series, year, number, int_number, annual, idate, status, have, detailed = r[:11]
            if cid is None:
                missing[iid] = dict(zip(STUB_COLS, r[11:17])) if r[17] else None
                continue
            group = "have" if have else "wanted" if catalogue._meaning(status) == "Wanted" else "skipped"
            row = {"issue_id": iid, "comic_id": cid, "series": series, "year": year, "number": number,
                   "int_number": int_number, "annual": bool(annual), "issue_date": idate,
                   "roles": sorted(roles.get(iid, ())) if detailed else None}
            rank = (GROUPS.index(group), bool(annual), cid)
            if iid not in best or rank < best[iid][0]:
                best[iid] = (rank, group, row)
        out = {g: [] for g in GROUPS}
        for _, group, row in best.values():
            out[group].append(row)
        for g in GROUPS:
            out[g].sort(key=lambda x: ((x["series"] or "").casefold(), x["int_number"] or 0, x["annual"],
                                       x["comic_id"], x["issue_id"]))
        out["missing"] = [{"issue_id": i, "stub": st} for i, st in sorted(
            missing.items(), key=lambda kv: (kv[1] is None, ((kv[1] or {}).get("volume_name") or "").casefold(),
                                             (kv[1] or {}).get("int_number") or 0, kv[0]))]
        return out

    def save_stubs(self, stubs: list, now: float) -> None:
        """Keep short records ({issue_id, volume_id, volume_name, number, int_number, cover_date, name}) for issues
        outside the catalogue."""
        self._write(lambda c: c.executemany(
            "insert into cv_issue_stub (issue_id, %s, fetched_at) values (?, %s, ?) on conflict (issue_id) do update "
            "set %s, fetched_at = excluded.fetched_at" % (", ".join(STUB_COLS), ", ".join("?" * len(STUB_COLS)),
                                                          ", ".join("%s = excluded.%s" % (k, k) for k in STUB_COLS)),
            [(str(s["issue_id"]),) + tuple(s.get(k) for k in STUB_COLS) + (now,) for s in stubs]))

    def missing_without_stub(self, kind: str, entity_id: str) -> list:
        """The entity's issue ids that the catalogue doesn't hold and that have no stub yet."""
        return self._read(lambda c: [r[0] for r in c.execute(
            "select ei.issue_id from cv_entity_issue ei where ei.kind = ? and ei.entity_id = ? "
            "and not exists (select 1 from issues where issues.issue_id = ei.issue_id and %s) "
            "and not exists (select 1 from cv_issue_stub st where st.issue_id = ei.issue_id) "
            "order by length(ei.issue_id), ei.issue_id" % _COUNTS, (kind, str(entity_id)))])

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
