import os
import re
import tempfile
import unittest

import comicvine
import cvdb
import explore
import trades
import store
from catalogue import Catalogue

KEY = "0123456789abcdef0123456789abcdef01234567"
DAY = 86400.0


class FakeCV:
    api_key = KEY

    def __init__(self):
        self.detail, self.entity_calls, self.stub_calls, self.search_calls = None, [], [], []
        self.fail, self.fail_times = None, 0  # raise fail on the next fail_times entity() calls (-1: always)
        self.results = []
        self.arc, self.arc_calls, self.arc_fail = None, [], None

    def story_arc(self, arc_id, priority="user"):
        self.arc_calls.append((arc_id, priority))
        if self.arc_fail is not None:
            raise self.arc_fail
        return dict(self.arc, arc_id=str(arc_id))

    def _redact(self, text):
        return text.replace(KEY, "***")

    def entity(self, kind, entity_id, priority="user"):
        self.entity_calls.append((kind, entity_id, priority))
        if self.fail is not None and self.fail_times:
            self.fail_times -= 1
            raise self.fail
        return dict(self.detail, kind=kind, entity_id=str(entity_id))

    def issues_by_ids(self, ids, priority="user"):
        self.stub_calls.append((list(ids), priority))
        return [{"issue_id": i, "volume_id": "v" + i, "volume_name": "Vol " + i, "number": "1", "int_number": 1000,
                 "cover_date": "1990-01-01", "name": None} for i in ids]

    def search_entities(self, query, priority="user"):
        self.search_calls.append((query, priority))
        return list(self.results)

    def search_arcs(self, query, priority="user"):
        self.search_calls.append(("arcs", query, priority))
        return list(self.results)

    volume, volume_calls, volume_fail = None, None, None

    def volume_credits(self, volume_id, priority="bulk"):
        self.volume_calls = (self.volume_calls or []) + [(volume_id, priority)]
        if self.volume_fail is not None:
            raise self.volume_fail
        return dict(self.volume)

    firsts_calls = None
    firsts_busy = 0  # raise ComicVineBusy on this many first_appearances() calls first

    def first_appearances(self, kind, ids, priority="user"):
        self.firsts_calls = (self.firsts_calls or []) + [(kind, list(ids), priority)]
        if self.firsts_busy:
            self.firsts_busy -= 1
            raise comicvine.ComicVineBusy("budget", resume_at=None)
        return [{"kind": kind, "entity_id": i, "name": "N" + i, "first_issue_id": "f" + i}
                for i in ids if not i.endswith("x")]


class FakeFetcher:
    def __init__(self):
        self.calls = []

    def queue(self, issue_ids, priority="explore"):
        self.calls.append((list(issue_ids), priority))
        return len(issue_ids)


def detail(ids, count=None, arcs=(), name="Alan Moore"):
    return {"name": name, "site_url": "https://comicvine.gamespot.com/x/", "image_url": "img.jpg",
            "issue_count": len(ids) if count is None else count, "issue_ids": list(ids), "arcs": list(arcs),
            "first_issue_id": None, "date_last_updated": "2026-01-01 00:00:00"}


class ExploreCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "app.db")
        self.cat = Catalogue(self.path)
        self.db = cvdb.CvStore(self.path)
        self.cv, self.fetcher, self.slept, self.now = FakeCV(), FakeFetcher(), [], 1000.0 * DAY
        self.jobs = explore.Jobs(clock=lambda: self.now, sleep=self.slept.append, inline=True)
        self.ex = explore.Explore(self.cat, self.cv, self.db, self.fetcher, self.jobs, clock=lambda: self.now)

    def tearDown(self):
        self.tmp.cleanup()

    def exec(self, q, *args):
        c = store.open_db(self.path)
        with c:
            c.execute(q, args)
        c.close()

    def sql(self, q, *args):
        c = store.open_db(self.path)
        try:
            return c.execute(q, args).fetchall()
        finally:
            c.close()

    def issue(self, issue_id, comic_id, status, location=None, annual=0, deleted=0, number="1", series=None):
        self.exec("insert or ignore into series (comic_id, name, year) values (?, ?, '2000')",
                  comic_id, series or "Series " + comic_id)
        self.exec("insert into issues (issue_id, comic_id, series_name, number, int_number, status, location, "
                  "issue_date, annual, deleted, source) values (?, ?, ?, ?, ?, ?, ?, '2000-01-01', ?, ?, 'mylar')",
                  issue_id, comic_id, series or "Series " + comic_id, number, comicvine.int_number(number), status,
                  location, annual, deleted)

    def file(self, comic_id, issue_id, annual=0, variant=None):
        self.exec("insert into files (key, path, comic_id, issue_id, annual, variant, kind) "
                  "values (?, ?, ?, ?, ?, ?, 'digital')", "%s/%s/%s/%s" % (comic_id, issue_id, annual, variant),
                  "x.cbz", comic_id, issue_id, annual, variant)

    def indexed(self):
        self.exec("insert into meta (key, value) values ('library_indexed_at', '1')")

    def link(self, ids, kind="person", eid="40439", count=None):
        self.db.save_entity(dict(detail(ids, count), kind=kind, entity_id=eid), self.now)

    def groups(self, kind="person", eid="40439"):
        return self.db.entity_groups(kind, eid)

    @staticmethod
    def ids(rows):
        return sorted(r["issue_id"] for r in rows)


