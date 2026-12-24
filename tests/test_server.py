import json
import os
import sqlite3
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request

import catalogue
import config
import scoring
from activity import Activity
import server
from source_set import SourceSet
from sources import Batch, SourceError
from tests.fakes import make_fixture_db


class FakeAir:
    def __init__(self, st="ok"):
        self.st = st

    def status(self):
        return self.st


class FakeMylar:
    def __init__(self):
        self.added, self.pings = [], 0

    def ping(self):
        self.pings += 1
        return True

    def add_comic(self, comic_id):
        from mylar_api import MylarApiError
        if comic_id == "666":
            raise MylarApiError("Mylar didn't accept the series: no such id")
        self.added.append(comic_id)
        return "Successfully queued up adding id: %s" % comic_id


JPEG = b"\xff\xd8\xff\xe0" + b"j" * 40


class FakeCovers:
    def __init__(self, folder):
        self.path = os.path.join(folder, "c.jpg")
        with open(self.path, "wb") as f:
            f.write(JPEG)
        self.asked = []

    def issue(self, comic_id, issue_id, annual, size):
        self.asked.append((comic_id, issue_id, annual, size))
        return self.path if issue_id == "a1" else None

    def series(self, comic_id):
        return self.path if comic_id == "A" else None


class FakeCV:
    def volume(self, vid, priority="user"):
        return dict(volume_id=vid, name="Invincible", start_year="2003", publisher="Image", issues=2,
                    cover_url="https://cv/s.jpg")

    def volume_issues(self, vid, priority="user"):
        return [{"issue_id": "i%d" % n, "number": str(n), "cover_date": "2003-0%d-01" % n, "store_date": None,
                 "cover_url": None, "name": None} for n in (1, 2)]

    def search_volumes(self, name, limit=20, priority="user"):
        return [dict(volume_id="A", name="Series A", start_year="2020", publisher="Pub A", issues=6, cover_url=None),
                dict(volume_id="17993", name="Invincible", start_year="2003", publisher="Image", issues=145,
                     cover_url="https://cv/s.jpg")]


class FakeRunner:
    def __init__(self):
        self.submitted, self.auto, self.smart, self.upgrade = [], [], [], []

    def submit(self, comic_id, series, issues, auto=False, smart=False, upgrade=False):
        self.submitted.append((comic_id, series, issues))
        self.upgrade.append(upgrade)
        self.auto.append(auto)
        self.smart.append(smart)
        return "j1"

    def get(self, jid):
        return {"id": "j1", "state": "done", "issues": []} if jid == "j1" else None


class FakeDownloads:
    def __init__(self):
        self.queued = []

    def queue(self, job, picks):
        self.queued.append((job, picks))
        return [dict(rid=p, issue_id="a2", ok=True, error=None) for p in picks]

    def items(self):
        return []

    def retry(self, issue_id):
        return issue_id == "a2"


class FakeFiler:
    def __init__(self):
        self.calls = []

    def rename_preview(self, comic_id=None):
        self.calls.append(("preview", comic_id))
        return [dict(key="k1", path="q:\\B\\b1.cbz", new_name="Series B 001 (2019).cbz")]

    def rename_apply(self, keys):
        self.calls.append(("apply", keys))
        return dict(renamed=len(keys), problems=[], batch="b1")

    def keep_duplicate(self, key):
        self.calls.append(("keep", key))
        if key == "gone":
            raise ValueError("gone isn't in the library index")
        return dict(recycled=1, problems=[], batch="b2")

    def move_variant(self, key):
        self.calls.append(("variant", key))
        return dict(path="q:\\B\\Variants\\x.cbz", batch="b3")

    def undo(self, batch_id):
        self.calls.append(("undo", batch_id))
        if batch_id == "ffff":
            raise KeyError(batch_id)
        if batch_id == "dddd":
            raise ValueError("already undone")
        return ["Restore q:\\B\\b1.cbz from the Recycle Bin"]


class UndoFiler:
    def __init__(self, journal):
        self.journal = journal

    def undo(self, batch_id):
        return self.journal.undo(batch_id)


class FakeJournal:
    def batches(self, limit=100):
        return [dict(id="b1", kind="rename", title="Renamed 1 file", at=1.0, undone_at=None, entries=[])]


class FakeLibrary:
    def scans(self, comic_id=None):
        out = [dict(issue_id="b1", comic_id="B", series="Series B", number="1", year=2019, annual=False,
                    status="Downloaded", path="q:\\B\\b1.cbz", height=1400)]
        return [i for i in out if comic_id in (None, i["comic_id"])]

    def status(self):
        return dict(state="running", done=5, total=10, scans=1, digital=3, unknown=1, finished_at=None, error=None)

    def __init__(self):
        self.assigned = []

    def unmatched(self):
        return [dict(path="q:\\Other\\x 001.cbz", reason="folder isn't a series", size=10)]

    def duplicates(self):
        return [dict(comic_id="B", issue_id="b1", annual=False, series="Series B", number="1", files=[])]

    def variants(self, comic_id=None):
        out = [dict(path="q:\\B\\b1 (VC - X).cbz", comic_id="B", issue_id="b1", number="1", label="VC - X")]
        return [v for v in out if comic_id in (None, v["comic_id"])]

    known_paths = ()

    def known(self, path):
        import library_index
        for p in self.known_paths:
            if path and library_index._key(p) == library_index._key(path):
                return p
        return None

    def roots_now(self):
        return ("q:\\Comics",)

    def sample_file(self):
        return dict(path="q:\\Comics\\Pub B\\Series B\\b1 (digital) (Zone-Empire).cbz", comic_id="B", issue_id="b1",
                    annual=0, height=3056, size=27 * 2 ** 20, tags=["digital", "Zone-Empire"], grp="Zone-Empire")

    def assign(self, path, comic_id, issue_id, annual=False):
        if path != "q:\\Other\\x 001.cbz":
            raise ValueError("%s isn't in the library index" % path)
        self.assigned.append((path, comic_id, issue_id, annual))


class FakeRefresh:
    def __init__(self, st):
        self.st = st

    def status(self):
        return dict(self.st)


REFRESH_OK = {"synced_at": 1.0, "sync_error": None, "series": 2, "issues": 10, "cv": "off", "cv_due": 0, "cv_added": 0}


class FakeSource:
    """Built from the stored settings; its test search fails with the secrets in the message, to prove they're hidden."""

    def __init__(self, name, settings):
        self.name, self.settings = name, settings

    def search(self, pattern, limit, cancelled):
        if self.name == "dc":
            return Batch(None, [])
        secrets = [self.settings.get("password", "")] + [i.get("key", "") for i in self.settings.get("indexers", [])] \
            + [self.settings.get("sab", {}).get("key", "")]
        raise SourceError("auth", "refused: " + " ".join(secrets))

    def release(self, handle):
        pass

    def status(self):
        return "ok"


