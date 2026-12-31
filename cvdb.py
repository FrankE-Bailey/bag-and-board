"""SQL for ComicVine's credits in the app database (the cv_* tables): who worked on, and appears in, which series."""
import issue_info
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


def comicvine_fields() -> int:
    """The issue fields version a complete detail row has (comicvine imports nothing from here)."""
    import comicvine
    return comicvine.FIELDS_VERSION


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

        about = credits.get("about")

        def w(c):
            c.execute("delete from cv_volume_credit where volume_id = ?", (volume_id,))
            if about is not None:
                c.execute("insert into cv_volume_about (volume_id, deck, description, fetched_at) values (?, ?, ?, ?) "
                          "on conflict (volume_id) do update set deck = excluded.deck, "
                          "description = excluded.description, fetched_at = excluded.fetched_at",
                          (volume_id, about.get("deck"), about.get("description"), now))
            for kind, items in credits.items():
                if kind == "about":
                    continue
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

    def volume_about(self, volume_id: str):
        """A volume's own {"deck", "description"} as ComicVine sent them, or None if not fetched yet."""
        r = self._read(lambda c: c.execute("select deck, description from cv_volume_about where volume_id = ?",
                                           (str(volume_id),)).fetchone())
        return {"deck": r[0], "description": r[1]} if r else None

    def volumes_with_about(self) -> set:
        return self._read(lambda c: {r[0] for r in c.execute("select volume_id from cv_volume_about")})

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
            if detail.get("first_issue_id"):  # the entity's own word beats what an issue's details say
                c.execute("insert into cv_first_appearance (kind, entity_id, issue_id, source) values (?, ?, ?, 'entity') "
                          "on conflict (kind, entity_id) do update set issue_id = excluded.issue_id, source = 'entity'",
                          (kind, eid, str(detail["first_issue_id"])))
        self._write(w)

    def entity_failed(self, kind: str, entity_id: str, now: float, message: str) -> None:
        """Note a failed fetch's (redacted) message. fetched_at stays the time of the last good fetch, so what was
        fetched before, and how old it is, still show; now is taken for symmetry with volume_failed."""
        self._write(lambda c: c.execute(
            "insert into cv_entity (kind, entity_id, cv_error) values (?, ?, ?) "
            "on conflict (kind, entity_id) do update set cv_error = excluded.cv_error", (kind, str(entity_id), message)))

    def save_names(self, rows: list, now: float) -> None:
        """Keep ComicVine search results ({kind, entity_id, name, issue_count, image_url}) so the local search finds
        them next time. An entity that has been fetched keeps its own details. An unknown count (None: ComicVine gives
        none for people, teams and arcs) is kept unknown, not 0."""
        def w(c):
            self.touch_entities(c, [(r["kind"], r["entity_id"], r.get("name")) for r in rows])
            c.executemany("update cv_entity set issue_count = ?, image_url = coalesce(?, image_url) "
                          "where kind = ? and entity_id = ? and fetched_at is null",
                          [(int(r["issue_count"]) if r.get("issue_count") else None, r.get("image_url"), r["kind"],
                            str(r["entity_id"]))
                           for r in rows])
        self._write(w)

    def entity(self, kind: str, entity_id: str):
        def q(c):
            r = c.execute("select %s, (select count(*) from cv_entity_issue i where i.kind = e.kind "
                          "and i.entity_id = e.entity_id) from cv_entity e where kind = ? and entity_id = ?"
                          % ", ".join(ENTITY_COLS), (kind, str(entity_id))).fetchone()
            return None if r is None else dict(zip(ENTITY_COLS + ("listed",), r))
        return self._read(q)

    def _member_rows(self, c, source: str, params: tuple):
        """One row per issue id that source (a select giving issue_id and position) lists, joined to the
        catalogue's issues (with their series and whether they are held), the stored details and the stubs. All
        joins, so a list of thousands of issues never becomes an IN (...) list. Shared by entity groups, arcs
        and firsts, so they all sort an issue the same way."""
        have = catalogue._ON_DISK if catalogue._indexed(c) else _HAVE_RECORDED
        return c.execute(
            "select ei.issue_id, issues.comic_id, issues.series_name, s.year, issues.number, issues.int_number, "
            "issues.annual, issues.issue_date, issues.status, %s, "
            "exists (select 1 from cv_issue_details d where d.issue_id = ei.issue_id), ei.position, %s "
            "from (%s) ei "
            "left join issues on issues.issue_id = ei.issue_id and %s "
            "left join series s on s.comic_id = issues.comic_id "
            "left join cv_issue_stub st on st.issue_id = ei.issue_id"
            % ("issues.comic_id is not null and " + have, ", ".join("st." + k for k in STUB_COLS) +
               ", st.issue_id is not null", source, _COUNTS), params).fetchall()

    @staticmethod
    def _sort_rows(rows, roles=None):
        """(best, missing) from _member_rows: best maps an issue id to (rank, group, row) for the catalogue row that
        counts most (an issue the catalogue holds twice takes its better one), missing maps the ids it doesn't hold
        to their stub (or None)."""
        best, missing = {}, {}
        for r in rows:
            iid, cid, series, year, number, int_number, annual, idate, status, have, detailed, position = r[:12]
            if cid is None:
                missing[iid] = (dict(zip(STUB_COLS, r[12:18])) if r[18] else None, position)
                continue
            group = "have" if have else "wanted" if catalogue._meaning(status) == "Wanted" else "skipped"
            row = {"issue_id": iid, "comic_id": cid, "series": series, "year": year, "number": number,
                   "int_number": int_number, "annual": bool(annual), "issue_date": idate,
                   "roles": None if roles is None or not detailed else sorted(roles.get(iid, ())),
                   "position": position}
            rank = (GROUPS.index(group), bool(annual), cid)
            if iid not in best or rank < best[iid][0]:
                best[iid] = (rank, group, row)
        return best, missing

    def entity_groups(self, kind: str, entity_id: str) -> dict:
        """The entity's ComicVine issues sorted against the catalogue: have, wanted and skipped rows (each by series
        name, then number) and the ids it doesn't hold ("missing", with a stub once fetched)."""
        eid = str(entity_id)

        def q(c):
            rows = self._member_rows(c, "select issue_id, null as position from cv_entity_issue "
                                        "where kind = ? and entity_id = ?", (kind, eid))
            roles = {}
            if kind == "person":
                for iid, role in c.execute(
                        "select cr.issue_id, cr.role from cv_entity_issue ei join cv_issue_credit cr "
                        "on cr.issue_id = ei.issue_id and cr.kind = ei.kind and cr.entity_id = ei.entity_id "
                        "where ei.kind = ? and ei.entity_id = ? and cr.role <> ''", (kind, eid)):
                    roles.setdefault(iid, set()).add(role)
            return rows, roles
        rows, roles = self._read(q)
        best, missing = self._sort_rows(rows, roles)
        out = {g: [] for g in GROUPS}
        for _, group, row in best.values():
            row.pop("position")
            out[group].append(row)
        for g in GROUPS:
            out[g].sort(key=lambda x: ((x["series"] or "").casefold(), x["int_number"] or 0, x["annual"],
                                       x["comic_id"], x["issue_id"]))
        out["missing"] = [{"issue_id": i, "stub": st} for i, (st, _) in sorted(
            missing.items(), key=lambda kv: (kv[1][0] is None, ((kv[1][0] or {}).get("volume_name") or "").casefold(),
                                             (kv[1][0] or {}).get("int_number") or 0, kv[0]))]
        return out

    # ---------- story arcs and first appearances (Explore) ----------

    def save_arc(self, arc: dict, now: float) -> None:
        """Store a fetched story arc (ComicVine.story_arc's dict): its row and its issues at positions 0..n-1 in
        ComicVine's order (an id listed twice keeps its first position). Its image and link, if known, stay."""
        aid = str(arc["arc_id"])

        def w(c):
            c.execute(
                "insert into cv_entity (kind, entity_id, name, issue_count, fetched_at, cv_error) "
                "values ('arc', ?, ?, ?, ?, null) on conflict (kind, entity_id) do update set "
                "name = coalesce(excluded.name, cv_entity.name), issue_count = excluded.issue_count, "
                "fetched_at = excluded.fetched_at, cv_error = null",
                (aid, arc.get("name"), int(arc.get("issue_count") or 0), now))
            c.execute("delete from cv_arc_issue where arc_id = ?", (aid,))
            c.executemany("insert or ignore into cv_arc_issue (arc_id, issue_id, position) values (?, ?, ?)",
                          [(aid, str(i), n) for n, i in enumerate(arc.get("issue_ids") or [])])
        self._write(w)

    def arc_failed(self, arc_id: str, now: float, message: str) -> None:
        """Note a failed arc fetch's (redacted) message; what was fetched before stays."""
        self.entity_failed("arc", arc_id, now, message)

    def arc_view(self, arc_id: str):
        """The arc and its issues sorted against the catalogue, or None when the arc is in neither cv_entity nor
        cv_arc_issue. A fetched arc lists ComicVine's issues in ComicVine's order ("comicvine"); one not yet
        fetched lists the issues whose cached details credit it, by cover date then number ("cover date"), a
        missing cover date last."""
        aid = str(arc_id)
        arc = self.entity("arc", aid)
        fetched = arc is None or arc["fetched_at"] is not None  # no row at all: only cv_arc_issue knows it

        def q(c):
            source = ("select issue_id, position from cv_arc_issue where arc_id = ?" if fetched else
                      "select distinct issue_id, null as position from cv_issue_credit "
                      "where kind = 'arc' and entity_id = ?")
            known = arc is not None or c.execute("select 1 from cv_arc_issue where arc_id = ? limit 1",
                                                 (aid,)).fetchone()
            return known, self._member_rows(c, source, (aid,)) if known else []
        known, rows = self._read(q)
        if not known:
            return None
        return {"arc": arc, "members": self._members(rows, fetched), "order": "comicvine" if fetched else "cover date"}

    def list_members(self, source: str, params: tuple) -> list:
        """The issues source (a select giving issue_id and position) lists, sorted against the catalogue the way an
        arc's are, in position order: a reading list's items."""
        return self._members(self._read(lambda c: self._member_rows(c, source, params)), True)

    def _members(self, rows, by_position: bool) -> list:
        """_member_rows as members (have, wanted, skipped or missing), by position or else by cover date. A missing
        issue carries its series' ComicVine id when its stub knows it, so it can be added."""
        best, missing = self._sort_rows(rows)
        members = []
        for _, group, r in best.values():
            members.append({"issue_id": r["issue_id"], "position": r["position"], "group": group,
                            "comic_id": r["comic_id"], "annual": r["annual"], "series": r["series"],
                            "number": r["number"], "cover_date": r["issue_date"], "volume_id": r["comic_id"],
                            "_n": r["int_number"]})
        for iid, (st, position) in missing.items():
            st = st or {}
            members.append({"issue_id": iid, "position": position, "group": "missing", "comic_id": None,
                            "annual": False, "series": st.get("volume_name"), "number": st.get("number"),
                            "cover_date": st.get("cover_date"), "volume_id": st.get("volume_id"),
                            "_n": st.get("int_number")})
        members.sort(key=lambda m: ((m["position"] if by_position else 0) or 0, m["cover_date"] is None,
                                    m["cover_date"] or "", m["_n"] or 0, len(m["issue_id"]), m["issue_id"]))
        for m in members:
            del m["_n"]
        return members

    def firsts(self, kind: str = None) -> list:
        """The entities whose first appearance is an issue the catalogue holds (one an arc or entity names but the
        catalogue lacks isn't listed): kind, entity id, name, the issue and where it stands, and whether the issue's
        own details or the entity said so. By kind, then name."""
        def q(c):
            where, params = ("where fa.kind = ?", (kind,)) if kind else ("", ())
            fa = c.execute("select fa.kind, fa.entity_id, e.name, fa.issue_id, fa.source from cv_first_appearance fa "
                           "left join cv_entity e on e.kind = fa.kind and e.entity_id = fa.entity_id " + where,
                           params).fetchall()
            return fa, self._member_rows(c, "select distinct fa.issue_id as issue_id, null as position "
                                            "from cv_first_appearance fa " + where, params)
        fa, rows = self._read(q)
        best, _ = self._sort_rows(rows)
        out = []
        for k, eid, name, iid, source in fa:
            if iid in best:
                _, group, r = best[iid]
                out.append({"kind": k, "entity_id": eid, "name": name, "issue_id": iid, "comic_id": r["comic_id"],
                            "series": r["series"], "number": r["number"], "group": group, "source": source})
        out.sort(key=lambda f: (f["kind"], (f["name"] or "").casefold(), f["entity_id"]))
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
        """The entity's (or, for kind "arc", the arc's) issue ids that the catalogue doesn't hold and that have no
        stub yet."""
        if kind == "list":  # a reading list's; a stand-in for an issue nobody gave a number for can't be asked about
            members, params = "select list_id as entity_id, issue_id from list_items where list_id = ? and issue_id glob '[0-9]*'", (int(entity_id),)
        elif kind == "arc":
            members, params = "select arc_id as entity_id, issue_id from cv_arc_issue where arc_id = ?", (str(entity_id),)
        else:
            members = "select entity_id, issue_id from cv_entity_issue where kind = ? and entity_id = ?"
            params = (kind, str(entity_id))
        return self._read(lambda c: [r[0] for r in c.execute(
            "select ei.issue_id from (%s) ei where "
            "not exists (select 1 from issues where issues.issue_id = ei.issue_id and %s) "
            "and not exists (select 1 from cv_issue_stub st where st.issue_id = ei.issue_id) "
            "order by length(ei.issue_id), ei.issue_id" % (members, _COUNTS), params)])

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

    # people credited with these roles come first in a series' tags; covers, editors and the rest after
    LEAD_ROLES = ("writer", "artist", "penciler", "penciller", "plotter", "script")
    MAIN_ROLES = LEAD_ROLES + ("inker", "colorist")
    FIRST_KINDS = ("character", "team", "arc")

    def series_tags(self, comic_id: str, top: int = 60) -> dict:
        """What the series page's tag bar shows: the series' people (with their roles), characters, teams and
        story arcs, most issues first, and what first appeared in its issues. Counts are the volume pass's when it
        has this series' credits of that kind, else the issues whose details are kept here."""
        comic_id = str(comic_id)

        def q(c):
            issues = ("select distinct issues.issue_id from issues where issues.comic_id = ? and " + _COUNTS)
            out = {}
            for key, kind in (("people", "person"), ("characters", "character"), ("teams", "team"), ("arcs", "arc")):
                rows = c.execute(
                    "select v.entity_id, e.name, v.count from cv_volume_credit v "
                    "left join cv_entity e on e.kind = v.kind and e.entity_id = v.entity_id "
                    "where v.volume_id = ? and v.kind = ?", (comic_id, kind)).fetchall()
                if not rows:
                    rows = c.execute(
                        "select cr.entity_id, e.name, count(distinct cr.issue_id) from cv_issue_credit cr "
                        "left join cv_entity e on e.kind = cr.kind and e.entity_id = cr.entity_id "
                        "where cr.kind = ? and cr.issue_id in (" + issues + ") group by cr.entity_id",
                        (kind, comic_id)).fetchall()
                items = [{"entity_id": i, "name": n or "", "count": cnt or 0} for i, n, cnt in rows]
                if kind == "person":
                    # roles, and how many issues each person wrote or drew (a stray cover or art credit on an
                    # editor shouldn't put them ahead of the series' writer)
                    roles, rank = {}, {}
                    for i, r, n in c.execute("select entity_id, role, count(distinct issue_id) from cv_issue_credit "
                                             "where kind = 'person' and role <> '' and issue_id in (" + issues + ") "
                                             "group by entity_id, role", (comic_id,)):
                        roles.setdefault(i, {})[r] = n
                    for it in items:
                        rs = roles.get(it["entity_id"], {})
                        rank[it["entity_id"]] = (max([n for r, n in rs.items() if r in self.LEAD_ROLES] or [0]),
                                                 max([n for r, n in rs.items() if r in self.MAIN_ROLES] or [0]))
                        it["roles"] = sorted(rs, key=lambda r: (r not in self.MAIN_ROLES, -rs[r], r))
                    items.sort(key=lambda it: (-rank[it["entity_id"]][0], -rank[it["entity_id"]][1], -it["count"],
                                               it["name"].casefold(),
                                               it["entity_id"]))
                else:
                    items.sort(key=lambda it: (-it["count"], it["name"].casefold(), it["entity_id"]))
                out[key] = items[:top]
            firsts = {}
            for k, eid, name, iid, number, annual in c.execute(
                    "select fa.kind, fa.entity_id, e.name, fa.issue_id, i.number, i.annual from cv_first_appearance fa "
                    "join issues i on i.issue_id = fa.issue_id and i.comic_id = ? "
                    "left join cv_entity e on e.kind = fa.kind and e.entity_id = fa.entity_id "
                    "where not (i.annual = 1 and i.deleted = 1) order by i.annual, i.int_number", (comic_id,)):
                firsts.setdefault((k, eid), {"kind": k, "entity_id": eid, "name": name or "", "issue_id": iid,
                                             "number": number, "annual": bool(annual)})
            out["firsts"] = list(firsts.values())
            # the volume's credits came back from ComicVine (an empty list then means it lists none)
            ids = [r[0] for r in c.execute(issues, (comic_id,))]
            have = {r[0] for r in c.execute("select issue_id from cv_issue_details where fields_version >= ?",
                                            (comicvine_fields(),))}
            out["details"] = {"have": sum(1 for i in ids if i in have), "total": len(ids)}
            out["fetched"] = c.execute("select 1 from cv_volume_fetch where volume_id = ? and fetched_at is not null "
                                       "and cv_error is null", (comic_id,)).fetchone() is not None
            a = c.execute("select deck, description from cv_volume_about where volume_id = ?", (comic_id,)).fetchone()
            out["about"] = {"deck": a[0], "summary": issue_info.plain_text(a[1])} if a and (a[0] or a[1]) else None
            return out
        return self._read(q)

    def series_issue_ids(self, comic_id: str) -> list:
        """The series' issue ids (each once; an annual removed from it doesn't count)."""
        return self._read(lambda c: sorted(r[0] for r in c.execute(
            "select distinct issues.issue_id from issues where issues.comic_id = ? and " + _COUNTS, (str(comic_id),))))

    _FIRSTS_TODO = ("select distinct entity_id from (select entity_id from cv_issue_credit where kind = :k "
                    "union select entity_id from cv_volume_credit where kind = :k) "
                    "where entity_id not in (select entity_id from cv_first_checked where kind = :k) "
                    "and entity_id not in (select entity_id from cv_first_appearance where kind = :k "
                    "and source = 'entity')")

    def firsts_todo(self, kind: str) -> list:
        """The characters, teams or arcs credited in the library whose first appearance hasn't been asked yet."""
        return self._read(lambda c: sorted(r[0] for r in c.execute(self._FIRSTS_TODO, {"k": kind})))

    def firsts_todo_count(self) -> int:
        return self._read(lambda c: sum(c.execute("select count(*) from (" + self._FIRSTS_TODO + ")", {"k": k})
                                        .fetchone()[0] for k in self.FIRST_KINDS))

    def save_firsts(self, kind: str, asked: list, rows: list, now: float) -> None:
        """Keep where these entities first appeared ({entity_id, name, first_issue_id}) and mark every id asked
        as looked up, answered or not, so none is asked twice."""
        def w(c):
            self.touch_entities(c, [(kind, r["entity_id"], r.get("name")) for r in rows])
            c.executemany("insert into cv_first_appearance (kind, entity_id, issue_id, source) values (?, ?, ?, 'entity') "
                          "on conflict (kind, entity_id) do update set issue_id = excluded.issue_id, source = 'entity'",
                          [(kind, str(r["entity_id"]), str(r["first_issue_id"])) for r in rows if r.get("first_issue_id")])
            c.executemany("insert into cv_first_checked (kind, entity_id, checked_at) values (?, ?, ?) "
                          "on conflict (kind, entity_id) do update set checked_at = excluded.checked_at",
                          [(kind, str(i), now) for i in asked])
        self._write(w)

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