class TestGroups(ExploreCase):
    def test_groups_before_index(self):
        self.issue("d1", "A", "Downloaded", "A 1.cbz")
        self.issue("a1", "A", "Archived", "A 2.cbz", number="2")
        self.issue("a2", "A", "Archived", None, number="3")
        self.issue("d2", "A", "Downloaded", None, number="4")
        self.issue("w1", "A", "Wanted", number="5")
        self.issue("s1", "A", "Snatched", number="6")
        self.issue("k1", "A", "Skipped", number="7")
        self.link(["d1", "a1", "a2", "d2", "w1", "s1", "k1", "m1"])
        g = self.groups()
        self.assertEqual(self.ids(g["have"]), ["a1", "d1"])
        self.assertEqual(self.ids(g["wanted"]), ["d2", "s1", "w1"])
        self.assertEqual(self.ids(g["skipped"]), ["a2", "k1"])
        self.assertEqual(g["missing"], [{"issue_id": "m1", "stub": None}])
        row = g["have"][0]
        self.assertEqual(row, {"issue_id": "d1", "comic_id": "A", "series": "Series A", "year": "2000",
                               "number": "1", "int_number": comicvine.int_number("1"), "annual": False,
                               "issue_date": "2000-01-01", "roles": None})
        self.assertEqual([r["issue_id"] for r in g["wanted"]], ["d2", "w1", "s1"])  # by int_number

    def test_rows_ordered_by_series_then_number(self):
        self.issue("b10", "B", "Wanted", number="10", series="Batman")
        self.issue("b2", "B", "Wanted", number="2", series="Batman")
        self.issue("a5", "A", "Wanted", number="5", series="aquaman")
        self.link(["b10", "b2", "a5"])
        self.assertEqual([r["issue_id"] for r in self.groups()["wanted"]], ["a5", "b2", "b10"])

    def test_groups_after_index_use_files(self):
        self.indexed()
        self.issue("f1", "A", "Wanted")
        self.file("A", "f1")
        self.issue("d1", "A", "Downloaded", "A 2.cbz", number="2")
        self.issue("v1", "A", "Skipped", number="3")
        self.file("A", "v1", variant="b")
        self.issue("v2", "A", "Wanted", number="4")
        self.file("A", "v2", variant="b")
        self.issue("o1", "A", "Wanted", number="5")
        self.file("B", "o1")  # a file for the same issue id in another series doesn't count
        self.link(["f1", "d1", "v1", "v2", "o1"])
        g = self.groups()
        self.assertEqual(self.ids(g["have"]), ["f1"])
        self.assertEqual(self.ids(g["wanted"]), ["d1", "o1", "v2"])  # Downloaded with no file is a missing file
        self.assertEqual(self.ids(g["skipped"]), ["v1"])

    def test_issue_held_twice(self):
        self.issue("h1", "A", "Skipped", annual=1)
        self.issue("h1", "B", "Downloaded", "B 1.cbz")
        self.issue("t1", "A", "Wanted", annual=1, number="2")
        self.issue("t1", "C", "Wanted", number="2")
        self.link(["h1", "t1"])
        g = self.groups()
        self.assertEqual([(r["issue_id"], r["comic_id"], r["annual"]) for r in g["have"]], [("h1", "B", False)])
        self.assertEqual(g["skipped"], [])
        self.assertEqual([(r["issue_id"], r["comic_id"], r["annual"]) for r in g["wanted"]], [("t1", "C", False)])
        self.assertEqual(g["missing"], [])

    def test_deleted_annual_ignored(self):
        self.issue("x1", "A", "Downloaded", "A Annual 1.cbz", annual=1, deleted=1)
        self.issue("x2", "A", "Wanted", annual=1, number="2")
        self.link(["x1", "x2"])
        g = self.groups()
        self.assertEqual(g["have"], [])
        self.assertEqual(g["missing"], [{"issue_id": "x1", "stub": None}])
        self.assertEqual([(r["issue_id"], r["annual"]) for r in g["wanted"]], [("x2", True)])
        self.assertEqual(self.db.missing_without_stub("person", "40439"), ["x1"])

    def test_roles_unknown_until_details(self):
        self.issue("r1", "A", "Wanted")
        self.link(["r1"])
        self.link(["r1"], kind="character", eid="1699")
        self.assertIsNone(self.groups()["wanted"][0]["roles"])
        self.assertIsNone(self.groups("character", "1699")["wanted"][0]["roles"])
        self.cat.cache_cv_issue("r1", {"person_credits": [{"id": 40439, "role": "writer, artist"}],
                                       "character_credits": [{"id": 1699}]}, 1.0)
        self.assertEqual(self.groups()["wanted"][0]["roles"], ["artist", "writer"])
        self.assertEqual(self.groups("character", "1699")["wanted"][0]["roles"], [])

    def test_roles_empty_when_details_lack_the_person(self):
        self.issue("r1", "A", "Wanted")
        self.link(["r1"])
        self.cat.cache_cv_issue("r1", {"person_credits": [{"id": 1, "role": "writer"}]}, 1.0)
        self.assertEqual(self.groups()["wanted"][0]["roles"], [])


class TestEntityStore(ExploreCase):
    def test_entity_row(self):
        self.assertIsNone(self.db.entity("person", "40439"))
        self.link(["1", "2"], count=5)
        self.assertEqual(self.db.entity("person", "40439"), {
            "kind": "person", "entity_id": "40439", "name": "Alan Moore",
            "site_url": "https://comicvine.gamespot.com/x/", "image_url": "img.jpg", "issue_count": 5, "listed": 2,
            "fetched_at": self.now, "date_last_updated": "2026-01-01 00:00:00", "cv_error": None})

    def test_save_entity_replaces_issue_list_and_clears_error(self):
        self.link(["1", "2"])
        self.db.entity_failed("person", "40439", self.now + 1, "boom")
        self.assertEqual(self.db.entity("person", "40439")["cv_error"], "boom")
        self.assertEqual(self.db.entity("person", "40439")["fetched_at"], self.now)  # last good fetch kept
        self.link(["2", "3"])
        self.assertEqual(self.sql("select issue_id from cv_entity_issue where kind = 'person' order by 1"),
                         [("2",), ("3",)])
        self.assertIsNone(self.db.entity("person", "40439")["cv_error"])

    def test_save_entity_adds_name_only_arcs(self):
        self.db.save_entity(dict(detail(["1"], arcs=[{"entity_id": "55", "name": "Killing Joke"}]),
                                 kind="person", entity_id="40439"), self.now)
        self.assertEqual(self.sql("select name, fetched_at from cv_entity where kind = 'arc' and entity_id = '55'"),
                         [("Killing Joke", None)])

    def test_duplicate_issue_ids_in_credits(self):
        self.cv.detail = detail(["1", "1", "2"])
        jid = self.ex.fetch_entity("person", "40439")
        self.assertEqual(self.jobs.get(jid)["state"], "done")
        self.assertEqual(self.db.entity("person", "40439")["listed"], 2)
        self.assertEqual(self.sql("select count(*) from cv_entity_issue"), [(2,)])
        self.assertEqual(self.db.missing_without_stub("person", "40439"), ["1", "2"])

    def test_large_entity(self):
        ids = [str(100000 + n) for n in range(5000)]
        for n in range(10):
            self.issue(ids[n * 400], "A", "Wanted", number=str(n + 1))
        stmts = []
        open_conn = self.db._conn

        def traced():
            c = open_conn()
            c.set_trace_callback(stmts.append)
            return c
        self.db._conn = traced
        self.link(ids)
        g = self.groups()
        self.assertEqual(len(g["wanted"]), 10)
        self.assertEqual(len(g["missing"]), 4990)
        without = self.db.missing_without_stub("person", "40439")
        self.assertEqual(len(without), 4990)
        self.db.save_stubs([{"issue_id": i, "volume_id": "9", "volume_name": "V", "number": "1", "int_number": 1,
                             "cover_date": None, "name": None} for i in without[:100]], self.now)
        self.assertEqual(len(self.db.missing_without_stub("person", "40439")), 4890)
        self.assertEqual(self.db.entity("person", "40439")["listed"], 5000)
        lists = [m.group(1) for s in stmts for m in re.finditer(r"\bin\s*\(([^()]*)\)", s, re.I)]
        self.assertTrue(stmts)
        self.assertFalse([x for x in lists if x.count(",") > 10], "no long IN (...) lists")