SECRETS = ["PW-easy-123", "KEY-idx-aaa", "KEY-idx-bbb", "KEY-sab-ccc"]
SOURCES = {"easynews": {"enabled": True, "user": "frank", "password": "PW-easy-123"},
           "usenet": {"enabled": True,
                      "indexers": [{"name": "AltHub", "url": "https://a.example", "key": "KEY-idx-aaa", "enabled": True},
                                   {"name": "B", "url": "https://b.example", "key": "KEY-idx-bbb", "enabled": False}],
                      "sab": {"url": "http://localhost:8085", "key": "KEY-sab-ccc", "category": "comics"}}}


class TestServer(unittest.TestCase):
    def start(self, airdc_status="ok", library=None, refresh=None, cv=None, covers=False, sources=False, filer=None,
              journal=None, editing=False, backup=None, tools=None):
        self.tmp = tempfile.TemporaryDirectory()
        db = os.path.join(self.tmp.name, "mylar.db")
        make_fixture_db(db)
        self.cat = catalogue.Catalogue(os.path.join(self.tmp.name, "app.db"))
        self.cat.sync_from_mylar(db)
        self.cfg = config.Config(port=0, mylar_db=db, mylar_base="http://x", mylar_api_key="SECRETKEY",
                                 annuals_on=True, airdc_url="http://127.0.0.1:5600", airdc_user="u",
                                 airdc_pass="SECRETPASS", staging_dir=self.tmp.name, search_gap=10, collect_wait=5)
        self.runner, self.dl = FakeRunner(), FakeDownloads()
        self.feed = Activity()
        self.mylar_fake, self.opened = FakeMylar(), []
        self.covers = FakeCovers(self.tmp.name) if covers else None
        self.sources = SourceSet(self.cat, FakeAir(airdc_status), self.cfg, build=FakeSource) if sources else None
        editor = None
        if editing:  # the real editor and journal on this catalogue; undo goes through the filer as in the app
            from editing import Editor
            from journal import Journal
            journal = Journal(self.cat.path, revert=lambda changes: editor.revert(changes))
            editor = Editor(self.cat, journal, lambda: self.cat.settings_get("switchover", 1), lambda: (self.tmp.name,))
            filer = UndoFiler(journal)
        self.srv = server.make_server(self.cfg, FakeAir(airdc_status), self.mylar_fake, self.runner, self.dl, port=0,
                                      feed=self.feed, library=library, catalogue=self.cat, refresh=refresh,
                                      covers=self.covers, cv=cv, open_file=self.opened.append, sources=self.sources,
                                      filer=filer, journal=journal, editor=editor,
                                      backup=backup(self) if backup else None, tools=tools)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.base = "http://127.0.0.1:%d" % self.srv.server_address[1]
        self.bodies = []

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.tmp.cleanup()

    def call(self, path, body=None):
        req = urllib.request.Request(self.base + path, data=json.dumps(body).encode() if body is not None else None,
                                     method="POST" if body is not None else "GET")
        req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                raw = r.read().decode()
                status = r.status
        except urllib.error.HTTPError as e:
            raw, status = e.read().decode(), e.code
        self.bodies.append(raw)
        try:
            return status, json.loads(raw)
        except ValueError:
            return status, raw

    def test_series_wanted_and_all(self):
        self.start()
        st, b = self.call("/api/series?mode=wanted")
        self.assertEqual((st, [s["wanted"] for s in b["series"]]), (200, [2]))
        st, b = self.call("/api/series?mode=all")
        self.assertEqual([s["missing"] for s in b["series"]], [4])
        st, b = self.call("/api/series/A/issues?mode=all")
        self.assertEqual([i["number"] for i in b["issues"]], ["2", "3", "6", "1"])

    def test_upgrade_mode(self):
        self.start(library=FakeLibrary())
        st, b = self.call("/api/series?mode=upgrade")
        self.assertEqual(st, 200)
        self.assertEqual([(s["comic_id"], s["name"], s["missing"]) for s in b["series"]], [("B", "Series B", 1)])
        st, b = self.call("/api/series/B/issues?mode=upgrade")
        self.assertEqual([(i["number"], i["status"], i["upgrade_from"]) for i in b["issues"]],
                         [("1", "Scan · 1400 px", "q:\\B\\b1.cbz")])
        st, b = self.call("/api/series/B/search", {"mode": "upgrade"})
        self.assertEqual(st, 200)
        self.assertEqual(self.runner.upgrade, [True])
        self.assertEqual(self.runner.submitted[0][2][0]["upgrade_from"], "q:\\B\\b1.cbz")
        st, b = self.call("/api/library")
        self.assertEqual((st, b["done"], b["total"]), (200, 5, 10))

    def test_upgrade_mode_needs_the_library_check(self):
        self.start()
        self.assertEqual(self.call("/api/series?mode=upgrade")[0], 503)

    def test_health_reports_run_id(self):
        self.start()
        first = self.call("/api/health")[1]["run"]
        self.assertTrue(first)
        self.assertEqual(self.call("/api/health")[1]["run"], first)
        self.tearDown()
        self.start()
        self.assertNotEqual(self.call("/api/health")[1]["run"], first)

    def test_health_airdcpp_down(self):
        self.start("unreachable")
        st, b = self.call("/api/health")
        self.assertEqual(b["airdcpp"], "unreachable")
        self.assertEqual(b["catalogue"], "ok")
        st, _ = self.call("/api/series?mode=wanted")
        self.assertEqual(st, 200)
        st, b = self.call("/api/series/A/search", {"mode": "wanted"})
        self.assertEqual(st, 409)
        self.assertEqual(b["error"], "AirDC++ isn't reachable at http://127.0.0.1:5600")
        self.assertEqual(self.runner.submitted, [])

    def test_search_route_adds_siblings_for_a_one_book_trade(self):
        self.start()
        for cid, name in (("L", "The Unbelievable Gwenpool: Lost In The Plot"),
                          ("H", "Gwenpool, The Unbelievable: Head of M.O.D.O.K.")):
            self.cat.add_series(cid, name, "2018", "Marvel", "q:\\" + cid, None)
            self.cat.add_cv_issues(cid, [dict(issue_id=cid + "1", number="1", cover_date="2018-01-01", store_date=None,
                                             cover_url=None, name=None)], now=1.0)
        c = sqlite3.connect(self.cat.path)
        c.execute("update series set format = 'trade' where comic_id in ('L', 'H')")
        c.commit()
        c.close()
        st, b = self.call("/api/series/L/search", {"mode": "wanted", "smart": True})
        self.assertEqual(st, 200)
        cid, series, issues = self.runner.submitted[0]
        self.assertEqual([(i["issue_id"], bool(i.get("sibling"))) for i in issues], [("L1", False), ("H1", True)])
        self.call("/api/series/A/search", {"mode": "wanted"})
        self.assertFalse(any(i.get("sibling") for i in self.runner.submitted[1][2]))

    def test_series_list_carries_format(self):
        self.start()
        self.cat.set_series_format("A", "trade", "you")
        rows = {r["comic_id"]: r["format"] for r in self.call("/api/series?mode=all")[1]["series"]}
        self.assertEqual(rows["A"], "trade")

    def test_search_subset(self):
        self.start()
        st, b = self.call("/api/series/A/search", {"mode": "all", "issue_ids": ["a3", "aa1"]})
        self.assertEqual((st, b), (200, {"job": "j1"}))
        cid, series, issues = self.runner.submitted[0]
        self.assertEqual((cid, series, [i["issue_id"] for i in issues]), ("A", "Series A", ["a3", "aa1"]))
        self.call("/api/series/A/search", {"mode": "all", "auto": True})
        self.assertEqual(self.runner.auto, [False, True])
        self.call("/api/series/A/search", {"mode": "all", "smart": True})
        self.assertEqual(self.runner.smart, [False, False, True])

    def test_library_lists(self):
        self.start(library=FakeLibrary())
        self.assertEqual(self.call("/api/library/unmatched")[1]["files"][0]["reason"], "folder isn't a series")
        self.assertEqual(self.call("/api/library/duplicates")[1]["issues"][0]["issue_id"], "b1")
        self.assertEqual(len(self.call("/api/library/variants")[1]["files"]), 1)
        self.assertEqual(self.call("/api/library/variants?comic_id=A")[1]["files"], [])

    def test_library_lists_need_the_index(self):
        self.start()
        self.assertEqual(self.call("/api/library/unmatched")[0], 503)

    def test_assign_validates(self):
        lib = FakeLibrary()
        self.start(library=lib)
        st, b = self.call("/api/library/assign", {"path": "q:\\Other\\x 001.cbz", "comic_id": "B", "issue_id": "b2"})
        self.assertEqual((st, b), (200, {"ok": True}))
        self.assertEqual(lib.assigned, [("q:\\Other\\x 001.cbz", "B", "b2", False)])
        st, b = self.call("/api/library/assign", {"path": "q:\\nope.cbz", "comic_id": "B", "issue_id": "b2"})
        self.assertEqual((st, b["error"]), (400, "q:\\nope.cbz isn't in the library index"))
        self.assertEqual(self.call("/api/library/assign", {"path": "x"})[0], 400)

    def dead(self, *iids):
        for t in (1.0, 2.0):
            self.cat.record_searches("A", [(i, i.startswith("aa"), False) for i in iids], time.time() - t)

    def test_search_skips_dead_ends(self):
        self.start()
        self.dead("a2")
        self.call("/api/series/A/search", {"mode": "wanted"})
        self.assertEqual([i["issue_id"] for i in self.runner.submitted[0][2]], ["aa1"])

    def test_search_all_dead_ends_400(self):
        self.start()
        self.dead("a2", "aa1")
        st, b = self.call("/api/series/A/search", {"mode": "wanted"})
        self.assertEqual((st, b["error"]),
                         (400, "All of this series' missing issues are dead ends — tick them to search anyway"))

    def test_ticked_dead_end_is_searched(self):
        self.start()
        self.dead("a2")
        self.call("/api/series/A/search", {"mode": "wanted", "issue_ids": ["a2"]})
        self.assertEqual([i["issue_id"] for i in self.runner.submitted[0][2]], ["a2"])

    def test_dead_end_shown_with_retry_date(self):
        self.start()
        self.dead("a2")
        i = {x["issue_id"]: x for x in self.call("/api/series/A/issues?mode=wanted")[1]["issues"]}["a2"]
        self.assertEqual(i["status"], "Dead end")
        self.assertGreater(i["retry_after"], time.time())

    def test_jobs_and_download_and_queue(self):
        self.start()
        self.assertEqual(self.call("/api/jobs/j1")[1]["state"], "done")
        self.assertEqual(self.call("/api/jobs/nope")[0], 404)
        st, b = self.call("/api/download", {"job": "j1", "picks": ["1:R1"]})
        self.assertEqual((st, b["results"][0]["ok"]), (200, True))
        self.assertEqual(self.dl.queued, [("j1", ["1:R1"])])
        self.assertEqual(self.call("/api/queue"), (200, {"items": []}))

    def test_activity_feed(self):
        self.start()
        self.feed.add("airdc", "one")
        n = self.feed.add("search", "two", ["detail line"])
        st, b = self.call("/api/activity")
        self.assertEqual((st, [e["msg"] for e in b["entries"]]), (200, ["one", "two"]))
        st, b = self.call("/api/activity?after=%d" % (n - 1))
        self.assertEqual([(e["msg"], e["detail"]) for e in b["entries"]], [("two", ["detail line"])])
        self.assertEqual(self.call("/api/activity?after=x")[0], 400)

    def test_bad_requests(self):
        self.start()
        self.assertEqual(self.call("/api/series?mode=bogus")[0], 400)
        self.assertEqual(self.call("/api/download", {"picks": "x"})[0], 400)
        self.assertEqual(self.call("/api/nope")[0], 404)

    def test_db_error_503(self):
        self.start()
        for suffix in ("-wal", "-shm"):
            if os.path.exists(self.cat.path + suffix):
                os.remove(self.cat.path + suffix)
        with open(self.cat.path, "wb") as f:
            f.write(b"not a database" * 100)
        st, b = self.call("/api/series?mode=wanted")
        self.assertEqual(st, 503)
        self.assertTrue(b["error"].startswith("Catalogue unreadable"))

    def test_health_reports_catalogue(self):
        self.start()
        b = self.call("/api/health")[1]
        self.assertEqual(b["catalogue"], "ok")
        self.assertNotIn("mylar_db", b)

    def test_health_reports_a_failed_sync(self):
        self.start(refresh=FakeRefresh(dict(REFRESH_OK, sync_error="database is locked")))
        self.assertEqual(self.call("/api/health")[1]["catalogue"], "Mylar sync failed: database is locked")

    def test_catalogue_status(self):
        self.start(refresh=FakeRefresh(REFRESH_OK))
        st, b = self.call("/api/catalogue")
        self.assertEqual((st, b["series"], b["cv"]), (200, 2, "off"))

    def test_catalogue_status_without_refresh(self):
        self.start()
        self.assertEqual(self.call("/api/catalogue")[0], 503)

    def test_series_read_from_catalogue_not_mylar(self):
        self.start()
        os.remove(self.cfg.mylar_db)  # the Mylar DB is gone, the catalogue still answers
        st, b = self.call("/api/series?mode=wanted")
        self.assertEqual((st, [s["comic_id"] for s in b["series"]]), (200, ["A"]))
        st, b = self.call("/api/series/A/issues?mode=all")
        self.assertEqual([i["number"] for i in b["issues"]], ["2", "3", "6", "1"])

    def test_no_secrets(self):
        self.start()
        for p in ("/api/health", "/api/series?mode=all", "/api/series/A/issues?mode=all", "/api/jobs/j1", "/api/queue", "/"):
            self.call(p)
        self.call("/api/series/A/search", {"mode": "all"})
        for body in self.bodies:
            self.assertNotIn("SECRETPASS", body)
            self.assertNotIn("SECRETKEY", body)

    def raw(self, path):
        try:
            with urllib.request.urlopen(self.base + path, timeout=10) as r:
                return r.status, r.read(), dict(r.headers)
        except urllib.error.HTTPError as e:
            return e.code, e.read(), dict(e.headers)

    def test_shelf(self):
        self.start(library=FakeLibrary())
        st, b = self.call("/api/shelf")
        self.assertEqual(st, 200)
        self.assertEqual([s["comic_id"] for s in b["series"]], ["A", "B"])
        self.assertEqual(b["publishers"], ["Pub A", "Pub B"])
        self.assertEqual(b["index"], "running")
        self.assertEqual(set(b["series"][0]) >= {"total", "have", "digital", "wanted", "scans", "ongoing"}, True)

    def test_pages_before_index(self):
        self.start()  # no library index at all
        st, b = self.call("/api/shelf")
        self.assertEqual((st, b["index"]), (200, None))
        self.assertEqual(b["library"], {"state": None, "indexed": False, "error": None})
        st, g = self.call("/api/series/A/gallery")
        self.assertEqual((st, g["library"]["indexed"]), (200, False))
        self.assertEqual(self.call("/api/dead-ends")[0], 200)

    def test_pages_say_where_counts_come_from(self):
        lib = FakeLibrary()
        lib.status = lambda: dict(state="error", done=0, total=0, error="q: not reachable")
        self.start(library=lib)
        self.assertEqual(self.call("/api/shelf")[1]["library"],
                         {"state": "error", "indexed": False, "error": "q: not reachable"})
        self.cat.replace_files([], 123.0)
        st, g = self.call("/api/series/A/gallery")
        self.assertEqual(g["library"], {"state": "error", "indexed": True, "error": "q: not reachable"})

    def test_gallery_and_404(self):
        self.start()
        st, b = self.call("/api/series/A/gallery")
        self.assertEqual((st, b["series"]["name"]), (200, "Series A"))
        self.assertEqual([i["issue_id"] for i in b["issues"]][:2], ["a1", "a2"])
        self.assertEqual(self.call("/api/series/nope/gallery")[0], 404)

    def test_dead_ends_page(self):
        self.start()
        self.cat.record_searches("A", [("a2", False, False)], time.time() - 10)
        self.cat.record_searches("A", [("a2", False, False)], time.time())
        st, b = self.call("/api/dead-ends")
        self.assertEqual([(d["issue_id"], d["series"], d["searched"]) for d in b["issues"]], [("a2", "Series A", 2)])

    def test_cover_served_with_type(self):
        self.start(covers=True)
        st, data, h = self.raw("/api/cover/issue/A/a1?annual=0&size=large")
        self.assertEqual((st, data, h["Content-Type"]), (200, JPEG, "image/jpeg"))
        self.assertIn("max-age", h["Cache-Control"])
        self.assertEqual(self.covers.asked[-1], ("A", "a1", 0, "large"))
        self.raw("/api/cover/issue/A/aa1?annual=1")
        self.assertEqual(self.covers.asked[-1], ("A", "aa1", 1, "small"))
        st, data, h = self.raw("/api/cover/series/A")
        self.assertEqual((st, h["Content-Type"]), (200, "image/jpeg"))

    def test_cover_404(self):
        self.start(covers=True)
        self.assertEqual(self.raw("/api/cover/issue/A/a2?annual=0&size=small")[0], 404)
        self.assertEqual(self.raw("/api/cover/series/B")[0], 404)
        self.assertEqual(self.raw("/api/cover/issue/A/a1?size=huge")[0], 400)

    def test_file_only_for_indexed_paths(self):
        lib = FakeLibrary()
        real = os.path.join(tempfile.gettempdir(), "mad-test-file.cbz")
        with open(real, "wb") as f:
            f.write(b"PK" + b"z" * 3_000_000)
        self.addCleanup(os.remove, real)
        lib.known_paths = (real,)
        self.start(library=lib)
        q = urllib.parse.quote
        st, data, h = self.raw("/api/file?path=" + q(real.upper()))
        self.assertEqual((st, len(data)), (200, 3_000_002))
        self.assertEqual(h["Content-Disposition"], "attachment; filename*=UTF-8''mad-test-file.cbz")
        for bad in (os.path.join(os.path.dirname(real), "..", "config.ini"), os.path.join(self.tmp.name, "mylar.db"),
                    "", "nope"):
            self.assertEqual(self.raw("/api/file?path=" + q(bad))[0], 404, bad)
        self.assertEqual(self.raw("/api/file")[0], 404)

    def test_download_cancelled_midway_is_not_an_error(self):
        # a browser that drops a download (or a cover it no longer needs) is normal: no traceback, no 500 written
        import contextlib, io, socket
        lib = FakeLibrary()
        real = os.path.join(tempfile.gettempdir(), "mad-test-cancel.cbz")
        with open(real, "wb") as f:
            f.write(b"PK" + b"z" * 64_000_000)
        self.addCleanup(os.remove, real)
        lib.known_paths = (real,)
        self.start(library=lib)
        err = io.StringIO()
        with self.assertNoLogs(level="WARNING"), contextlib.redirect_stderr(err):
            s = socket.create_connection(self.srv.server_address[:2], timeout=10)
            s.sendall(("GET /api/file?path=%s HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n" % urllib.parse.quote(real)).encode())
            s.recv(65536)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, b"\x01\x00\x00\x00\x00\x00\x00\x00")  # reset, not FIN
            s.close()
            deadline = time.time() + 10
            while time.time() < deadline and any("process_request" in t.name for t in threading.enumerate()):
                time.sleep(0.05)
        self.assertFalse(any("process_request" in t.name for t in threading.enumerate()), "handler still running")
        self.assertEqual(err.getvalue(), "")

    def test_open_only_for_indexed_paths(self):
        lib = FakeLibrary()
        real = os.path.join(tempfile.gettempdir(), "mad-open-b1.cbz")
        open(real, "wb").close()
        self.addCleanup(os.remove, real)
        lib.known_paths = (real,)
        self.start(library=lib)
        self.assertEqual(self.call("/api/open", {"path": real.upper()}), (200, {"ok": True}))
        self.assertEqual(self.opened, [real])
        self.assertEqual(self.call("/api/open", {"path": "c:\\windows\\notepad.exe"})[0], 404)
        self.assertEqual(self.call("/api/open", {"path": 5})[0], 404)
        lib.known_paths = (real, os.path.join(self.tmp.name, "gone.cbz"))  # indexed, then deleted
        self.assertEqual(self.call("/api/open", {"path": os.path.join(self.tmp.name, "gone.cbz")})[0], 404)
        self.assertEqual(self.opened, [real])

    def test_cv_search_marks_catalogue_and_needs_key(self):
        self.start()
        self.assertEqual(self.call("/api/cv/search?q=Invincible")[0], 503)
        self.tearDown()
        self.start(cv=FakeCV())
        st, b = self.call("/api/cv/search?q=Invincible")
        self.assertEqual([(r["volume_id"], r["in_catalogue"]) for r in b["results"]], [("A", True), ("17993", False)])
        self.assertEqual(self.call("/api/cv/search?q=x")[0], 400)
        self.assertEqual(self.call("/api/cv/search")[0], 400)

    def test_add_series(self):
        self.start()
        st, b = self.call("/api/series/add", {"volume_id": "17993"})
        self.assertEqual((st, b["ok"]), (200, True))
        self.assertIn("17993", b["message"])
        self.assertEqual(self.mylar_fake.added, ["17993"])
        st, b = self.call("/api/series/add", {"volume_id": "666"})
        self.assertEqual(st, 502)
        self.assertIn("no such id", b["error"])
        for bad in ({}, {"volume_id": "12; drop"}, {"volume_id": 5}, None):
            self.assertEqual(self.call("/api/series/add", bad if bad is not None else [])[0], 400)

    def test_settings_round_trip_and_validation(self):
        self.start(library=FakeLibrary())
        st, b = self.call("/api/settings")
        self.assertEqual(b["fields"], ["number", "year", "cover_date", "tags", "group", "height", "source", "size"])
        self.assertEqual(b["display"], server.DISPLAY_DEFAULT)
        self.assertEqual((b["library_roots"], b["comicvine"]), (["q:\\Comics"], False))
        self.assertEqual(b["comicvine_from"], "")
        new = {"cards": ["height", "number"], "list": ["size", "year", "tags"]}
        self.assertEqual(self.call("/api/settings", {"display": new}), (200, {"display": new}))
        self.assertEqual(self.call("/api/settings")[1]["display"], new)  # order kept
        for bad in ({"display": {"cards": ["nope"], "list": []}}, {"display": {"cards": ["year", "year"], "list": []}},
                    {"display": {"cards": []}}, {"display": "x"}, {}):
            self.assertEqual(self.call("/api/settings", bad)[0], 400, bad)
        self.assertEqual(self.call("/api/settings")[1]["display"], new)

    def test_switchover_setting(self):
        self.start(library=FakeLibrary())
        st, b = self.call("/api/settings")
        self.assertEqual((b["switchover"], b["naming"], b["naming_default"]),
                         (1, "{series} {number} ({year}) {tags}", "{series} {number} ({year}) {tags}"))
        self.assertEqual(self.call("/api/settings", {"switchover": 2}), (200, {"switchover": 2}))
        self.assertEqual(self.call("/api/settings")[1]["switchover"], 2)
        for bad in (0, 4, "2", None, True):
            self.assertEqual(self.call("/api/settings", {"switchover": bad})[0], 400, bad)
        self.assertEqual(self.call("/api/settings")[1]["display"], server.DISPLAY_DEFAULT)  # untouched

    def test_naming_setting_validated(self):
        self.start(library=FakeLibrary())
        self.assertEqual(self.call("/api/settings", {"naming": "{series} - {number}"}), (200, {"naming": "{series} - {number}"}))
        st, b = self.call("/api/settings", {"naming": "{series} {nope}"})
        self.assertEqual(st, 400)
        self.assertIn("nope", b["error"])
        self.assertEqual(self.call("/api/settings")[1]["naming"], "{series} - {number}")

    def test_naming_preview(self):
        self.start(library=FakeLibrary())
        st, b = self.call("/api/naming/preview", {"template": "{series} {number} ({year}) {tags}"})
        self.assertEqual((st, b), (200, {"old": "b1 (digital) (Zone-Empire).cbz",
                                         "new": "Series B 001 (2019) (digital) (Zone-Empire).cbz"}))
        st, b = self.call("/api/naming/preview", {"template": "{series} {number} [{height}] {size}"})
        self.assertEqual(b["new"], "Series B 001 [3056px] 27.0 MB.cbz")
        self.assertEqual(self.call("/api/naming/preview", {"template": "{bad}"})[0], 400)
        lib = FakeLibrary()
        lib.sample_file = lambda: None
        self.tearDown()
        self.start(library=lib)
        self.assertEqual(self.call("/api/naming/preview", {"template": "{series} {number}"}), (200, {"old": None, "new": None}))

    def test_comicvine_key_typed_in_settings(self):
        cv = FakeCV()
        cv.api_key = ""
        self.start(cv=cv, library=FakeLibrary())
        self.assertEqual(self.call("/api/cv/search?q=Invincible")[0], 503)
        b = self.call("/api/settings")[1]
        self.assertEqual((b["comicvine"], b["comicvine_from"]), (False, ""))
        key = "0123456789abcdef0123456789ABCDEF01234567"
        st, b = self.call("/api/settings/comicvine", {"key": "  %s " % key})
        self.assertEqual((st, b), (200, {"comicvine": True, "comicvine_from": "settings"}))
        self.assertEqual(cv.api_key, key)  # applied at once: no restart
        self.assertEqual(self.call("/api/cv/search?q=Invincible")[0], 200)
        self.assertEqual(self.cat.settings_get("comicvine_key", ""), key)
        self.assertNotIn(key, json.dumps(self.call("/api/settings")[1]))
        self.assertNotIn(key, json.dumps(self.call("/api/activity")[1]))
        self.assertEqual(self.call("/api/settings/comicvine", {"key": {"set": True}})[1]["comicvine_from"], "settings")
        for bad in ({"key": "short"}, {"key": "g" * 40}, {"key": 5}, {}, []):
            self.assertEqual(self.call("/api/settings/comicvine", bad)[0], 400, bad)
        self.assertEqual(cv.api_key, key)
        st, b = self.call("/api/settings/comicvine", {"key": ""})  # cleared: back to config.ini's (none here)
        self.assertEqual((st, b), (200, {"comicvine": False, "comicvine_from": ""}))
        self.assertEqual((cv.api_key, self.cat.settings_get("comicvine_key", "")), ("", ""))

    def test_health_catalogue_ok_with_sync_off_at_position_3(self):
        self.start(refresh=FakeRefresh(dict(REFRESH_OK, sync_error="off (switchover position 3)")))
        self.cat.settings_set("switchover", 3)
        self.assertEqual(self.call("/api/health")[1]["catalogue"], "ok")  # the sync is off on purpose, not failing

    def test_health_mylar_off_at_position_3(self):
        self.start()
        self.cat.settings_set("switchover", 3)
        st, b = self.call("/api/health")
        self.assertEqual(b["mylar_api"], "off")
        self.assertEqual(self.mylar_fake.pings, 0)

    def test_add_series_at_position_3_uses_comicvine(self):
        self.start(cv=FakeCV(), library=FakeLibrary())
        self.cat.settings_set("switchover", 3)
        st, b = self.call("/api/series/add", {"volume_id": "17993"})
        self.assertEqual((st, b["ok"]), (200, True))
        self.assertEqual(self.mylar_fake.added, [])
        self.assertEqual([i["number"] for i in self.cat.missing_issues("17993", "all", False, "2026-12-23")], ["1", "2"])
        self.assertEqual(self.cat.comic_location("17993"), os.path.join("q:\\Comics", "Image", "Invincible", "V2003"))
        self.assertEqual(self.call("/api/series/add", {"volume_id": "17993"})[0], 409)
        self.tearDown()
        self.start()
        self.cat.settings_set("switchover", 3)
        self.assertEqual(self.call("/api/series/add", {"volume_id": "17993"})[0], 503)

    def test_add_series_takes_a_format(self):
        self.start(cv=FakeCV(), library=FakeLibrary())
        self.cat.settings_set("switchover", 3)
        self.assertEqual(self.call("/api/series/add", {"volume_id": "17993", "format": "trade"})[0], 200)
        self.assertEqual(self.cat.series_detail("17993")["format"], "trade")
        self.assertEqual(self.call("/api/series/add", {"volume_id": "1", "format": "comic"})[0], 400)

    def test_trades_routes(self):
        self.start()
        st, b = self.call("/api/series/A/trades")
        self.assertEqual((st, b["setting"], b["in_catalogue"], b["on_comicvine"], b["hidden"]), (200, "show", [], [], 0))
        st, b = self.call("/api/series/A/trades/hide", {"volume_id": "901", "hidden": True})
        self.assertEqual(st, 200)
        self.assertEqual(self.call("/api/series/A/trades")[1]["hidden"], 1)
        self.assertEqual(self.call("/api/series/A/trades/hide", {"volume_id": "x;", "hidden": True})[0], 400)
        self.assertEqual(self.call("/api/series/nope/trades")[0], 404)

    def test_add_series_at_position_2_uses_mylar(self):
        self.start(cv=FakeCV())
        self.cat.settings_set("switchover", 2)
        self.assertEqual(self.call("/api/series/add", {"volume_id": "17993"})[0], 200)
        self.assertEqual(self.mylar_fake.added, ["17993"])

    def test_filing_routes_need_position_2(self):
        f = FakeFiler()
        self.start(filer=f, journal=FakeJournal())
        calls = [("/api/rename?comic_id=B", None), ("/api/rename", {"keys": ["k1"]}),
                 ("/api/duplicates/keep", {"key": "k1"}), ("/api/variants/move", {"key": "k1"})]
        for path, body in calls:
            st, b = self.call(path, body)
            self.assertEqual((st, b["error"]), (409, "Needs switchover position 2 or 3"), path)
        self.assertEqual(f.calls, [])
        self.cat.settings_set("switchover", 2)
        self.assertEqual(self.call("/api/rename?comic_id=B")[1]["items"][0]["new_name"], "Series B 001 (2019).cbz")
        self.assertEqual(self.call("/api/rename", {"keys": ["k1"]})[1]["renamed"], 1)
        self.assertEqual(self.call("/api/duplicates/keep", {"key": "k1"})[1]["recycled"], 1)
        self.assertEqual(self.call("/api/duplicates/keep", {"key": "gone"})[0], 404)
        self.assertEqual(self.call("/api/variants/move", {"key": "k1"})[1]["batch"], "b3")
        for path, bad in (("/api/rename", {"keys": "k1"}), ("/api/rename", {"keys": [1]}), ("/api/duplicates/keep", {}),
                          ("/api/variants/move", {"key": 5})):
            self.assertEqual(self.call(path, bad)[0], 400, (path, bad))
        self.assertEqual(f.calls[0], ("preview", "B"))

    def test_journal_and_undo_routes(self):
        self.start(filer=FakeFiler(), journal=FakeJournal())
        st, b = self.call("/api/journal")
        self.assertEqual((st, [x["id"] for x in b["batches"]]), (200, ["b1"]))
        self.assertEqual(self.call("/api/journal/b1/undo", {}), (200, {"problems": ["Restore q:\\B\\b1.cbz from the Recycle Bin"]}))
        self.assertEqual(self.call("/api/journal/ffff/undo", {})[0], 404)
        self.assertEqual(self.call("/api/journal/dddd/undo", {})[0], 409)

    def test_retry_route(self):
        self.start()
        self.assertEqual(self.call("/api/filing/retry", {"issue_id": "a2"}), (200, {"ok": True}))
        self.assertEqual(self.call("/api/filing/retry", {"issue_id": "zz"})[0], 404)
        self.assertEqual(self.call("/api/filing/retry", {"issue_id": 3})[0], 400)

    def test_js_served_as_javascript(self):
        self.start()
        js = os.path.join(server.STATIC, "js")
        made = not os.path.isdir(js)
        os.makedirs(js, exist_ok=True)
        probe = os.path.join(js, "_probe.js")
        with open(probe, "w") as f:
            f.write("export const x = 1;")
        self.addCleanup(lambda: (os.remove(probe), made and os.rmdir(js)))
        for name, ctype in (("js/_probe.js", "text/javascript; charset=utf-8"),):
            st, _, h = self.raw("/static/" + name)
            self.assertEqual((st, h["Content-Type"]), (200, ctype))
        self.assertTrue(self.raw("/")[2]["Content-Type"].startswith("text/html"))

    def test_no_secrets_in_new_routes(self):
        self.start(library=FakeLibrary(), cv=FakeCV(), covers=True)
        for p in ("/api/shelf", "/api/series/A/gallery", "/api/dead-ends", "/api/settings", "/api/cv/search?q=Inv"):
            self.call(p)
        self.call("/api/series/add", {"volume_id": "666"})
        self.call("/api/settings", {"display": {"cards": ["nope"], "list": []}})
        for body in self.bodies:
            self.assertNotIn("SECRETPASS", body)
            self.assertNotIn("SECRETKEY", body)

    def test_index_served(self):
        self.start()
        st, b = self.call("/")
        self.assertEqual(st, 200)
        self.assertIn("<html", b.lower())

    def test_static_traversal(self):
        self.start()
        self.assertEqual(self.call("/static/../config.ini")[0], 404)
        self.assertEqual(self.call("/static/..%5Cconfig.ini")[0], 404)

    def test_binds_localhost(self):
        self.start()
        self.assertEqual(self.srv.server_address[0], "127.0.0.1")