class TestExplore(ExploreCase):
    def test_fetch_entity_saves_and_queues_roles(self):
        self.issue("h1", "A", "Downloaded", "A 1.cbz")
        self.issue("w1", "A", "Wanted", number="2")
        self.issue("k1", "A", "Skipped", number="3")
        self.issue("c1", "A", "Wanted", number="4")
        self.cat.cache_cv_issue("c1", {"person_credits": [{"id": 40439, "role": "writer"}]}, 1.0)
        self.cv.detail = detail(["h1", "w1", "k1", "c1", "m1"], arcs=[{"entity_id": "55", "name": "Arc"}])
        jid = self.ex.fetch_entity("person", "40439")
        self.assertTrue(re.fullmatch(r"x1-[0-9a-f]{6}", jid))
        self.assertEqual(self.cv.entity_calls, [("person", "40439", "user")])
        self.assertEqual(self.fetcher.calls, [(sorted(["h1", "w1", "k1"]), "explore")])
        job = self.jobs.get(jid)
        self.assertEqual((job["state"], job["result"]), ("done", {"queued": 3}))
        e = self.db.entity("person", "40439")
        self.assertEqual((e["fetched_at"], e["listed"], e["name"]), (self.now, 5, "Alan Moore"))
        self.assertEqual(self.sql("select name from cv_entity where kind = 'arc'"), [("Arc",)])
        v = self.ex.entity_view("person", "40439")
        self.assertEqual(v["roles_pending"], 3)
        self.assertEqual(v["groups"]["wanted"][1]["roles"], ["writer"])

    def test_fetch_entity_queues_nothing_when_all_known(self):
        self.cv.detail = detail(["m1"])
        jid = self.ex.fetch_entity("person", "40439")
        self.assertEqual(self.jobs.get(jid)["result"], {"queued": 0})
        self.assertEqual(self.fetcher.calls, [])

    def test_fetch_entity_bad_kind_or_id(self):
        with self.assertRaises(ValueError):
            self.ex.fetch_entity("arc", "1")
        with self.assertRaises(ValueError):
            self.ex.fetch_entity("person", "1/../2")
        self.assertEqual(self.cv.entity_calls, [])

    def test_entity_view(self):
        self.assertIsNone(self.ex.entity_view("person", "40439"))
        self.exec("insert into series (comic_id, name, year) values ('796', 'Watchmen', '1986')")
        self.exec("insert into cv_volume_credit (volume_id, kind, entity_id, count) values ('796', 'person', '40439', 12)")
        self.cv.detail = detail(["m1"])
        self.ex.fetch_entity("person", "40439")
        v = self.ex.entity_view("person", "40439")
        self.assertEqual(v["entity"]["name"], "Alan Moore")
        self.assertEqual(v["series"], [{"comic_id": "796", "name": "Watchmen", "year": "1986", "count": 12}])
        self.assertEqual(set(v["groups"]), {"have", "wanted", "skipped", "missing"})
        self.assertEqual((v["stale"], v["truncated"], v["roles_pending"]), (False, False, 0))

    def test_truncated_and_stale(self):
        self.link([str(n) for n in range(200)], count=300)
        v = self.ex.entity_view("person", "40439")
        self.assertEqual((v["truncated"], v["stale"]), (True, False))
        self.now += 90 * DAY - 1
        self.assertFalse(self.ex.entity_view("person", "40439")["stale"])
        self.now += 2
        self.assertTrue(self.ex.entity_view("person", "40439")["stale"])
        self.link([str(n) for n in range(200)], kind="team", eid="1", count=200)
        self.assertFalse(self.ex.entity_view("team", "1")["truncated"])

    def test_name_only_entity_view(self):
        self.db.save_names([{"kind": "person", "entity_id": "7", "name": "X", "issue_count": 50, "image_url": None}],
                           self.now)
        v = self.ex.entity_view("person", "7")
        self.assertEqual((v["stale"], v["truncated"], v["entity"]["listed"]), (True, False, 0))

    def test_stubs_fetched_once(self):
        ids = [str(1000 + n) for n in range(250)]
        self.issue("1000", "A", "Wanted")  # in the catalogue: not a stub
        self.link(ids + ["9999"])
        jid = self.ex.fetch_stubs("person", "40439")
        asked = [i for batch, _ in self.cv.stub_calls for i in batch]
        self.assertEqual(sorted(asked), sorted(ids[1:] + ["9999"]))
        self.assertEqual(len(asked), 250)
        self.assertTrue(all(len(b) <= 100 and p == "explore" for b, p in self.cv.stub_calls))
        self.assertEqual(self.jobs.get(jid)["result"], {"fetched": 250})
        missing = self.groups()["missing"]
        self.assertEqual(missing[0]["stub"]["volume_name"], "Vol 1001")
        self.assertTrue(all(m["stub"] is not None for m in missing))
        self.cv.stub_calls.clear()
        jid = self.ex.fetch_stubs("person", "40439")
        self.assertEqual(self.cv.stub_calls, [])
        self.assertEqual(self.jobs.get(jid)["result"], {"fetched": 0})

    def test_arc_stubs_fill_members_outside_the_catalogue(self):
        self.issue("1", "A", "Wanted")
        self.cv.arc = arc_detail(["1", "70", "71"])
        self.ex.fetch_arc("55")
        self.assertEqual(self.db.missing_without_stub("arc", "55"), ["70", "71"])
        jid = self.ex.fetch_stubs("arc", "55")
        self.assertEqual(self.jobs.get(jid)["result"], {"fetched": 2})
        self.assertEqual([i for b, _ in self.cv.stub_calls for i in b], ["70", "71"])
        self.assertEqual(self.db.missing_without_stub("arc", "55"), [])
        missing = [m for m in self.ex.arc_view("55")["members"] if m["group"] == "missing"]
        self.assertEqual([m["series"] for m in missing], ["Vol 70", "Vol 71"])

    def test_stubs_capped_per_press(self):
        # one press sends at most STUB_PRESS requests (1,000 ids) at "explore" priority, so the issue bucket keeps
        # room for user and filing; the rest stay unfetched for "Show more"
        self.assertEqual(explore.STUB_PRESS, 10)
        ids = [str(1000 + n) for n in range(1250)]
        self.link(ids)
        jid = self.ex.fetch_stubs("person", "40439")
        self.assertEqual(len(self.cv.stub_calls), 10)
        self.assertTrue(all(p == "explore" for _, p in self.cv.stub_calls))
        self.assertEqual(self.jobs.get(jid)["result"], {"fetched": 1000})
        self.assertEqual(len(self.db.missing_without_stub("person", "40439")), 250)
        self.cv.stub_calls.clear()
        self.ex.fetch_stubs("person", "40439")  # "Show more"
        self.assertEqual(len(self.cv.stub_calls), 3)
        self.assertEqual(self.db.missing_without_stub("person", "40439"), [])

    def test_stubs_press_reuses_running_job(self):
        import threading
        self.link(["5", "6"])
        go, started = threading.Event(), threading.Event()
        calls = []

        def slow(ids, priority="user"):
            calls.append(list(ids))
            started.set()
            go.wait(5)
            return []
        self.cv.issues_by_ids = slow
        jobs = explore.Jobs(clock=lambda: self.now, sleep=self.slept.append)
        ex = explore.Explore(self.cat, self.cv, self.db, self.fetcher, jobs, clock=lambda: self.now)
        a = ex.fetch_stubs("person", "40439")
        self.assertTrue(started.wait(5))
        b = ex.fetch_stubs("person", "40439")
        self.assertEqual(a, b)  # a second press while the first runs: the same job, no second request
        other = ex.fetch_stubs("person", "7")  # another entity's group is its own job
        self.assertNotEqual(other, a)
        go.set()
        for _ in range(500):
            if jobs.get(a)["state"] == "done" and jobs.get(other)["state"] == "done":
                break
            threading.Event().wait(0.01)
        self.assertEqual(jobs.get(a)["state"], "done")
        self.assertEqual(calls, [["5", "6"]])
        self.link(["8"])
        c = ex.fetch_stubs("person", "40439")
        self.assertNotEqual(c, a)  # finished: a new press is a new job
        for _ in range(500):
            if jobs.get(c)["state"] == "done":
                break
            threading.Event().wait(0.01)
        self.assertEqual(calls[-1], ["8"])

    def test_stub_not_returned_is_not_asked_again(self):
        self.link(["5"])
        self.cv.issues_by_ids = lambda ids, priority="user": self.cv.stub_calls.append(ids) or []
        self.ex.fetch_stubs("person", "40439")
        self.ex.fetch_stubs("person", "40439")
        self.assertEqual(self.cv.stub_calls, [["5"]])

    def test_busy_job_waits_then_finishes(self):
        seen = []

        def sleep(s):
            self.slept.append(s)
            seen.append(self.jobs.get("x1-" + self.jobs.run))
        self.jobs.sleep = sleep
        self.cv.detail = detail(["1"])
        self.cv.fail, self.cv.fail_times = comicvine.ComicVineBusy("budget", resume_at=self.now + 120), 1
        jid = self.ex.fetch_entity("person", "40439")
        self.assertEqual(self.slept, [120])
        self.assertEqual(seen[0]["state"], "waiting")
        self.assertRegex(seen[0]["message"], r"^waiting for ComicVine — resuming ~\d\d:\d\d$")
        self.assertEqual(self.jobs.get(jid)["state"], "done")
        self.assertEqual(len(self.cv.entity_calls), 2)
        self.assertIsNone(self.db.entity("person", "40439")["cv_error"])

    def test_busy_without_resume_waits_a_minute(self):
        self.cv.detail = detail(["1"])
        self.cv.fail, self.cv.fail_times = comicvine.ComicVineBusy("budget"), 1
        self.ex.fetch_entity("person", "40439")
        self.assertEqual(self.slept, [60])
        self.cv.fail, self.cv.fail_times = comicvine.ComicVineBusy("budget", resume_at=self.now + 5), 1
        self.ex.fetch_entity("person", "40439")
        self.assertEqual(self.slept, [60, 60])  # never less than a minute

    def test_busy_too_long_fails(self):
        self.cv.detail = detail(["1"])
        self.cv.fail, self.cv.fail_times = comicvine.ComicVineBusy("budget"), -1
        jid = self.ex.fetch_entity("person", "40439")
        self.assertEqual(len(self.slept), explore.MAX_WAITS)
        job = self.jobs.get(jid)
        self.assertEqual((job["state"], job["message"]), ("failed", "ComicVine is still busy — try again later"))
        self.assertIsNone(self.db.entity("person", "40439"))  # busy is not the entity's fault

    def test_failure_stored_redacted(self):
        self.cv.fail, self.cv.fail_times = comicvine.ComicVineError("ComicVine sent an unexpected reply"), 1
        jid = self.ex.fetch_entity("person", "40439")
        job = self.jobs.get(jid)
        self.assertEqual((job["state"], job["message"]), ("failed", "ComicVine sent an unexpected reply"))
        e = self.db.entity("person", "40439")
        self.assertEqual((e["cv_error"], e["fetched_at"]), ("ComicVine sent an unexpected reply", None))
        self.cv.fail, self.cv.fail_times = OSError("socket died at https://x/?api_key=%s" % KEY), 1
        jid = self.ex.fetch_entity("person", "40439")
        job = self.jobs.get(jid)
        self.assertEqual(job["state"], "failed")
        self.assertNotIn(KEY, job["message"])
        self.assertIn("OSError", job["message"])
        self.assertNotIn(KEY, self.db.entity("person", "40439")["cv_error"])
        self.assertIn("***", self.db.entity("person", "40439")["cv_error"])

    def test_comicvine_error_text_redacted(self):
        self.cv.fail, self.cv.fail_times = comicvine.ComicVineError("bad reply from ?api_key=" + KEY), 1
        with self.assertLogs("mylar-airdcpp", "INFO") as logs:
            jid = self.ex.fetch_entity("person", "40439")
        job = self.jobs.get(jid)
        self.assertEqual((job["state"], job["message"]), ("failed", "bad reply from ?api_key=***"))
        self.assertEqual(self.db.entity("person", "40439")["cv_error"], "bad reply from ?api_key=***")
        self.assertTrue(logs.output)
        self.assertFalse([x for x in logs.output if KEY in x])

    def test_jobs_redact_unguarded_work(self):
        self.assertEqual(self.jobs.redact, self.ex._redact)  # Explore hands its client's redaction to Jobs
        jobs = explore.Jobs(inline=True, redact=lambda t: t.replace(KEY, "***"))
        with self.assertLogs("mylar-airdcpp", "WARNING") as logs:
            jid = jobs.submit("raw", lambda: (_ for _ in ()).throw(RuntimeError("key " + KEY)))
        self.assertEqual(jobs.get(jid)["message"], "RuntimeError: key ***")
        self.assertFalse([x for x in logs.output if KEY in x])

    def test_search_cv_saves_names(self):
        self.link(["1"], eid="1")  # fetched: its details stay
        self.cv.results = [
            {"kind": "person", "entity_id": "1", "name": "Renamed", "issue_count": 9, "image_url": "new.jpg",
             "deck": None},
            {"kind": "team", "entity_id": "2", "name": "Watchmen Team", "issue_count": 40, "image_url": "t.jpg",
             "deck": "d"},
            {"kind": "arc", "entity_id": "3", "name": "Watchmen Arc", "issue_count": 12, "image_url": None,
             "deck": None}]
        self.assertEqual(self.ex.search_cv("watchmen"), self.cv.results)
        self.assertEqual(self.cv.search_calls, [("watchmen", "user")])
        e = self.db.entity("person", "1")
        self.assertEqual((e["name"], e["issue_count"], e["image_url"]), ("Alan Moore", 1, "img.jpg"))
        t = self.db.entity("team", "2")
        self.assertEqual((t["name"], t["issue_count"], t["image_url"], t["fetched_at"]),
                         ("Watchmen Team", 40, "t.jpg", None))
        self.assertEqual([r["entity_id"] for r in self.db.search_names("watch", "arc")], ["3"])
        self.cv.results = [dict(self.cv.results[1], name="Watchmen II", issue_count=41)]
        self.ex.search_cv("watchmen")
        self.assertEqual((self.db.entity("team", "2")["name"], self.db.entity("team", "2")["issue_count"]),
                         ("Watchmen II", 41))


    def test_search_cv_arcs_use_the_arc_search(self):
        self.cv.results = [{"kind": "arc", "entity_id": "40761", "name": '"Batman" Knightfall', "issue_count": None,
                            "image_url": None, "deck": None}]
        self.assertEqual(self.ex.search_cv("knightfall", "arc"), self.cv.results)
        self.assertEqual(self.cv.search_calls, [("arcs", "knightfall", "user")])
        self.assertEqual([r["entity_id"] for r in self.db.search_names("knight", "arc")], ["40761"])
        for kind in (None, "person", "character", "team"):
            self.cv.search_calls.clear()
            self.ex.search_cv("moore", kind)
            self.assertEqual(self.cv.search_calls, [("moore", "user")], kind)

    def test_search_cv_unknown_count_is_kept_unknown(self):
        self.db.save_names([{"kind": "person", "entity_id": "40382", "name": "Alan Moore", "issue_count": 0}],
                           self.now)  # what the old client stored for a person's unknown count
        self.cv.results = [{"kind": "person", "entity_id": "40382", "name": "Alan Moore", "issue_count": None,
                            "image_url": None, "deck": None}]
        self.ex.search_cv("moore")
        self.assertIsNone(self.db.entity("person", "40382")["issue_count"])
        self.assertIsNone(self.db.search_names("moore", "person")[0]["issue_count"])
        v = self.ex.entity_view("person", "40382")
        self.assertFalse(v["truncated"])

    def test_real_replies_are_never_truncated_by_an_unknown_count(self):
        """The real client over ComicVine's real reply shapes (faked, no network): a person's `issues` (an id
        listed twice), a team's issue_credits and an arc's issues all come with no usable count."""
        replies = iter([
            {"status_code": 1, "results": {"id": 40382, "name": "Alan Moore", "count_of_isssue_appearances": None,
                                           "issues": [{"id": 1}, {"id": 2}, {"id": 2}, {"id": 3}]}},
            {"status_code": 1, "results": {"id": 5701, "name": "Doom Patrol", "count_of_isssue_appearances": 0,
                                           "issue_credits": [{"id": 4}, {"id": 5}]}},
            {"status_code": 1, "results": {"id": 1699, "name": "Batman", "count_of_issue_appearances": 9,
                                           "issue_credits": [{"id": 6}]}},
            {"status_code": 1, "results": {"id": 40761, "name": "Knightfall", "count_of_isssue_appearances": 0,
                                           "issues": [{"id": 7}, {"id": 8}]}}])
        cv = comicvine.ComicVine(KEY, fetch=lambda url, **k: next(replies), sleep=lambda s: None)
        ex = explore.Explore(self.cat, cv, self.db, None, self.jobs, clock=lambda: self.now)
        for kind, eid in (("person", "40382"), ("team", "5701"), ("character", "1699")):
            self.assertEqual(self.jobs.get(ex.fetch_entity(kind, eid))["state"], "done")
        p, t = ex.entity_view("person", "40382"), ex.entity_view("team", "5701")
        self.assertEqual((p["entity"]["issue_count"], p["entity"]["listed"], p["truncated"]), (3, 3, False))
        self.assertEqual((t["entity"]["issue_count"], t["entity"]["listed"], t["truncated"]), (2, 2, False))
        self.assertTrue(ex.entity_view("character", "1699")["truncated"])  # a real count above the list still shows
        self.assertEqual(self.jobs.get(ex.fetch_arc("40761"))["state"], "done")
        self.assertEqual(ex.arc_view("40761")["arc"]["issue_count"], 2)


def arc_detail(ids, name="Invincible War", count=None):
    return {"name": name, "deck": "A war.", "publisher": "Image", "issue_count": len(ids) if count is None else count,
            "issue_ids": list(ids)}


class TestWantArc(ExploreCase):
    """Want missing: the arc's issues the library lacks become Wanted, adding their series (issues Skipped) first."""

    def setUp(self):
        super().setUp()
        self.added, self.wants = [], []
        self.issue("a1", "A", "Downloaded", location="A 1.cbz", number="1", series="Alpha")
        self.issue("a2", "A", "Skipped", number="2", series="Alpha")
        self.issue("a3", "A", "Skipped", number="3", series="Alpha")  # not in the arc: stays Skipped
        self.db.save_arc(dict(arc_detail(["a1", "b1", "a2", "c9", "zz"]), arc_id="55"), self.now)
        self.db.save_stubs([{"issue_id": "b1", "volume_id": "77", "volume_name": "Beta", "number": "1",
                             "int_number": 1},
                            {"issue_id": "c9", "volume_id": "88", "volume_name": "Gamma", "number": "9",
                             "int_number": 9}], self.now)  # zz has no details yet

    def add_series(self, vid):
        self.added.append(vid)
        if vid == "88":
            raise trades.AddError(503, "ComicVine is busy until 10:15")
        self.issue("b1", vid, "Skipped", number="1", series="Beta")
        self.issue("b2", vid, "Skipped", number="2", series="Beta")

    def want(self, comic_id, keys):
        self.wants.append((comic_id, sorted(keys)))
        return len(self.cat.set_issue_status(comic_id, keys, "Wanted"))

    def status(self, iid):
        return self.sql("select status from issues where issue_id = ?", iid)[0][0]

    def test_wants_the_arc_and_adds_its_series(self):
        job = self.jobs.get(self.ex.want_arc("55", self.add_series, self.want))
        self.assertEqual(job["state"], "done")
        self.assertEqual(job["result"], {"wanted": 2, "added": ["Beta"], "no_details": 1,
                                         "failed": ["Gamma: ComicVine is busy until 10:15"]})
        self.assertEqual(self.added, ["77", "88"])
        self.assertEqual([self.status(i) for i in ("a2", "a3", "b1", "b2")], ["Wanted", "Skipped", "Wanted", "Skipped"])
        self.assertEqual(self.wants, [("77", [("b1", False)]), ("A", [("a2", False)])])  # in arc order

    def test_a_series_already_here_isnt_added_again(self):
        self.issue("b1", "77", "Skipped", number="1", series="Beta")
        self.jobs.get(self.ex.want_arc("55", self.add_series, self.want))
        self.assertEqual(self.added, ["88"])
        self.assertEqual(self.status("b1"), "Wanted")

    def test_a_reading_list(self):
        from reading_lists import ReadingLists
        rl = ReadingLists(self.cat.path, self.db)
        lid = rl.bring_in(dict(name="L", items=[dict(issue_id=i, series="S", number="1", year=None, volume_id=None, role=None, date=None)
                                                for i in ("a1", "b1", "a2", None)]))["list_id"]
        self.cv.asked = []
        job = self.jobs.get(self.ex.want_list(lid, lambda: rl.view(lid)["items"], self.add_series, self.want))
        self.assertEqual((job["state"], job["result"]), ("done", {"wanted": 2, "added": ["Beta"], "no_details": 1, "failed": []}))
        self.assertEqual([self.status(i) for i in ("a2", "a3", "b1", "b2")], ["Wanted", "Skipped", "Wanted", "Skipped"])

    def test_a_reading_list_gets_its_details_first(self):
        from reading_lists import ReadingLists
        rl = ReadingLists(self.cat.path, self.db)
        lid = rl.bring_in(dict(name="L", items=[dict(issue_id="9005", series="S", number="1", year=None, volume_id=None, role=None, date=None)]))["list_id"]
        self.assertEqual(self.db.missing_without_stub("list", str(lid)), ["9005"])
        self.jobs.get(self.ex.want_list(lid, lambda: rl.view(lid)["items"], self.add_series, self.want))
        self.assertEqual(self.db.missing_without_stub("list", str(lid)), [])

    def test_bad_or_unknown_arc(self):
        with self.assertRaises(ValueError):
            self.ex.want_arc("x", self.add_series, self.want)
        job = self.jobs.get(self.ex.want_arc("66", self.add_series, self.want))
        self.assertEqual(job["state"], "failed")
        self.assertIn("isn't known here", job["message"])