if __name__ == "__main__":
    unittest.main()


class TestEditRoutes(unittest.TestCase):
    start, call, tearDown = TestServer.start, TestServer.call, TestServer.tearDown

    def open(self, position=3):
        self.start(editing=True)
        if position != 1:
            self.assertEqual(self.call("/api/settings", {"switchover": position})[0], 200)

    def skip(self, iid="a2", status="Skipped"):
        return self.call("/api/series/A/issues/status", {"issues": [{"issue_id": iid, "annual": False}],
                                                         "status": status})

    def gallery_status(self, iid="a2"):
        g = self.call("/api/series/A/gallery")[1]
        return next(i["status"] for i in g["issues"] if i["issue_id"] == iid)

    def test_edit_routes_closed_below_3(self):
        self.open(2)
        self.assertEqual(self.skip(), (409, {"error": "Editing opens at position 3"}))
        self.assertEqual(self.call("/api/series/A/edit", {"paused": True})[0], 409)
        self.assertEqual(self.gallery_status(), "Wanted")

    def test_skip_and_undo_through_history(self):
        self.open()
        st, b = self.skip()
        self.assertEqual((st, b["changed"]), (200, 1))
        self.assertEqual(self.gallery_status(), "Skipped")
        [h] = self.call("/api/journal")[1]["batches"]
        self.assertEqual((h["id"], h["kind"], h["title"]), (b["batch"], "edit", "Skipped 1 issue of Series A (2020)"))
        self.assertEqual(h["entries"][0]["change"]["label"], "Series A #2")
        self.assertEqual(self.call("/api/journal/%s/undo" % b["batch"], {}), (200, {"problems": []}))
        self.assertEqual(self.gallery_status(), "Wanted")

    def test_format_and_trades_edits_through_the_route(self):
        self.open()
        st, b = self.call("/api/series/A/edit", {"format": "trade"})
        self.assertEqual((st, b["series"]["format"]), (200, "trade"))
        st, b = self.call("/api/series/A/edit", {"trades": "collect"})
        self.assertEqual((st, b["series"]["trades"]), (200, "collect"))
        self.assertEqual(self.call("/api/series/A/edit", {"format": "comic"})[0], 400)
        self.assertEqual(self.call("/api/series/A/gallery")[1]["detail"]["format"], "trade")

    def test_series_edit_and_detail_in_gallery(self):
        self.open()
        st, b = self.call("/api/series/A/edit", {"paused": True})
        self.assertEqual((st, b["series"]["paused"]), (200, True))
        d = self.call("/api/series/A/gallery")[1]["detail"]
        self.assertEqual((d["name"], d["paused"], d["skip_annuals"]), ("Series A", True, False))
        self.assertEqual(self.call("/api/series?mode=wanted")[1]["series"], [])

    def test_switch_back_blocked_after_an_edit(self):
        self.open()
        self.skip()
        self.assertTrue(self.call("/api/settings")[1]["catalogue_edited"])
        for pos in (1, 2):
            self.assertEqual(self.call("/api/settings", {"switchover": pos}),
                             (409, {"error": "Your edits would be overwritten by Mylar's"}))
        self.assertEqual(self.call("/api/settings", {"switchover": 3})[0], 200)
        self.assertEqual(self.call("/api/settings")[1]["switchover"], 3)

    def test_switch_back_allowed_before_any_edit(self):
        self.open()
        self.assertFalse(self.call("/api/settings")[1]["catalogue_edited"])
        self.assertEqual(self.call("/api/settings", {"switchover": 2})[0], 200)

    def test_edit_routes_need_json_and_local(self):
        self.open()
        req = urllib.request.Request(self.base + "/api/series/A/issues/status", method="POST",
                                     data=b'{"issues": [{"issue_id": "a2"}], "status": "Skipped"}')
        req.add_header("Content-Type", "text/plain")
        with self.assertRaises(urllib.error.HTTPError):
            urllib.request.urlopen(req, timeout=10)
        self.assertEqual(self.gallery_status(), "Wanted")

    def test_bad_bodies_400(self):
        self.open()
        path = "/api/series/A/issues/status"
        for body in ({"status": "Skipped"}, {"issues": [], "status": "Skipped"}, {"issues": [{"issue_id": 5}],
                     "status": "Skipped"}, {"issues": [{"issue_id": "a2", "annual": "no"}], "status": "Skipped"},
                     {"issues": [{"issue_id": "a2"}], "status": "Ignored"}, [1]):
            self.assertEqual(self.call(path, body)[0], 400, body)
        self.assertEqual(self.call("/api/series/A/edit", {"name": ""})[0], 400)
        self.assertEqual(self.call("/api/series/nope/edit", {"paused": True})[0], 404)
        self.assertEqual(self.gallery_status(), "Wanted")

    def test_no_editor_503(self):
        self.start()
        self.assertEqual(self.skip()[0], 503)