class TestFillFirsts(ExploreCase):
    def credit(self, *rows):
        for r in rows:
            self.exec("insert into cv_issue_credit (issue_id, kind, entity_id, role) values (?, ?, ?, '')", *r)

    def test_fill_looks_up_each_kind_once(self):
        self.credit(("i1", "character", "1"), ("i1", "character", "2x"), ("i1", "team", "7"), ("i1", "arc", "9"),
                    ("i1", "person", "40"))
        job = self.ex.fill_firsts()
        self.assertEqual(self.jobs.get(job)["result"], {"checked": 4, "found": 3})
        self.assertEqual(self.cv.firsts_calls, [("character", ["1", "2x"], "bulk"), ("team", ["7"], "bulk"),
                                                ("arc", ["9"], "bulk")])
        self.assertEqual(sorted(self.sql("select kind, entity_id, issue_id from cv_first_appearance")),
                         [("arc", "9", "f9"), ("character", "1", "f1"), ("team", "7", "f7")])
        self.cv.firsts_calls = None
        self.assertEqual(self.jobs.get(self.ex.fill_firsts())["result"], {"checked": 0, "found": 0})
        self.assertIsNone(self.cv.firsts_calls)
        self.assertEqual(self.ex.firsts_status(), {"todo": 0})

    def test_fill_in_batches_survives_busy(self):
        self.credit(*[("i1", "character", str(i)) for i in range(250)])
        self.cv.firsts_busy = 1
        job = self.ex.fill_firsts()
        self.assertEqual(self.jobs.get(job)["result"], {"checked": 250, "found": 250})
        self.assertEqual([len(ids) for _, ids, _ in self.cv.firsts_calls], [100, 100, 100, 50])


class TestFetchSeries(ExploreCase):
    def test_fetch_series_saves_volume_credits(self):
        self.cv.volume = {"person": [{"entity_id": "1", "name": "Christopher Hastings", "count": 25}],
                          "character": [{"entity_id": "2", "name": "Gwenpool", "count": 26}]}
        self.issue("i1", "89627", "Downloaded", "x.cbz")
        self.issue("i2", "89627", "Wanted", number="2")
        self.issue("i3", "89627", "Skipped", number="3")
        job = self.ex.fetch_series("89627")
        # its issues go to the details queue (which skips any already fetched), so its creators get their roles
        self.assertEqual(self.jobs.get(job)["result"], {"people": 1, "characters": 1, "queued": 3})
        self.assertEqual(self.fetcher.calls, [(["i1", "i2", "i3"], "explore")])
        self.assertEqual(self.cv.volume_calls, [("89627", "user")])
        self.assertEqual(self.sql("select kind, entity_id, count from cv_volume_credit order by kind"),
                         [("character", "2", 26), ("person", "1", 25)])
        self.assertTrue(self.db.series_tags("89627")["fetched"])

    def test_fetch_series_failure_is_noted(self):
        self.cv.volume_fail = comicvine.ComicVineError("Object Not Found")
        job = self.ex.fetch_series("89627")
        self.assertEqual(self.jobs.get(job)["state"], "failed")
        self.assertEqual(self.db.volume_fetches()["89627"], (self.now, "Object Not Found"))
        with self.assertRaises(ValueError):
            self.ex.fetch_series("abc")