class TestSourceSettings(unittest.TestCase):
    start, call, tearDown = TestServer.start, TestServer.call, TestServer.tearDown

    def stored(self):
        return self.cat.settings_get("sources", {})

    def test_settings_never_return_secrets(self):
        self.start(sources=True)
        st, b = self.call("/api/settings/sources", SOURCES)
        self.assertEqual(st, 200, b)
        self.assertEqual(b["easynews"]["password"], {"set": True})
        self.assertEqual([i["key"] for i in b["usenet"]["indexers"]], [{"set": True}, {"set": True}])
        self.assertEqual(b["usenet"]["sab"]["key"], {"set": True})
        self.assertEqual(b["easynews"]["user"], "frank")
        self.assertIn("statuses", b)
        self.assertIn("mylar_indexers", b)
        self.assertEqual(self.stored()["easynews"]["password"], "PW-easy-123")
        self.call("/api/settings/sources")
        self.call("/api/settings")
        st, h = self.call("/api/health")
        self.assertEqual(h["sources"], {"dc": "ok", "easynews": "ok", "usenet": "ok"})
        for name in ("easynews", "usenet"):
            st, t = self.call("/api/sources/%s/test" % name, {})
            self.assertEqual((st, t["ok"]), (200, False))
            self.assertIn("refused", t["message"])
        st, t = self.call("/api/sources/dc/test", {})
        self.assertTrue(t["ok"])
        st, _ = self.call("/api/sources/nope/test", {})
        self.assertEqual(st, 404)
        for body in self.bodies:
            for secret in SECRETS:
                self.assertNotIn(secret, body)

    def test_omitted_secret_is_kept_and_empty_clears(self):
        self.start(sources=True)
        self.call("/api/settings/sources", SOURCES)
        self.call("/api/settings/sources", {"easynews": {"user": "frank2"}})
        self.assertEqual((self.stored()["easynews"]["user"], self.stored()["easynews"]["password"]), ("frank2", "PW-easy-123"))
        self.call("/api/settings/sources", {"easynews": {"password": {"set": True}}})
        self.assertEqual(self.stored()["easynews"]["password"], "PW-easy-123")
        idx = [{"name": "AltHub", "url": "https://a.example/v2", "key": {"set": True}, "enabled": True},
               {"name": "C", "was": "B", "url": "https://b.example", "enabled": True}]
        st, b = self.call("/api/settings/sources", {"usenet": {"indexers": idx}})
        self.assertEqual(st, 200, b)
        self.assertEqual([(i["name"], i["url"], i["key"]) for i in self.stored()["usenet"]["indexers"]],
                         [("AltHub", "https://a.example/v2", "KEY-idx-aaa"), ("C", "https://b.example", "KEY-idx-bbb")])
        self.assertEqual(self.stored()["usenet"]["sab"]["key"], "KEY-sab-ccc")
        st, b = self.call("/api/settings/sources", {"easynews": {"password": ""}})
        self.assertEqual(b["easynews"]["password"], {"set": False})
        self.assertEqual(self.stored()["easynews"]["password"], "")

    def test_sources_validation(self):
        self.start(sources=True)
        bad = [
            {"usenet": {"indexers": [{"name": "A", "url": "ftp://a.example", "key": "k"}]}},
            {"usenet": {"indexers": [{"name": "A", "url": "https://a.example", "key": "k"},
                                     {"name": "a", "url": "https://b.example", "key": "k"}]}},
            {"usenet": {"indexers": [{"name": " ", "url": "https://a.example", "key": "k"}]}},
            {"usenet": {"sab": {"category": " Comic-Related "}}},
            {"usenet": {"sab": {"url": "javascript:alert(1)"}}},
            {"easynews": {"enabled": "yes"}},
            {"easynews": {"password": 5}},
            ["not", "a", "dict"],
        ]
        for body in bad:
            st, b = self.call("/api/settings/sources", body)
            self.assertEqual(st, 400, (body, b))
        self.assertEqual(self.stored(), {})

    def test_rules_round_trip_and_400(self):
        self.start(sources=True)
        st, b = self.call("/api/settings")
        self.assertEqual((b["rules"], b["rule_types"]), (scoring.DEFAULT_RULES, list(scoring.TYPES)))
        rules = [{"label": "c2c", "type": "contains", "value": "c2c", "score": 3}]
        st, b = self.call("/api/settings", {"rules": rules})
        self.assertEqual((st, b["rules"]), (200, rules))
        self.assertEqual(self.call("/api/settings")[1]["rules"], rules)
        self.assertEqual(self.sources.rules(), rules)
        st, b = self.call("/api/settings", {"rules": [{"label": "oops", "type": "regex", "value": "(", "score": 1}]})
        self.assertEqual(st, 400)
        self.assertIn("oops", b["error"])
        self.assertEqual(self.call("/api/settings")[1]["rules"], rules)
        st, b = self.call("/api/settings", {"display": {"cards": ["number"], "list": ["number"]}})
        self.assertEqual(st, 200, b)

    def test_search_needs_one_working_source_not_airdc(self):
        self.start(airdc_status="unreachable", sources=True)
        self.cat.settings_set("sources", {"dc": {"enabled": True}, "easynews": {"enabled": True, "user": "u", "password": "p"}})
        self.sources.reload()
        self.sources.get("dc").status = lambda: "unreachable"
        st, b = self.call("/api/series/A/search", {})
        self.assertEqual(st, 200, b)
        self.cat.settings_set("sources", {"easynews": {"enabled": False}})
        self.sources.reload()
        st, b = self.call("/api/series/A/search", {})
        self.assertEqual(st, 409)
        self.assertIn("AirDC++ isn't reachable", b["error"])

    def test_cross_site_posts_are_refused(self):
        import http.client
        self.start(sources=True)
        port = self.srv.server_address[1]

        def post(headers, path="/api/settings/sources", body=b'{"easynews": {"enabled": true}}'):
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            c.request("POST", path, body=body, headers=headers)
            r = c.getresponse()
            r.read()
            c.close()
            return r.status
        self.assertEqual(post({"Content-Type": "text/plain"}), 403)
        self.assertEqual(post({"Content-Type": "application/json", "Origin": "https://evil.example"}), 403)
        self.assertEqual(post({"Content-Type": "application/json", "Host": "evil.example:%d" % port}), 403)
        self.assertEqual(self.stored(), {})
        self.assertEqual(post({"Content-Type": "application/json", "Origin": "http://127.0.0.1:%d" % port}), 200)
        self.assertEqual(post({"Content-Type": "application/json; charset=utf-8", "Host": "localhost:%d" % port}), 200)