class TestArcs(ExploreCase):
    def dated(self, issue_id, date):
        self.exec("update issues set issue_date = ? where issue_id = ?", date, issue_id)

    def credit_arc(self, issue_id, arc="55", name="Invincible War"):
        self.cat.cache_cv_issue(issue_id, {"story_arc_credits": [{"id": int(arc), "name": name}]}, 1.0)

    def save(self, ids, arc="55"):
        self.db.save_arc(dict(arc_detail(ids), arc_id=arc), self.now)

    def view(self, arc="55"):
        return self.db.arc_view(arc)

    def test_arc_api_order_first(self):
        for n, (iid, date) in enumerate((("a", "2000-03-01"), ("b", "2000-02-01"), ("c", "2000-01-01"))):
            self.issue(iid, "A", "Wanted", number=str(n + 1))
            self.dated(iid, date)
        self.save(["a", "b", "c", "m1"])  # the reverse of the cover dates
        v = self.view()
        self.assertEqual(v["order"], "comicvine")
        self.assertEqual([(m["issue_id"], m["position"]) for m in v["members"]],
                         [("a", 0), ("b", 1), ("c", 2), ("m1", 3)])
        self.assertEqual(v["arc"]["name"], "Invincible War")
        self.assertEqual(v["arc"]["issue_count"], 4)
        self.assertIsNotNone(v["arc"]["fetched_at"])

    def test_save_arc_first_position_wins_and_replaces(self):
        self.save(["x", "y", "x", "z"])
        self.assertEqual(self.sql("select issue_id, position from cv_arc_issue order by position"),
                         [("x", 0), ("y", 1), ("z", 3)])
        self.save(["z", "x"])
        self.assertEqual(self.sql("select issue_id, position from cv_arc_issue order by position"),
                         [("z", 0), ("x", 1)])

    def test_save_arc_keeps_image_and_url(self):
        self.exec("insert into cv_entity (kind, entity_id, name, site_url, image_url) "
                  "values ('arc', '55', 'old', 'https://cv/arc', 'img.jpg')")
        self.save(["1"])
        e = self.db.entity("arc", "55")
        self.assertEqual((e["name"], e["site_url"], e["image_url"]), ("Invincible War", "https://cv/arc", "img.jpg"))

    def test_arc_fallback_cover_date_then_number(self):
        for iid, num, date in (("i10", "10", "2000-05-01"), ("i2", "2", "2000-05-01"), ("old", "9", "1999-01-01"),
                               ("nodate", "1", None)):
            self.issue(iid, "A", "Wanted", number=num)
            self.exec("update issues set issue_date = ? where issue_id = ?", date, iid)
            self.credit_arc(iid)
        v = self.view()
        self.assertEqual(v["order"], "cover date")
        self.assertEqual([m["issue_id"] for m in v["members"]], ["old", "i2", "i10", "nodate"])
        self.assertTrue(all(m["position"] is None for m in v["members"]))
        self.assertIsNone(v["arc"]["fetched_at"])  # known by name from the credits, never fetched

    def test_arc_failed_fetch_keeps_fallback_order(self):
        self.issue("a", "A", "Wanted")
        self.credit_arc("a")
        self.db.arc_failed("55", self.now, "boom")
        v = self.view()
        self.assertEqual((v["order"], v["arc"]["cv_error"], v["arc"]["fetched_at"]), ("cover date", "boom", None))

    def test_arc_members_groups(self):
        self.indexed()
        self.issue("h", "A", "Wanted", number="1")
        self.file("A", "h")
        self.issue("w", "A", "Wanted", number="2")
        self.issue("k", "A", "Skipped", number="3")
        self.issue("d", "A", "Downloaded", None, number="4")  # a missing file counts as wanted
        self.issue("x", "A", "Downloaded", "A Annual.cbz", annual=1, deleted=1)  # a removed annual isn't held
        self.save(["h", "w", "k", "d", "x", "m1", "m2"])
        self.db.save_stubs([{"issue_id": "m1", "volume_id": "9", "volume_name": "Other", "number": "7",
                             "int_number": 7000, "cover_date": "1999-09-09"}], self.now)
        v = self.view()
        self.assertEqual([(m["issue_id"], m["group"]) for m in v["members"]],
                         [("h", "have"), ("w", "wanted"), ("k", "skipped"), ("d", "wanted"), ("x", "missing"),
                          ("m1", "missing"), ("m2", "missing")])
        h = v["members"][0]
        self.assertEqual((h["comic_id"], h["series"], h["number"], h["cover_date"]), ("A", "Series A", "1", "2000-01-01"))
        m1, m2 = v["members"][5], v["members"][6]
        self.assertEqual((m1["comic_id"], m1["series"], m1["number"], m1["cover_date"]),
                         (None, "Other", "7", "1999-09-09"))
        self.assertEqual((m2["comic_id"], m2["series"], m2["number"], m2["cover_date"]), (None, None, None, None))

    def test_arc_member_held_twice_takes_the_better_row(self):
        self.issue("h1", "A", "Skipped", annual=1)
        self.issue("h1", "B", "Downloaded", "B 1.cbz")
        self.save(["h1"])
        m = self.view()["members"]
        self.assertEqual([(x["issue_id"], x["comic_id"], x["group"]) for x in m], [("h1", "B", "have")])

    def test_arc_unknown_is_none(self):
        self.assertIsNone(self.view("999"))
        self.assertIsNone(self.ex.arc_view("999"))

    def test_arc_members_without_an_entity_row(self):
        self.exec("insert into cv_arc_issue (arc_id, issue_id, position) values ('77', 'q', 0)")
        v = self.view("77")
        self.assertIsNone(v["arc"])
        self.assertEqual([m["issue_id"] for m in v["members"]], ["q"])

    def test_firsts_only_catalogue(self):
        self.issue("c1", "A", "Wanted", number="1")
        self.issue("c2", "A", "Skipped", number="2")
        self.issue("c3", "A", "Downloaded", "A 3.cbz", number="3")
        self.cat.cache_cv_issue("c1", {"first_appearance_characters": [{"id": 1699, "name": "Rorschach"}]}, 1.0)
        self.cat.cache_cv_issue("c2", {"first_appearance_teams": [{"id": 5, "name": "Watchmen"}]}, 1.0)
        self.cat.cache_cv_issue("c3", {"first_appearance_characters": [{"id": 8, "name": "Ozymandias"}]}, 1.0)
        self.cat.cache_cv_issue("outside", {"first_appearance_characters": [{"id": 9, "name": "Elsewhere"}]}, 1.0)
        got = self.db.firsts()
        self.assertEqual([(f["kind"], f["entity_id"], f["name"], f["issue_id"], f["group"], f["source"])
                          for f in got],
                         [("character", "8", "Ozymandias", "c3", "have", "issue"),
                          ("character", "1699", "Rorschach", "c1", "wanted", "issue"),
                          ("team", "5", "Watchmen", "c2", "skipped", "issue")])
        self.assertEqual((got[0]["comic_id"], got[0]["series"], got[0]["number"]), ("A", "Series A", "3"))
        self.assertEqual([f["entity_id"] for f in self.db.firsts("team")], ["5"])
        self.assertEqual(self.db.firsts("object"), [])

    def test_entity_source_wins(self):
        self.issue("i1", "A", "Wanted")
        self.issue("e1", "A", "Wanted", number="2")
        self.cat.cache_cv_issue("i1", {"first_appearance_characters": [{"id": 1699, "name": "Rorschach"}]}, 1.0)
        self.assertEqual(self.db.firsts()[0]["source"], "issue")
        self.db.save_entity(dict(detail(["i1", "e1"], name="Rorschach"), kind="character", entity_id="1699",
                                 first_issue_id="e1"), self.now)
        f = self.db.firsts()
        self.assertEqual([(x["entity_id"], x["issue_id"], x["source"]) for x in f], [("1699", "e1", "entity")])
        self.cat.cache_cv_issue("i1", {"first_appearance_characters": [{"id": 1699, "name": "Rorschach"}]}, 2.0)
        f = self.db.firsts()
        self.assertEqual([(x["issue_id"], x["source"]) for x in f], [("e1", "entity")])  # re-caching doesn't undo it
        self.db.save_entity(dict(detail(["i1"], name="Rorschach"), kind="character", entity_id="1699",
                                 first_issue_id="i1"), self.now)
        self.assertEqual([(x["issue_id"], x["source"]) for x in self.db.firsts()], [("i1", "entity")])

    def test_save_entity_without_first_issue_leaves_firsts(self):
        self.issue("i1", "A", "Wanted")
        self.cat.cache_cv_issue("i1", {"first_appearance_characters": [{"id": 1699, "name": "R"}]}, 1.0)
        self.link(["i1"], kind="character", eid="1699")  # detail() has first_issue_id None
        self.assertEqual([(x["issue_id"], x["source"]) for x in self.db.firsts()], [("i1", "issue")])

    # ---- the service

    def test_fetch_arc_saves_and_reports(self):
        self.cv.arc = arc_detail(["3", "1", "2"])
        jid = self.ex.fetch_arc("55")
        job = self.jobs.get(jid)
        self.assertEqual((job["state"], job["result"]), ("done", {"members": 3}))
        self.assertEqual(self.cv.arc_calls, [("55", "user")])
        v = self.ex.arc_view("55")
        self.assertEqual([m["issue_id"] for m in v["members"]], ["3", "1", "2"])
        self.assertEqual((v["order"], v["stale"]), ("comicvine", False))

    def test_fetch_arc_bad_id(self):
        for bad in ("x", "", "5/6", "5 "):
            with self.assertRaises(ValueError):
                self.ex.fetch_arc(bad)
        self.assertEqual(self.cv.arc_calls, [])

    def test_fetch_arc_failure_redacted(self):
        self.cv.arc_fail = OSError("died at https://x/?api_key=" + KEY)
        jid = self.ex.fetch_arc("55")
        job = self.jobs.get(jid)
        self.assertEqual(job["state"], "failed")
        self.assertNotIn(KEY, job["message"])
        err = self.db.entity("arc", "55")["cv_error"]
        self.assertIn("***", err)
        self.assertNotIn(KEY, err)

    def test_fetch_arc_busy_waits_then_finishes(self):
        calls = []

        def story_arc(arc_id, priority="user"):
            calls.append(arc_id)
            if len(calls) == 1:
                raise comicvine.ComicVineBusy("busy", self.now + 120)
            return dict(arc_detail(["1"]), arc_id=arc_id)
        self.cv.story_arc = story_arc
        jid = self.ex.fetch_arc("55")
        self.assertEqual(self.jobs.get(jid)["state"], "done")
        self.assertEqual((len(calls), self.slept), (2, [120]))
        self.assertIsNone(self.db.entity("arc", "55")["cv_error"])

    def test_arc_stale_after_180_days(self):
        self.cv.arc = arc_detail(["1"])
        self.ex.fetch_arc("55")
        self.assertEqual(explore.Explore.ARC_STALE, 180 * DAY)
        self.now += 180 * DAY - 1
        self.assertFalse(self.ex.arc_view("55")["stale"])
        self.now += 2
        self.assertTrue(self.ex.arc_view("55")["stale"])

    def test_unfetched_arc_is_stale(self):
        self.issue("a", "A", "Wanted")
        self.credit_arc("a")
        self.assertTrue(self.ex.arc_view("55")["stale"])