class TestBackupRoutes(TestServer):
    def test_back_up_now_and_folder_setting(self):
        import datetime as dt
        import backups

        def make(t):
            return backups.Scheduler(t.cat.path, lambda: t.cat.settings_get("backup_dir", os.path.join(t.tmp.name, "bk")),
                                     t.feed, clock=lambda: dt.datetime(2026, 12, 24, 9, 5))
        self.start(backup=make)
        st, b = self.call("/api/backups")
        self.assertEqual((st, b["newest"], b["kept"]), (200, None, 0))
        self.assertEqual(b["folder"], os.path.join(self.tmp.name, "bk"))
        st, b = self.call("/api/backups", {})
        self.assertEqual((st, b["kept"], b["newest"]["at"]), (200, 1, "2026-12-24T09:05:00"))
        other = os.path.join(self.tmp.name, "elsewhere")
        self.assertEqual(self.call("/api/settings", {"backup_dir": other}), (200, {"backup_dir": other}))
        self.assertEqual(self.call("/api/backups")[1]["folder"], other)
        self.assertEqual(self.call("/api/settings")[1]["backup_dir"], other)
        self.assertEqual(self.call("/api/settings", {"backup_dir": "relative"})[0], 400)


class TestFilingSwitches(TestServer):
    def test_convert_and_tag_switches(self):
        self.start()
        b = self.call("/api/settings")[1]
        self.assertEqual((b["convert_cbr"], b["write_comicinfo"]), (True, True))
        self.assertEqual(self.call("/api/settings", {"convert_cbr": False}), (200, {"convert_cbr": False}))
        self.assertEqual(self.call("/api/settings", {"write_comicinfo": False}), (200, {"write_comicinfo": False}))
        b = self.call("/api/settings")[1]
        self.assertEqual((b["convert_cbr"], b["write_comicinfo"]), (False, False))
        self.assertEqual(self.call("/api/settings", {"convert_cbr": "yes"})[0], 400)