class TestJobs(unittest.TestCase):
    def test_ids_and_states(self):
        jobs = explore.Jobs(inline=True)
        self.assertRegex(jobs.run, r"^[0-9a-f]{6}$")
        a = jobs.submit("one", lambda: {"n": 1})
        b = jobs.submit("two", lambda: 1 / 0)
        self.assertEqual((a, b), ("x1-" + jobs.run, "x2-" + jobs.run))
        self.assertEqual(jobs.get(a), {"id": a, "label": "one", "state": "done", "message": None, "result": {"n": 1}})
        self.assertEqual((jobs.get(b)["state"], jobs.get(b)["message"]), ("failed", "ZeroDivisionError: division by zero"))
        self.assertIsNone(jobs.get("x9-nope"))

    def test_thread_job(self):
        import threading
        go = threading.Event()
        jobs = explore.Jobs()
        jid = jobs.submit("t", lambda: go.wait(5) and {"ok": True})
        self.assertEqual(jobs.get(jid)["state"], "running")
        go.set()
        for _ in range(500):
            if jobs.get(jid)["state"] == "done":
                break
            threading.Event().wait(0.01)
        self.assertEqual(jobs.get(jid)["result"], {"ok": True})

    def test_reuse_only_while_running(self):
        import threading
        go = threading.Event()
        jobs = explore.Jobs()
        a = jobs.submit("t", lambda: go.wait(5) and {"ok": True}, reuse=True)
        self.assertEqual(jobs.submit("t", lambda: {"ok": 2}, reuse=True), a)
        self.assertNotEqual(jobs.submit("t", lambda: {"ok": 3}), a)  # without reuse: always a new job
        go.set()
        for _ in range(500):
            if jobs.get(a)["state"] == "done":
                break
            threading.Event().wait(0.01)
        self.assertNotEqual(jobs.submit("t", lambda: {"ok": 4}, reuse=True), a)


if __name__ == "__main__":
    unittest.main()