class FakeTools:
    def __init__(self, at3=True):
        self.at3, self.started = at3, []

    def summary(self):
        return {"convert": [{"comic_id": "1", "series": "X", "count": 2}], "tag": [], "estimate_hours": 0.0,
                "running": None, "last": None, "keep_days": 30}

    def start(self, kind, comic_id=None, limit=50):
        import libtools as tools
        if not self.at3:
            raise tools.NotAtPosition3("Needs switchover position 3")
        self.started.append((kind, comic_id, limit))
        return len(self.started) == 1


class TestToolRoutes(TestServer):
    def test_summary_and_start(self):
        t = FakeTools()
        self.start(tools=t)
        st, b = self.call("/api/tools")
        self.assertEqual((st, b["convert"][0]["count"]), (200, 2))
        self.assertEqual(self.call("/api/tools/convert", {"comic_id": "1", "limit": 10}), (200, {"started": True}))
        self.assertEqual(self.call("/api/tools/tag", {"comic_id": None}), (200, {"started": False}))
        self.assertEqual(t.started, [("convert", "1", 10), ("tag", None, 50)])
        self.assertEqual(self.call("/api/tools/convert", {"limit": "lots"})[0], 400)

    def test_position_2_refused(self):
        self.start(tools=FakeTools(at3=False))
        st, b = self.call("/api/tools/convert", {})
        self.assertEqual((st, b["error"]), (409, "Needs switchover position 3"))


class TestToolNumbers(TestServer):
    def test_free_space_and_keep_days(self):
        self.start()
        b = self.call("/api/settings")[1]
        self.assertEqual((b["min_free_gb"], b["originals_keep_days"]), (20, 30))
        self.assertEqual(self.call("/api/settings", {"min_free_gb": 50, "originals_keep_days": 7}),
                         (200, {"min_free_gb": 50, "originals_keep_days": 7}))
        b = self.call("/api/settings")[1]
        self.assertEqual((b["min_free_gb"], b["originals_keep_days"]), (50, 7))
        for bad in ({"min_free_gb": -1}, {"originals_keep_days": 0}, {"originals_keep_days": "7"},
                    {"min_free_gb": True}):
            self.assertEqual(self.call("/api/settings", bad)[0], 400, bad)
