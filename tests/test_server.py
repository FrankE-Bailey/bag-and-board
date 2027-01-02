import datetime
import json
import os
import re
import sqlite3
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from unittest import mock

import catalogue
import comicvine
import config
import cvdb
import explore as explore_mod
import franchises
import lookalike
import pdf
import scoring
from activity import Activity
from downloads import CancelError
import server
import store
import volume_pass
from source_set import SourceSet
from sources import Batch, SourceError
from tests.fakes import make_fixture_db
from tests.fixture_catalogue import seed
from tests.paths import P


class FakeAir:
    def __init__(self, st="ok"):
        self.st = st

    def status(self):
        return self.st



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

    def file(self, key, path, size):
        self.asked.append(("file", key, path, size))
        return self.path if key == "k1" else None

    def thumb(self, path):
        self.asked.append(("thumb", path))
        return self.thumb_path if path else None

    def cv_image(self, url):
        self.asked.append(("cv", url))
        return self.thumb_path if url == "https://comicvine.gamespot.com/a/uploads/scale_small/1/a.jpg" else None

    def release(self, url):
        self.asked.append(("release", url))
        return self.thumb_path if url == "https://images.penguinrandomhouse.com/cover/12" else None

    @property
    def thumb_path(self):
        p = self.path[:-4] + ".webp"
        if not os.path.exists(p):
            with open(p, "wb") as f:
                f.write(b"RIFF\0\0\0\0WEBPVP8 ")
        return p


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
        self.submitted, self.auto, self.smart, self.upgrade, self.variants = [], [], [], [], []

    def submit(self, comic_id, series, issues, auto=False, smart=False, upgrade=False, variants=False, whole=False, replace=False, aside=False):
        self.whole, self.aside = whole, aside
        self.submitted.append((comic_id, series, issues))
        self.upgrade.append(upgrade)
        self.variants.append(variants)
        self.auto.append(auto)
        self.smart.append(smart)
        return "j1"

    def get(self, jid):
        return {"id": "j1", "state": "done", "issues": []} if jid == "j1" else None

    def stop(self, jid):
        self.stopped = jid
        return jid == "j1"


class FakeDownloads:
    def __init__(self):
        self.queued = []

    def queue(self, job, picks):
        self.queued.append((job, picks))
        return [dict(rid=p, issue_id="a2", ok=True, error=None) for p in picks]

    def items(self):
        return []

    def sweep(self):
        return 3

    def cancel(self, issue_id):
        if issue_id != "a2":
            raise CancelError("That download is over already")
        return 1

    def retry(self, issue_id):
        return issue_id in ("a2", "4000-123.v1a2b3c4d")


class FakeFiler:
    def __init__(self):
        self.calls = []

    def rename_preview(self, comic_id=None):
        self.calls.append(("preview", comic_id))
        return [dict(key="k1", path=P("q:\\B\\b1.cbz"), new_name="Series B 001 (2019).cbz")]

    def rename_apply(self, keys):
        self.calls.append(("apply", keys))
        return dict(renamed=len(keys), problems=[], batch="b1")

    def keep_duplicate(self, key):
        self.calls.append(("keep", key))
        if key == "gone":
            raise ValueError("gone isn't in the library index")
        return dict(recycled=1, problems=[], batch="b2")

    def resolve_identical(self):
        self.calls.append(("identical",))
        return dict(groups=1, recycled=1, problems=[], batch="b4")

    def move_variant(self, key):
        self.calls.append(("variant", key))
        return dict(path=P("q:\\B\\Variants\\x.cbz"), batch="b3")

    def collect_variants(self, items):
        self.calls.append(("collect", items))
        return dict(moved=len(items), recycled=0, skipped=[], batch="b4")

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
    def held(self, comic_id=None):
        out = [dict(issue_id="b1", comic_id="B", series="Series B", number="1", year=2019, annual=False, status="Downloaded"),
               dict(issue_id="b2", comic_id="B", series="Series B", number="2", year=2019, annual=False, status="Archived")]
        return [i for i in out if comic_id in (None, i["comic_id"])]

    def scans(self, comic_id=None):
        out = [dict(issue_id="b1", comic_id="B", series="Series B", number="1", year=2019, annual=False,
                    status="Downloaded", path=P("q:\\B\\b1.cbz"), height=1400)]
        return [i for i in out if comic_id in (None, i["comic_id"])]

    def status(self):
        return dict(state="running", done=5, total=10, scans=1, digital=3, unknown=1, finished_at=None, error=None)

    def __init__(self):
        self.assigned = []

    def unmatched(self):
        return [dict(path=P("q:\\Other\\x 001.cbz"), reason="folder isn't a series", size=10)]

    def duplicates(self):
        return [dict(comic_id="B", issue_id="b1", annual=False, series="Series B", number="1", files=[])]

    def variants(self, comic_id=None):
        out = [dict(path=P("q:\\B\\b1 (VC - X).cbz"), comic_id="B", issue_id="b1", number="1", label="VC - X")]
        return [v for v in out if comic_id in (None, v["comic_id"])]

    known_paths = ()

    def known(self, path):
        import library_index
        for p in self.known_paths:
            if path and library_index._key(p) == library_index._key(path):
                return p
        return None

    def roots_now(self):
        return (P("q:\\Comics"),)

    woken = 0

    def wake(self):
        self.woken += 1

    def row(self, key):
        return dict(key=key, path=P("q:\\Comics\\B\\Variants\\b1 (X Variant).cbz")) if key in ("k1", "k2") else None

    def sample_file(self):
        return dict(path=P("q:\\Comics\\Pub B\\Series B\\b1 (digital) (Zone-Empire).cbz"), comic_id="B", issue_id="b1",
                    annual=0, height=3056, size=27 * 2 ** 20, tags=["digital", "Zone-Empire"], grp="Zone-Empire")

    def assign(self, path, comic_id, issue_id, annual=False):
        if path != P("q:\\Other\\x 001.cbz"):
            raise ValueError("%s isn't in the library index" % path)
        self.assigned.append((path, comic_id, issue_id, annual))

    def rows_for(self, comic_id=None):
        return []

    def rematch(self, folder):
        return {"matched": 1, "left": []}


class FakeRefresh:
    def __init__(self, st):
        self.st = st

    def status(self):
        return dict(self.st)


REFRESH_OK = {"series": 2, "issues": 10, "cv": "off", "cv_due": 0, "cv_added": 0}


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
              journal=None, editing=False, backup=None, details=None, explore=None, vpass=None, releases=None,
              importer=None, remover=None, allowed_hosts=None, mylar=None, notifier=None, lists=None, books=None,
              drop=None, auto=None, extra=None, connecting=None, checker=None, metron_covers=None,
              page_counter=None, swapper=None, swap_getter=None):
        self.tmp = tempfile.TemporaryDirectory()
        db = os.path.join(self.tmp.name, "fixture.db")
        make_fixture_db(db)
        self.cat = catalogue.Catalogue(os.path.join(self.tmp.name, "app.db"))
        seed(self.cat, db)
        self.cfg = config.Config(port=0, annuals_on=True, airdc_url="http://127.0.0.1:5600", airdc_user="u",
                                 airdc_pass="SECRETPASS", staging_dir=self.tmp.name, search_gap=10, collect_wait=5)
        self.runner, self.dl = FakeRunner(), FakeDownloads()
        self.feed = Activity()
        self.opened = []
        self.covers = FakeCovers(self.tmp.name) if covers else None
        self.sources = SourceSet(self.cat, FakeAir(airdc_status), self.cfg, build=FakeSource) if sources else None
        editor = None
        if editing:  # the real editor and journal on this catalogue; undo goes through the filer as in the app
            from editing import Editor
            from journal import Journal
            journal = Journal(self.cat.path, revert=lambda changes: editor.revert(changes))
            editor = Editor(self.cat, journal, lambda: (self.tmp.name,))
            filer = UndoFiler(journal)
        self.srv = server.make_server(self.cfg, FakeAir(airdc_status), self.runner, self.dl, port=0,
                                      feed=self.feed, library=library, catalogue=self.cat, refresh=refresh,
                                      covers=self.covers, cv=cv, open_file=self.opened.append, sources=self.sources,
                                      filer=filer, journal=journal, editor=editor,
                                      backup=backup(self) if backup else None, details=details,
                                      explore=explore(self) if explore else None,
                                      vpass=vpass(self) if vpass else None,
                                      releases=releases(self) if releases else None,
                                      importer=importer(self) if importer else None,
                                      swapper=swapper, swap_getter=swap_getter, remover=remover(self) if remover else None, allowed_hosts=allowed_hosts,
                                      mylar=mylar(self) if mylar else None,
                                      notifier=notifier(self) if notifier else None,
                                      lists=lists(self) if lists else None,
                                      books=books(self) if books else None,
                                      drop=drop(self) if drop else None,
                                      auto=auto(self) if auto else None,
                                      extra=extra, connecting=connecting, checker=checker, page_counter=page_counter,
                                      metron_covers=metron_covers(self) if metron_covers else None)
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
                         [("1", "Scan · 1400 px", P("q:\\B\\b1.cbz"))])
        st, b = self.call("/api/series/B/search", {"mode": "upgrade"})
        self.assertEqual(st, 200)
        self.assertEqual(self.runner.upgrade, [True])
        self.assertEqual(self.runner.submitted[0][2][0]["upgrade_from"], P("q:\\B\\b1.cbz"))
        st, b = self.call("/api/library")
        self.assertEqual((st, b["done"], b["total"]), (200, 5, 10))

    def test_variants_mode(self):
        self.start(library=FakeLibrary())
        st, b = self.call("/api/series?mode=variants")
        self.assertEqual((st, [(s["comic_id"], s["missing"]) for s in b["series"]]), (200, [("B", 2)]))
        st, b = self.call("/api/series/B/issues?mode=variants")
        self.assertEqual([(i["number"], i["status"]) for i in b["issues"]], [("1", "Have"), ("2", "Have")])
        st, b = self.call("/api/series/B/search", {"mode": "variants", "issue_ids": ["b2"]})
        self.assertEqual(st, 200)
        self.assertEqual((self.runner.variants, self.runner.upgrade), ([True], [False]))
        self.assertFalse(self.runner.whole)  # one issue: searched by its number
        self.assertFalse(self.runner.aside)
        self.call("/api/series/B/search", {"mode": "variants", "issue_ids": ["b2"], "aside": True})
        self.assertTrue(self.runner.aside)
        self.assertEqual([i["issue_id"] for i in self.runner.submitted[0][2]], ["b2"])  # no sibling trades
        st, b = self.call("/api/series/A/search", {"mode": "variants"})
        self.assertEqual((st, b["error"]), (400, "No issues of this series in the library"))

    def test_every_mode_counts_what_is_had_from_disk(self):
        self.start(library=FakeLibrary())
        self.cat.replace_files([dict(key="b1", path="q:\\B\\b1.cbz", comic_id="B", issue_id="b1", annual=0, how="number",
                                     kind="scan")], 1000.0)
        shelf = {s["comic_id"]: (s["have"], s["total"]) for s in self.call("/api/shelf")[1]["series"]}
        self.assertEqual(shelf["B"][0], 1)
        for mode in ("upgrade", "variants", "all"):
            for s in self.call("/api/series?mode=" + mode)[1]["series"]:
                self.assertEqual((s["have"], s["total"]), shelf[s["comic_id"]], mode)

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
            self.cat.add_series(cid, name, "2018", "Marvel", P("q:\\") + cid, None)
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

    def test_folder_routes(self):
        self.start(library=FakeLibrary())
        q = urllib.parse.quote
        st, b = self.call("/api/library/folders")
        self.assertEqual((st, list(b), [p["folder"] for p in b["folders"]]), (200, ["folders"], [P("q:\\Other")]))
        st, b = self.call("/api/library/folders/plan?path=%s&comic_id=A" % q(P("q:\\Other")))
        self.assertEqual((st, b["suggestion"]["comic_id"], b["action"]), (200, "A", "link"))
        self.assertEqual(self.call("/api/library/folders/plan?path=%s&comic_id=A" % q(P("q:\\Nope")))[0], 400)
        self.assertEqual(self.call("/api/library/folders/plan?path=%s&comic_id=ZZ" % q(P("q:\\Other")))[0], 404)
        self.assertEqual(self.call("/api/library/folders/plan?comic_id=A")[0], 400)
        st, b = self.call("/api/library/folders/cv?path=%s" % q(P("q:\\Other")))
        self.assertEqual((st, b["error"]), (503, "Searching ComicVine needs a ComicVine key (Settings \u2192 Library)"))
        st, b = self.call("/api/library/folders/apply", {"path": P("q:\\Nope"), "action": "rematch"})
        self.assertEqual((st, b["error"]), (409, "Nothing left to match in that folder"))
        st, b = self.call("/api/library/folders/apply", {"path": P("q:\\Other"), "action": "link", "comic_id": "A"})
        self.assertEqual((st, b["error"]), (503, "Editing isn't set up"))
        st, b = self.call("/api/library/folders/apply", {"path": P("q:\\other") if os.name == "nt" else P("q:\\Other"), "action": "rematch"})
        self.assertEqual((st, b["ok"], b["matched"], b["left"], b["batch"]), (200, True, 1, [], None))
        for bad in ({"path": P("q:\\Other"), "action": "burn"}, {"action": "rematch"}, {"path": "", "action": "rematch"}):
            self.assertEqual(self.call("/api/library/folders/apply", bad)[0], 400)

    def test_folder_cv_errors(self):
        class Busy(FakeCV):
            fail = comicvine.ComicVineBusy("ComicVine is busy")

            def search_volumes(self, name, limit=20, priority="user"):
                raise self.fail
        cv = Busy()
        self.start(library=FakeLibrary(), cv=cv)
        path = "/api/library/folders/cv?path=%s" % urllib.parse.quote(P("q:\\Other"))
        self.assertEqual(self.call(path), (503, {"error": "ComicVine is busy"}))
        cv.fail = comicvine.ComicVineError("bad reply")
        self.assertEqual(self.call(path), (502, {"error": "bad reply"}))
        cv.search_volumes = FakeCV().search_volumes
        st, b = self.call(path)
        self.assertEqual((st, [r["in_catalogue"] for r in b["results"]], b["best"]), (200, [True, False], None))
        names = []
        cv.search_volumes = lambda name, **k: names.append(name) or FakeCV().search_volumes(name)
        st, b = self.call(path + "&name=%s" % urllib.parse.quote(" Invincible "))
        self.assertEqual((st, names, b["best"]), (200, ["Invincible"], "17993"))
        self.assertEqual(self.call(path + "&name=x")[0], 400)
        self.assertEqual(self.call(path + "&name=%20")[0], 400)

    def test_folder_routes_need_the_index(self):
        self.start()
        self.assertEqual(self.call("/api/library/folders")[0], 503)

    def test_assign_validates(self):
        lib = FakeLibrary()
        self.start(library=lib)
        st, b = self.call("/api/library/assign", {"path": P("q:\\Other\\x 001.cbz"), "comic_id": "B", "issue_id": "b2"})
        self.assertEqual((st, b), (200, {"ok": True}))
        self.assertEqual(lib.assigned, [(P("q:\\Other\\x 001.cbz"), "B", "b2", False)])
        st, b = self.call("/api/library/assign", {"path": P("q:\\nope.cbz"), "comic_id": "B", "issue_id": "b2"})
        self.assertEqual((st, b["error"]), (400, P("q:\\nope.cbz isn't in the library index")))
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

    def test_stop_a_search(self):
        self.start()
        self.assertEqual(self.call("/api/jobs/j1/stop", {}), (200, {"stopped": True}))
        self.assertEqual(self.runner.stopped, "j1")
        self.assertEqual(self.call("/api/jobs/j2/stop", {}), (200, {"stopped": False}))

    def test_jobs_and_download_and_queue(self):
        self.start()
        self.assertEqual(self.call("/api/jobs/j1")[1]["state"], "done")
        self.assertEqual(self.call("/api/jobs/nope")[0], 404)
        st, b = self.call("/api/download", {"job": "j1", "picks": ["1:R1"]})
        self.assertEqual((st, b["results"][0]["ok"]), (200, True))
        self.assertEqual(self.dl.queued, [("j1", ["1:R1"])])
        self.assertEqual(self.call("/api/queue"), (200, {"items": []}))
        self.assertEqual(self.call("/api/queue/sweep", {}), (200, {"swept": 3}))
        self.assertEqual(self.call("/api/queue/cancel", {"issue_id": "a2"}), (200, {"cancelled": 1}))
        st, b = self.call("/api/queue/cancel", {"issue_id": "gone"})
        self.assertEqual((st, b["error"]), (409, "That download is over already"))
        self.assertEqual(self.call("/api/queue/cancel", {})[0], 400)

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
        self.assertNotIn("mylar_api", b)

    def test_catalogue_status(self):
        self.start(refresh=FakeRefresh(REFRESH_OK))
        st, b = self.call("/api/catalogue")
        self.assertEqual((st, b["series"], b["cv"]), (200, 2, "off"))

    def test_catalogue_status_without_refresh(self):
        self.start()
        self.assertEqual(self.call("/api/catalogue")[0], 503)

    def test_series_read_from_catalogue(self):
        self.start()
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

    def test_franchise_routes(self):
        self.start(editing=True)
        self.cat.sync_franchises(franchises.load())
        self.cat.set_series_fields("A", {"name": "Star Trek"})
        mine = lambda: self.call("/api/series/A/gallery")[1]["series"]["franchises"]
        trek = {"id": "star-trek", "name": "Star Trek", "kind": "franchise"}
        self.assertEqual(self.call("/api/shelf")[1]["franchises"], [dict(trek, count=1)])
        st, b = self.call("/api/franchises")
        self.assertEqual((st, len(b["franchises"]), b["error"]), (200, 231, None))
        self.assertEqual(mine(), [trek])
        st, r = self.call("/api/series/A/franchises", {"remove": ["star-trek"]})
        self.assertEqual((st, r["changed"], mine()), (200, 1, []))
        self.assertEqual(self.call("/api/journal/%s/undo" % r["batch"], {}), (200, {"problems": []}))
        self.assertEqual(mine(), [trek])

    def test_edit_a_franchise(self):
        self.start(editing=True)
        self.cat.sync_franchises(franchises.load())
        self.cat.set_series_fields("A", {"name": "Star Trek"})
        st, r = self.call("/api/franchises/star-trek", {"on": False})
        self.assertEqual((st, r["changed"]), (200, 1))
        self.assertEqual(self.call("/api/shelf")[1]["franchises"], [])
        trek = lambda: next(f for f in self.call("/api/franchises")[1]["franchises"] if f["id"] == "star-trek")
        self.assertTrue(trek()["hidden"])
        self.assertEqual(self.call("/api/journal/%s/undo" % r["batch"], {})[0], 200)
        self.assertFalse(trek()["hidden"])
        self.assertEqual(self.call("/api/franchises/nope", {"on": False})[0], 404)
        self.assertEqual(self.call("/api/franchises/star-trek", {"on": "no"})[0], 400)

    def test_franchise_post_errors(self):
        self.start(editing=True)
        self.assertEqual(self.call("/api/series/A/franchises", {"add": ["nope"]})[0], 400)
        self.assertEqual(self.call("/api/series/A/franchises", {})[0], 400)
        self.assertEqual(self.call("/api/series/nope/franchises", {"add": []})[0], 404)

    def test_franchise_post_without_an_editor(self):
        self.start()
        self.assertEqual(self.call("/api/series/A/franchises", {"add": []})[0], 503)

    def test_damaged_franchise_list(self):
        self.start(editing=True)
        self.cat.set_series_fields("A", {"name": "Star Trek"})
        self.cat.start_franchises()
        self.assertIsNone(self.call("/api/settings")[1]["franchises_error"])
        bad = os.path.join(self.tmp.name, "list.json")
        with open(bad, "w") as f:
            f.write("{")
        with self.assertLogs("catalogue", "ERROR"):
            self.cat.start_franchises(bad)
        self.assertIn("list.json", self.call("/api/settings")[1]["franchises_error"])
        self.assertEqual(len(self.call("/api/shelf")[1]["franchises"]), 1)
        self.cat.start_franchises()
        self.assertIsNone(self.call("/api/settings")[1]["franchises_error"])

    def test_an_opened_series_has_its_pages_counted_first(self):
        class Counter:
            asked = []

            def first(self, comic_id):
                self.asked.append(comic_id)
        self.start(page_counter=Counter())
        self.call("/api/series/A/gallery")
        self.call("/api/series/nope/gallery")
        self.assertEqual(Counter.asked, ["A"])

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

    def test_file_cover_route(self):
        self.start(covers=True, library=FakeLibrary())
        st, data, h = self.raw("/api/cover/file?key=k1&size=large")
        self.assertEqual((st, data, h["Content-Type"]), (200, JPEG, "image/jpeg"))
        self.assertEqual(self.covers.asked[-1], ("file", "k1", P("q:\\Comics\\B\\Variants\\b1 (X Variant).cbz"), "large"))
        self.assertEqual(self.raw("/api/cover/file?key=nope")[0], 404)  # not in the library index
        self.assertEqual(self.raw("/api/cover/file?key=k2")[0], 404)  # indexed, but no readable cover
        self.assertEqual(self.raw("/api/cover/file?key=k1&size=huge")[0], 400)
        self.assertEqual(self.raw("/api/cover/file")[0], 404)

    def test_thumbnails(self):
        self.start(covers=True, library=FakeLibrary())
        st, data, h = self.raw("/api/cover/issue/A/a1?annual=0&size=thumb")
        self.assertEqual((st, h["Content-Type"], h["Cache-Control"]), (200, "image/webp", "max-age=604800"))
        self.assertEqual(self.covers.asked[-2:], [("A", "a1", 0, "small"), ("thumb", self.covers.path)])
        st, data, h = self.raw("/api/cover/series/A?size=thumb")
        self.assertEqual((st, h["Content-Type"], h["Cache-Control"]), (200, "image/webp", "max-age=604800"))
        st, data, h = self.raw("/api/cover/file?key=k1&size=thumb")
        self.assertEqual((st, h["Content-Type"]), (200, "image/webp"))
        self.assertEqual(self.covers.asked[-2][3], "small")
        self.assertEqual(self.raw("/api/cover/series/A?size=huge")[0], 400)
        self.assertEqual(self.raw("/api/cover/issue/A/a2?annual=0&size=thumb")[0], 404)

    def test_series_cover_kept_a_week(self):
        self.start(covers=True)
        self.assertEqual(self.raw("/api/cover/series/A")[2]["Cache-Control"], "max-age=604800")

    def test_cv_image(self):
        self.start(covers=True)
        url = "https://comicvine.gamespot.com/a/uploads/scale_small/1/a.jpg"
        st, data, h = self.raw("/api/cv-image?url=" + urllib.parse.quote(url, safe=""))
        self.assertEqual((st, h["Content-Type"], h["Cache-Control"]), (200, "image/webp", "max-age=604800"))
        self.assertEqual(self.covers.asked[-1], ("cv", url))
        self.assertEqual(self.raw("/api/cv-image?url=" + urllib.parse.quote("https://example.com/x.jpg"))[0], 404)
        self.assertEqual(self.raw("/api/cv-image")[0], 404)
        self.assertEqual(self.raw("/api/release-image?url=" + urllib.parse.quote("https://example.com/x.jpg"))[0], 404)
        self.assertEqual(self.raw("/api/release-image")[0], 404)
        prh = "https://images.penguinrandomhouse.com/cover/12"
        st, data, h = self.raw("/api/release-image?url=" + urllib.parse.quote(prh, safe=""))
        self.assertEqual((st, h["Content-Type"], self.covers.asked[-1]), (200, "image/webp", ("release", prh)))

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
        st, data, h = self.raw("/api/file?path=" + q(real.upper() if os.name == "nt" else real))
        self.assertEqual((st, len(data)), (200, 3_000_002))
        self.assertEqual(h["Content-Disposition"], "attachment; filename*=UTF-8''mad-test-file.cbz")
        for bad in (os.path.join(os.path.dirname(real), "..", "config.ini"), os.path.join(self.tmp.name, "fixture.db"),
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
        self.assertEqual(self.call("/api/open", {"path": real.upper() if os.name == "nt" else real}), (200, {"ok": True}))
        self.assertEqual(self.opened, [real])
        self.assertEqual(self.call("/api/open", {"path": P("c:\\windows\\notepad.exe")})[0], 404)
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

    def test_add_series_validation(self):
        self.start()
        for bad in ({}, {"volume_id": "12; drop"}, {"volume_id": 5}, None):
            self.assertEqual(self.call("/api/series/add", bad if bad is not None else [])[0], 400)

    def test_settings_round_trip_and_validation(self):
        self.start(library=FakeLibrary())
        st, b = self.call("/api/settings")
        self.assertEqual(b["fields"], ["number", "year", "cover_date", "tags", "group", "height", "pages", "source", "size"])
        self.assertEqual(b["display"], server.DISPLAY_DEFAULT)
        self.assertEqual(b["display"]["cards"][-1], "pages")
        self.assertEqual((b["library_roots"], b["comicvine"]), ([P("q:\\Comics")], False))
        self.assertEqual(b["comicvine_from"], "")
        new = {"cards": ["height", "number"], "list": ["size", "year", "tags"]}
        self.assertEqual(self.call("/api/settings", {"display": new}), (200, {"display": new}))
        self.assertEqual(self.call("/api/settings")[1]["display"], new)  # order kept
        for bad in ({"display": {"cards": ["nope"], "list": []}}, {"display": {"cards": ["year", "year"], "list": []}},
                    {"display": {"cards": []}}, {"display": "x"}, {}):
            self.assertEqual(self.call("/api/settings", bad)[0], 400, bad)
        self.assertEqual(self.call("/api/settings")[1]["display"], new)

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

    def test_more_from_metron(self):
        class Pictures:
            def facts(self, comic_id, issue_id):
                return {"on": True, "facts": {"price": "3.99"}, "error": None}
        self.start(metron_covers=lambda t: Pictures())
        self.assertEqual(self.call("/api/issue/a1/more"), (200, {"on": True, "facts": {"price": "3.99"}, "error": None}))
        self.assertEqual(self.call("/api/issue/nope/more")[0], 404)

    def test_metrons_token_is_tried_before_its_kept_and_never_comes_back(self):
        import metron
        said = []

        class Client:
            def check(self, token):
                if said:
                    raise said[0]

        class Pictures:
            client = Client()
        self.start(metron_covers=lambda t: Pictures())
        self.assertIs(self.call("/api/settings")[1]["metron"], False)
        tok = "abcDEF123456"
        self.assertEqual(self.call("/api/settings/metron", {"token": " %s " % tok}), (200, {"metron": True}))
        self.assertEqual(self.cat.settings_get(metron.SETTING, ""), tok)
        for page in ("/api/settings", "/api/activity"):
            self.assertNotIn(tok, json.dumps(self.call(page)[1]))
        for bad in ({"token": "two words"}, {"token": 5}, {}, []):
            self.assertEqual(self.call("/api/settings/metron", bad)[0], 400, bad)
        said.append(metron.Refused("no"))
        self.assertEqual(self.call("/api/settings/metron", {"token": "another-one"})[0], 400)
        said[0] = metron.MetronError("Metron didn't answer")
        self.assertEqual(self.call("/api/settings/metron", {"token": "another-one"})[0], 502)
        self.assertEqual(self.cat.settings_get(metron.SETTING, ""), tok)  # the old one stays
        self.assertEqual(self.call("/api/settings/metron", {"token": ""}), (200, {"metron": False}))

    def test_adding_a_cover(self):
        import base64
        from tests.test_filing import png
        saved = []

        class Filer(FakeFiler):
            def save_covers(self, row, items, room=None):
                saved.append((row, items[0]["label"], items[0]["ext"], items[0]["data"]))
                return dict(saved=1, skipped=[], failed=0, batch="b", name="n.cbz")
        self.start(filer=Filer())
        b = dict(comic_id="A", issue_id="a1", annual=False, name="Cover B Mok", data=base64.b64encode(png(1800)).decode())
        self.assertEqual(self.call("/api/covers/add", b)[1]["name"], "n.cbz")
        self.assertEqual(saved, [(dict(comic_id="A", issue_id="a1", annual=False, kind="digital", path=None), "Cover B Mok Variant", ".png", png(1800))])
        for bad in (dict(b, name=""), dict(b, data="%%%"), dict(b, data=5), dict(b, comic_id=None), {}, []):
            self.assertEqual(self.call("/api/covers/add", bad)[0], 400, str(bad)[:60])
        for url in ("http://127.0.0.1/a.jpg", "http://localhost/a.jpg", None):
            self.assertEqual(self.call("/api/covers/fetch", {"url": url})[0], 400)
        self.assertEqual(len(saved), 1)
        self.tearDown()
        self.start()
        self.assertEqual(self.call("/api/covers/add", b)[0], 503)

    def test_metrons_pictures_of_an_issue(self):
        asked = []

        class Pictures:
            def issue(self, *a):
                asked.append(a)
                return {"on": True, "error": None, "pictures": [{"n": 0, "name": "Cover B", "called": None}]}

            def url(self, issue_id, n):
                return "u" if (issue_id, n) == ("a1", 0) else None

        class Lib(FakeLibrary):
            def variants(self, comic_id=None):
                return [dict(key="k", path="x.cbz", comic_id="A", issue_id="a1", annual=False, label="Cover C")]
        self.start(library=Lib(), covers=True, metron_covers=lambda t: Pictures())
        self.covers.metron = lambda url: self.covers.cv_image("https://comicvine.gamespot.com/a/uploads/x/1/a.jpg") if url else None
        st, b = self.call("/api/cover-pictures/issue?comic_id=A&issue_id=a1")
        self.assertEqual((st, b["pictures"][0]["name"], "Metron" in b["credit"]), (200, "Cover B", True))
        self.assertEqual(asked, [("A", "a1", [], [], ["Cover C"], ([], False))])
        self.assertEqual(b["listed"], [])
        self.cat.cache_cv_issue("a1", {"description": "<h4>List of covers</h4><table><tr><th>Cover</th><th>Name</th><th>Creator(s)</th><th>Place</th></tr>"
                                       "<tr><td>A</td><td>Cover A</td><td>X</td><td>1</td></tr><tr><td>B</td><td>Cover B</td><td>Jen Bartel</td><td>2</td></tr>"
                                       "<tr><td>C</td><td>Cover C</td><td>Joe Q</td><td>3</td></tr></table>"}, 1)
        b = self.call("/api/cover-pictures/issue?comic_id=A&issue_id=a1")[1]
        self.assertEqual(asked[-1][-1], (["Cover B Jen Bartel", "Cover C Joe Q"], True))
        self.assertEqual(b["listed"], ["Cover B Jen Bartel"])  # Cover C is in the library
        self.assertEqual(self.call("/api/cover-pictures/issue?comic_id=A&issue_id=nope")[0], 404)
        for bad in ("issue_id=a1&n=5", "issue_id=a1&n=x", "issue_id=a1", "issue_id=zz&n=0"):
            self.assertEqual(self.call("/api/cover/metron?size=small&" + bad)[0], 404, bad)

    @unittest.skipIf(lookalike._Image is None, "Pillow isn't installed")
    def test_covers_compared_by_their_pictures(self):
        import base64
        from tests.test_lookalike import art, data

        class Pictures:
            def url(self, issue_id, n):
                return {("a1", 0): "one", ("a1", 1): "two"}.get((issue_id, n))

            def count(self, issue_id):
                return 2 if issue_id == "a1" else 0

        class Lib(FakeLibrary):
            def variants(self, comic_id=None):
                return [dict(key="k", path="x.cbz", comic_id="A", issue_id="a1", annual=False, label="Extra Cover 2")]
        self.start(library=Lib(), covers=True, metron_covers=lambda t: Pictures())
        folder, self.covers.thumb = self.tmp.name, lambda p: p

        def put(name, im):
            p = os.path.join(folder, name + ".jpg")
            with open(p, "wb") as f:
                f.write(data(im))
            return p
        main, held, one, two = put("main", art(9)), put("held", art(1, (800, 1230))), put("one", art(1)), put("two", art(2))
        self.covers.metron = lambda url: {"one": one, "two": two}.get(url)
        self.covers.file = lambda key, path, size, *a: held if key == "k" else None
        self.covers.issue = lambda *a: main
        at = "/api/cover-pictures/same?comic_id=A&issue_id="
        self.assertEqual(self.call(at + "a1"), (200, {"same": {"0": {"name": "Extra Cover 2", "how": "same"}}}))
        self.assertEqual(self.call(at + "nope")[0], 404)
        b64 = lambda im: base64.b64encode(data(im)).decode()
        b = {"comic_id": "A", "issue_id": "a1", "annual": False, "n": 1, "data": b64(art(2, (1171, 1800)))}
        self.assertEqual(self.call("/api/covers/compare", b), (200, {"metron": "same", "have": None}))
        self.assertEqual(self.call("/api/covers/compare", dict(b, data=b64(art(1))))[1], {"metron": "different", "have": {"name": "Extra Cover 2", "how": "same"}})
        self.assertEqual(self.call("/api/covers/compare", dict(b, n=None, data=b64(art(9))))[1], {"metron": None, "have": {"name": "Main cover", "how": "same"}})
        for bad in (dict(b, data="%%%"), dict(b, data=5), dict(b, n="1"), dict(b, n=True), dict(b, comic_id=None), []):
            self.assertEqual(self.call("/api/covers/compare", bad)[0], 400, str(bad)[:60])

    def test_add_series_uses_comicvine(self):
        self.start(cv=FakeCV(), library=FakeLibrary())
        st, b = self.call("/api/series/add", {"volume_id": "17993"})
        self.assertEqual((st, b["ok"], b["comic_id"]), (200, True, "17993"))
        self.assertEqual([i["number"] for i in self.cat.missing_issues("17993", "all", False, "2026-12-23")], ["1", "2"])
        self.assertEqual(self.cat.comic_location("17993"), os.path.join(P("q:\\Comics"), "Image", "Invincible", "V2003"))
        self.assertEqual(self.call("/api/series/add", {"volume_id": "17993"})[0], 409)
        self.tearDown()
        self.start()
        self.assertEqual(self.call("/api/series/add", {"volume_id": "17993"})[0], 503)

    def test_adding_a_series_wakes_the_library(self):
        lib = FakeLibrary()
        self.start(cv=FakeCV(), library=lib)
        self.assertEqual(self.call("/api/series/add", {"volume_id": "17993"})[0], 200)
        self.assertEqual(lib.woken, 1)
        self.assertEqual(self.call("/api/series/add", {"volume_id": "17993"})[0], 409)
        self.assertEqual(lib.woken, 1)

    def test_add_series_takes_a_format(self):
        self.start(cv=FakeCV(), library=FakeLibrary())
        self.assertEqual(self.call("/api/series/add", {"volume_id": "17993", "format": "trade"})[0], 200)
        self.assertEqual(self.cat.series_detail("17993")["format"], "trade")
        self.assertEqual(self.call("/api/series/add", {"volume_id": "1", "format": "comic"})[0], 400)

    def test_add_series_takes_what_you_want(self):
        self.start(cv=FakeCV(), library=FakeLibrary())
        self.assertEqual(self.call("/api/series/add", {"volume_id": "17993", "want": "some"})[0], 400)
        st, b = self.call("/api/series/add", {"volume_id": "17993", "want": "new"})
        self.assertEqual(st, 200)
        self.assertIn("none wanted", b["message"])  # both came out in 2003
        self.assertEqual(self.cat.missing_issues("17993", "wanted", False, "2026-12-23"), [])

    def test_trades_routes(self):
        self.start()
        st, b = self.call("/api/series/A/trades")
        self.assertEqual((st, b["setting"], b["in_catalogue"], b["on_comicvine"], b["hidden"]), (200, "show", [], [], 0))
        st, b = self.call("/api/series/A/trades/hide", {"volume_id": "901", "hidden": True})
        self.assertEqual(st, 200)
        self.assertEqual(self.call("/api/series/A/trades")[1]["hidden"], 1)
        self.assertEqual(self.call("/api/series/A/trades/hide", {"volume_id": "x;", "hidden": True})[0], 400)
        self.assertEqual(self.call("/api/series/nope/trades")[0], 404)

    def test_filing_routes(self):
        f = FakeFiler()
        self.start(filer=f, journal=FakeJournal())
        self.assertEqual(self.call("/api/rename?comic_id=B")[1]["items"][0]["new_name"], "Series B 001 (2019).cbz")
        self.assertEqual(self.call("/api/rename", {"keys": ["k1"]})[1]["renamed"], 1)
        self.assertEqual(self.call("/api/duplicates/keep", {"key": "k1"})[1]["recycled"], 1)
        self.assertEqual(self.call("/api/duplicates/keep", {"key": "gone"})[0], 404)
        self.assertEqual(self.call("/api/duplicates/identical", {})[1], dict(groups=1, recycled=1, problems=[], batch="b4"))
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
        self.assertEqual(self.call("/api/filing/retry", {"issue_id": "4000-123.v1a2b3c4d"}), (200, {"ok": True}))
        self.assertEqual(self.call("/api/filing/retry", {"issue_id": "../x"})[0], 400)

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
        self.assertIn("max-age", self.raw("/static/icons.svg")[2]["Cache-Control"])  # so new icons never wait behind the covers
        self.assertEqual(self.raw("/static/app.css")[2]["Cache-Control"], "no-cache")  # kept, but asked about each time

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


class FakeImporter:
    def __init__(self):
        self.calls = []

    def status(self):
        return {"auto": True, "queue": 2, "checking": None, "no_key": False, "busy": False, "recent": []}

    def import_sure(self, want_missing=False):
        self.calls.append("sure")
        return {"imported": 1, "messages": ["Imported X"], "errors": []}

    def scan(self, path):
        import importer
        if path == "nope":
            raise importer.ImportError_(400, "That isn't a folder this computer can open")
        self.calls.append(("scan", path))
        return {"root": path, "folders": [], "queue": 0}

    def scan_result(self, path):
        return {"root": path, "folders": [], "queue": 0}

    def copy_in(self, folder, vid, fmt, want_missing):
        self.calls.append(("copy", folder, vid, fmt, want_missing))
        return {"message": "Copied", "batch": "b1", "copied": 2, "skipped": [], "target": "t"}

    def originals(self, batch):
        import importer
        if batch != "b1":
            raise importer.ImportError_(404, "No copies in that import")
        return {"recycled": 2}


class TestImportRoutes(unittest.TestCase):
    start_server, call, tearDown = TestServer.start, TestServer.call, TestServer.tearDown

    def setUp(self):
        self.imp = FakeImporter()
        self.start_server(importer=lambda t: self.imp)

    def test_status_and_sure(self):
        self.assertEqual(self.call("/api/import")[1]["queue"], 2)
        st, b = self.call("/api/import/sure", {})
        self.assertEqual((st, b["imported"], self.imp.calls), (200, 1, ["sure"]))

    def test_scan(self):
        st, b = self.call("/api/import/scan", {"path": P("D:\\Old comics")})
        self.assertEqual((st, b["root"]), (200, P("D:\\Old comics")))
        st, b = self.call("/api/import/scan", {"path": "nope"})
        self.assertEqual((st, b["error"]), (400, "That isn't a folder this computer can open"))
        st, b = self.call("/api/import/scan", {})
        self.assertEqual(st, 400)
        self.assertEqual(self.call("/api/import/scan?path=" + urllib.parse.quote(P("D:\\Old")))[1]["root"], P("D:\\Old"))

    def test_copy_and_originals(self):
        st, b = self.call("/api/import/copy", {"folder": P("D:\\Old\\Saga"), "volume_id": "7", "format": "issues",
                                               "want_missing": True})
        self.assertEqual((st, b["copied"]), (200, 2))
        self.assertEqual(self.imp.calls[-1], ("copy", P("D:\\Old\\Saga"), "7", "issues", True))
        self.assertEqual(self.call("/api/import/copy", {"folder": "x"})[0], 400)
        self.assertEqual(self.call("/api/import/originals", {"batch": "b1"})[1], {"recycled": 2})
        st, b = self.call("/api/import/originals", {"batch": "zz"})
        self.assertEqual((st, b["error"]), (404, "No copies in that import"))

    def test_auto_setting(self):
        self.assertIs(self.call("/api/settings")[1]["import_auto"], True)
        self.assertEqual(self.call("/api/settings", {"import_auto": False})[1]["import_auto"], False)
        self.assertIs(self.call("/api/settings")[1]["import_auto"], False)
        self.assertEqual(self.call("/api/settings", {"import_auto": "yes"})[0], 400)
        self.assertIs(self.call("/api/settings")[1]["dups_auto"], True)
        self.assertEqual(self.call("/api/settings", {"dups_auto": False})[1]["dups_auto"], False)
        self.assertIs(self.call("/api/settings")[1]["dups_auto"], False)
        self.assertIs(self.call("/api/settings")[1]["start_dashboard"], True)
        self.assertEqual(self.call("/api/settings", {"start_dashboard": False})[1]["start_dashboard"], False)
        self.assertIs(self.call("/api/settings")[1]["start_dashboard"], False)

    def test_file_types(self):
        got = self.call("/api/settings")[1]
        self.assertEqual((got["file_types"], got["pdf_ready"]), ({"cbr": True, "cbz": True, "pdf": True}, pdf.available()))
        st, b = self.call("/api/settings", {"file_types": {"cbr": True, "cbz": True, "pdf": False}})
        self.assertEqual((st, b["file_types"]["pdf"]), (200, False))
        self.assertIs(self.call("/api/settings")[1]["file_types"]["pdf"], False)
        st, b = self.call("/api/settings", {"file_types": {"cbr": False, "cbz": False, "pdf": False}})
        self.assertEqual((st, b["error"]), (400, "Leave at least one file type on"))
        self.assertEqual(self.call("/api/settings", {"file_types": "all"})[0], 400)

    def test_languages(self):
        got = self.call("/api/settings")[1]
        self.assertEqual(got["languages"], ["English"])
        self.assertIn("German", got["all_languages"])
        self.assertEqual(self.call("/api/settings", {"languages": ["German", "English"]})[1]["languages"], ["English", "German"])
        self.assertEqual(self.call("/api/settings")[1]["languages"], ["English", "German"])
        st, b = self.call("/api/settings", {"languages": []})
        self.assertEqual((st, b["error"]), (400, "Leave at least one language on"))

    def test_automatic_search_settings(self):
        got = self.call("/api/settings")[1]
        self.assertEqual({k: got[k] for k in ("auto_search", "auto_every_hours", "auto_batch", "auto_daily_downloads",
                                              "min_free_gb")}, {"auto_search": True, "auto_every_hours": 6,
                                                                "auto_batch": 40, "auto_daily_downloads": 60,
                                                                "min_free_gb": 5})
        st, b = self.call("/api/settings", {"auto_search": False, "auto_every_hours": 12, "min_free_gb": 2.5})
        self.assertEqual((st, b["auto_search"], b["auto_every_hours"], b["min_free_gb"]), (200, False, 12, 2.5))
        self.assertEqual(self.call("/api/settings")[1]["auto_every_hours"], 12)
        self.assertEqual(self.call("/api/settings", {"rss_every_minutes": 0, "rss_digital_only": False})[0], 200)
        got = self.call("/api/settings")[1]
        self.assertEqual((got["rss_every_minutes"], got["rss_digital_only"]), (0, False))
        for bad in ({"auto_every_hours": 0}, {"auto_batch": 1.5}, {"auto_daily_downloads": "60"},
                    {"auto_search": 1}, {"min_free_gb": -1}, {"auto_batch": True}, {"rss_every_minutes": 2000},
                    {"rss_digital_only": "no"}):
            self.assertEqual(self.call("/api/settings", bad)[0], 400, bad)


class TestImportRoutesNotSetUp(unittest.TestCase):
    start_server, call, tearDown = TestServer.start, TestServer.call, TestServer.tearDown

    def test_503(self):
        self.start_server()
        st, b = self.call("/api/import")
        self.assertEqual((st, b["error"]), (503, "Import isn't set up"))


if __name__ == "__main__":
    unittest.main()


class TestEditRoutes(unittest.TestCase):
    start, call, tearDown = TestServer.start, TestServer.call, TestServer.tearDown

    def open(self):
        self.start(editing=True)

    def skip(self, iid="a2", status="Skipped"):
        return self.call("/api/series/A/issues/status", {"issues": [{"issue_id": iid, "annual": False}],
                                                         "status": status})

    def gallery_status(self, iid="a2"):
        g = self.call("/api/series/A/gallery")[1]
        return next(i["status"] for i in g["issues"] if i["issue_id"] == iid)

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
        self.assertNotIn("mylar_indexers", b)
        self.assertEqual(self.stored()["easynews"]["password"], "PW-easy-123")
        self.call("/api/settings/sources")
        self.call("/api/settings")
        st, h = self.call("/api/health")
        self.assertEqual(h["sources"], {"dc": "ok", "easynews": "ok", "usenet": "ok", "getcomics": "ok", "torrents": "off", "soulseek": "off"})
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
        self.assertTrue(self.stored()["dc"]["enabled"])  # on by its login in config.ini: saving something else keeps it on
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
            {"usenet": {"sab": {"category": 5}}},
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
        self.cat.settings_set("sources", {"dc": {"enabled": True}, "easynews": {"enabled": True, "user": "u", "password": "p"},
                                          "getcomics": {"enabled": False}})
        self.sources.reload()
        self.sources.get("dc").status = lambda: "unreachable"
        st, b = self.call("/api/series/A/search", {})
        self.assertEqual(st, 200, b)
        self.cat.settings_set("sources", {"easynews": {"enabled": False}, "getcomics": {"enabled": False}})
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


    def test_network_names_when_listening_on_the_network(self):
        import http.client
        self.start(sources=True, allowed_hosts=("192.168.1.9", "FRANKPC"))
        port = self.srv.server_address[1]

        def ask(method, headers, path="/api/settings/sources", body=None):
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            c.request(method, path, body=body, headers=headers)
            r = c.getresponse()
            r.read()
            c.close()
            return r.status
        body = b'{"easynews": {"enabled": true}}'
        self.assertEqual(ask("GET", {"Host": "192.168.1.9:%d" % port}), 200)
        self.assertEqual(ask("GET", {"Host": "frankpc:%d" % port}), 200)
        self.assertEqual(ask("GET", {"Host": "evil.example:%d" % port}), 403)  # DNS rebinding stays refused
        self.assertEqual(ask("POST", {"Content-Type": "application/json", "Host": "192.168.1.9:%d" % port,
                                      "Origin": "https://evil.example"}, body=body), 403)
        self.assertEqual(ask("POST", {"Content-Type": "application/json", "Host": "192.168.1.9:%d" % port,
                                      "Origin": "http://192.168.1.9:%d" % port}, body=body), 200)

    def test_network_names_refused_when_local_only(self):
        import http.client
        self.start()
        port = self.srv.server_address[1]
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        c.request("GET", "/api/health", headers={"Host": "192.168.1.9:%d" % port})
        self.assertEqual(c.getresponse().status, 403)
        c.close()


class FakeMylarImport:
    def __init__(self, t):
        self.runs = []
        t.mylar_fake = self

    def suggested(self):
        return {"folder": P("Q:\\Mylar3")}

    def run(self, folder):
        import mylar_import
        self.runs.append(folder)
        if folder == "bad":
            raise mylar_import.MylarImportError("There's no mylar.db in bad")
        return {"series": 2, "issues": 4, "skipped": [], "batch": "b1", "notes": [], "library": [],
                "comicvine": "added", "usenet": "none", "sab": False, "indexers": 0}


class TestMylarImportRoutes(unittest.TestCase):
    start, call, tearDown = TestServer.start, TestServer.call, TestServer.tearDown

    def test_suggested_folder_and_import(self):
        self.start(mylar=FakeMylarImport)
        self.assertEqual(self.call("/api/mylar-import"), (200, {"folder": P("Q:\\Mylar3")}))
        st, b = self.call("/api/mylar-import", {"folder": P("Q:\\Mylar3")})
        self.assertEqual((st, b["series"], b["comicvine"]), (200, 2, "added"))
        self.assertEqual(self.mylar_fake.runs, [P("Q:\\Mylar3")])

    def test_problems_are_said(self):
        self.start(mylar=FakeMylarImport)
        st, b = self.call("/api/mylar-import", {"folder": "bad"})
        self.assertEqual((st, b["error"]), (400, "There's no mylar.db in bad"))
        st, b = self.call("/api/mylar-import", {})
        self.assertEqual(st, 400)

    def test_not_set_up(self):
        self.start()
        self.assertEqual(self.call("/api/mylar-import")[0], 503)


class FakeNotifier:
    def __init__(self, t):
        self.tested = []

    def test(self, name):
        import notify
        self.tested.append(name)
        if name == "pushover":
            raise notify.NotifyError("Pushover needs its app token and user key")
        return {"ok": True}


class TestConnections(unittest.TestCase):
    def test_a_burst_of_connections_isnt_turned_away(self):
        import socket
        srv = server.Server(("127.0.0.1", 0), server.BaseHTTPRequestHandler)  # not taking any yet: they queue
        socks = []
        try:
            for _ in range(60):  # a page asks for its files and covers all at once
                socks.append(socket.create_connection(srv.server_address, timeout=3))
        finally:
            for s in socks:
                s.close()
            srv.server_close()
        self.assertEqual(len(socks), 60)


class TestReaderRoutes(unittest.TestCase):
    """The web reader's routes and the OPDS feed, over a real .cbz in the test's folder."""
    start_server, call, tearDown = TestServer.start, TestServer.call, TestServer.tearDown

    def start(self, library=None, lists=None):
        import zipfile
        import reader
        import opds
        from tests.test_library import jpeg

        def build(t):
            self.book = os.path.join(t.tmp.name, "Series A 001.cbz")
            with zipfile.ZipFile(self.book, "w") as z:
                for n in (3, 1, 2):
                    z.writestr("p%d.jpg" % n, jpeg(n, n))
            self.book2 = os.path.join(t.tmp.name, "Series A 002.cbz")
            with zipfile.ZipFile(self.book2, "w") as z:
                z.writestr("p1.jpg", jpeg(9, 9))
            c = sqlite3.connect(t.cat.path)
            with c:
                c.executemany("insert into files (key, path, size, mtime, height, comic_id, issue_id, annual, kind, "
                              "seen_at) values (?, ?, 1, 1, 3000, 'A', ?, 0, 'digital', 1.0)",
                              [("k1", self.book, "a1"), ("k2", self.book2, "a2")])
            c.close()
            rdr = reader.Reader(os.path.join(t.tmp.name, "cache"))
            return reader.Books(rdr, reader.ReadState(t.cat.path), opds.Shelf(t.cat.path, count_pages=lambda p: len(rdr.pages(p))))
        self.start_server(books=build, covers=True, library=library, lists=lists)

    def raw(self, path):
        with urllib.request.urlopen(self.base + path, timeout=10) as r:
            return r.status, r.headers.get("Content-Type"), r.read()

    def test_the_covers_inside_a_variant_file(self):
        lib = mock.Mock()
        self.start(lib)
        pack = os.path.join(self.tmp.name, "Series A 001 (2 Variant Covers Only).cbz")
        with zipfile.ZipFile(pack, "w") as z:
            for n in ("1b-(RI Variant).jpg", "1c-(Sub Variant).jpg", "zzz-credits.jpg"):
                z.writestr(n, JPEG)
        rows = [dict(key=k, path=p, comic_id="A", issue_id="a1", annual=False, label="x")
                for k, p in (("v1", pack), ("v2", self.book2), ("v3", os.path.join(self.tmp.name, "gone.cbz")))]
        lib.variants = lambda cid=None: [r for r in rows if cid in (None, r["comic_id"])]
        u = "/api/library/variants/inside?comic_id=A&issue_id="
        self.assertEqual(self.call(u + "a1")[1], {"files": {"v1": [{"n": 0, "title": "RI Variant"}, {"n": 1, "title": "Sub Variant"}]}})
        self.assertEqual(self.call(u + "a1&annual=1")[1], {"files": {}})
        lib.row = lambda key: next((r for r in rows if r["key"] == key), None)
        self.covers.file = lambda key, path, size, page=0, read=None: self.asked.append((key, page, read and read())) or self.covers.path
        self.asked = []
        for q in ("v1&n=1", "v1&n=9", "v1"):
            self.assertEqual(self.raw("/api/cover/file?key=" + q)[0], 200)
        self.assertEqual(self.asked, [("v1", 1, JPEG), ("v1", 9, None), ("v1", 0, None)])
        self.assertEqual(self.call("/api/cover/file?key=v1&n=x")[0], 400)

    def test_a_list_says_which_file_each_issue_is(self):
        import cvdb
        from reading_lists import ReadingLists
        self.start(lists=lambda t: ReadingLists(t.cat.path, cvdb.CvStore(t.cat.path)))
        c = sqlite3.connect(self.cat.path)
        with c:  # the library has been scanned
            c.execute("insert or replace into meta (key, value) values ('library_indexed_at', '1')")
        c.close()
        lid = self.call("/api/lists", {"name": "Mine"})[1]["list_id"]
        self.call("/api/lists/%d/items" % lid, {"issue_ids": ["a2", "a1"]})
        self.call("/api/read/position", {"key": "k1", "page": 1})
        items = self.call("/api/lists/%d" % lid)[1]["items"]
        self.assertEqual([(i["issue_id"], i["key"]) for i in items], [("a2", "k2"), ("a1", "k1")])
        self.assertEqual([i["reading"] and i["reading"]["page"] for i in items], [None, 1])

    def test_read_a_book(self):
        from tests.test_library import jpeg
        self.start()
        st, b = self.call("/api/read/book?key=k1")
        self.assertEqual((st, b["label"], b["pages"], b["state"], b["next_series"]["key"]),
                         (200, "Series A #1", 3, None, "k2"))
        self.assertEqual(self.raw("/api/read/page?key=k1&n=1"), (200, "image/jpeg", jpeg(2, 2)))
        self.assertEqual(self.call("/api/read/page?key=k1&n=3")[0], 404)
        self.assertEqual(self.call("/api/read/wide?key=k1")[1], {"wide": []})
        self.assertEqual(self.call("/api/read/wide?key=nope")[0], 404)
        self.assertEqual(self.call("/api/read/book?key=nope")[0], 404)
        st, b = self.call("/api/read/position", {"key": "k1", "page": 2})
        self.assertEqual((st, b["finished"]), (200, True))
        self.assertTrue(self.call("/api/read/series/A")[1]["reading"]["a1:0"]["finished"])
        self.assertEqual(self.call("/api/read/mark", {"comic_id": "A", "issue_id": "a1", "annual": False, "read": False})[0], 200)
        self.assertEqual(self.call("/api/read/series/A")[1]["reading"], {})
        self.assertEqual(self.call("/api/read/home")[1]["continue"], [])
        self.assertEqual(self.call("/api/read/position", {"key": "k1", "page": 9})[0], 400)

    def test_reset_a_series_reading(self):
        self.start()
        self.call("/api/read/position", {"key": "k1", "page": 2})
        self.assertEqual(self.call("/api/read/reset", {"comic_id": "B"}), (200, {"reset": 0}))
        self.assertEqual(self.call("/api/read/reset", {"comic_id": "A"}), (200, {"reset": 1}))
        self.assertEqual(self.call("/api/read/series/A")[1]["reading"], {})
        for bad in ({}, {"comic_id": 5}, {"comic_id": ""}):
            self.assertEqual(self.call("/api/read/reset", bad)[0], 400)

    def test_the_reading_diary(self):
        self.start()
        self.assertEqual(self.call("/api/read/diary")[1]["reads"], [])
        self.call("/api/read/position", {"key": "k1", "page": 2})
        st, b = self.call("/api/read/diary")
        [r] = b["reads"]
        self.assertEqual((st, r["issue_id"], r["pages"], b["totals"]["reads"], b["years"][0]["year"]), (200, "a1", 3, 1, b["year"]))
        self.assertEqual(self.call("/api/read/diary?year=1999")[1]["reads"], [])
        for bad in ("x", "0", "99999"):
            self.assertEqual(self.call("/api/read/diary?year=" + bad)[0], 400)
        for bad in ({}, {"id": "1"}, {"id": True}):
            self.assertEqual(self.call("/api/read/diary/remove", bad)[0], 400)
        self.assertEqual(self.call("/api/read/diary/remove", {"id": r["id"]})[0], 200)
        self.assertEqual(self.call("/api/read/diary/remove", {"id": r["id"]})[0], 404)
        self.assertEqual(self.call("/api/read/diary")[1]["reads"], [])

    def test_collected_in(self):
        self.start()
        self.assertEqual(self.call("/api/series/A/collected"), (200, {"books": [], "collects": [], "credit": "Grand Comics Database"}))
        c = sqlite3.connect(self.cat.path)
        with c:
            c.execute("insert into gcd_books values (7, 3, 'A Book', '1', '', 160, 2012, 'a book')")
            c.execute("insert into gcd_inside values ('A', 'a1', 7)")
        c.close()
        [b] = self.call("/api/series/A/collected")[1]["books"]
        self.assertEqual((b["name"], b["issues"], b["have"]), ("A Book", ["a1"], None))
        self.assertEqual(self.call("/api/series/nope/collected")[1]["books"], [])

    def test_stars_tags_and_notes(self):
        self.start()
        self.assertEqual(self.call("/api/mine/series/A"), (200, {"series": None, "issues": {}}))
        self.assertEqual(self.call("/api/mine", {"comic_id": "A", "issue_id": "a1", "stars": 4, "tags": ["x"]}), (200, {"mine": {"stars": 4, "tags": ["x"], "note": ""}}))
        self.assertEqual(self.call("/api/mine", {"comic_id": "A", "issue_id": "", "note": "all of it"})[0], 200)
        self.assertEqual(self.call("/api/mine/series/A")[1], {"series": {"stars": None, "tags": [], "note": "all of it"}, "issues": {"a1:0": {"stars": 4, "tags": ["x"], "note": ""}}})
        self.assertEqual(self.call("/api/mine/tags")[1], {"tags": [{"tag": "x", "count": 1}]})
        for bad in ({"comic_id": "A", "issue_id": "a1", "stars": 9}, {"comic_id": "A", "stars": 3}, {"comic_id": "A", "issue_id": "a1"}, {"comic_id": "A", "issue_id": "zz", "stars": 3}):
            self.assertEqual(self.call("/api/mine", bad)[0], 400, bad)

    def test_key_issues(self):
        self.start()
        self.assertEqual(self.call("/api/keys"), (200, {"keys": [], "credit": "Grand Comics Database"}))
        c = sqlite3.connect(self.cat.path)
        with c:
            c.execute("insert into gcd_keys values ('A', 'a1', 'Mystique', '', 200)")
        c.close()
        self.assertEqual([(k["issue_id"], k["who"]) for k in self.call("/api/keys")[1]["keys"]], [("a1", ["Mystique"])])
        self.assertEqual(self.call("/api/series/A/keys"), (200, {"keys": {"a1": ["Mystique"]}}))

    def test_read_next_not_now_and_surprise_me(self):
        self.start()
        one = {"comic_id": "A", "issue_id": "a1", "annual": False}
        self.assertEqual(self.call("/api/read/pile", {"issues": [one, dict(one, issue_id="a2")]}), (200, {"added": 2}))
        self.assertEqual([x["key"] for x in self.call("/api/read/pile")[1]["pile"]], ["k1", "k2"])
        self.call("/api/read/pile/top", dict(one, issue_id="a2"))
        self.assertEqual([x["key"] for x in self.call("/api/read/home")[1]["pile"]], ["k2", "k1"])
        self.assertEqual(self.call("/api/read/book?key=k2")[1]["next_pile"]["key"], "k1")
        self.assertEqual(self.call("/api/read/pile/remove", one)[0], 200)
        self.assertEqual(self.call("/api/read/pile/remove", one)[0], 404)
        self.call("/api/read/position", {"key": "k1", "page": 1})
        self.assertEqual(len(self.call("/api/read/home")[1]["continue"]), 1)
        self.assertEqual(self.call("/api/read/not-now", {"comic_id": "A"})[0], 200)
        self.assertEqual(self.call("/api/read/home")[1]["continue"], [])
        self.assertEqual(self.call("/api/read/surprise", {"series": ["A"]})[1]["pick"]["key"], "k1")
        self.assertIsNone(self.call("/api/read/surprise", {"series": []})[1]["pick"])
        self.assertIsNotNone(self.call("/api/read/surprise", {})[1]["pick"])
        for path, bad in (("/api/read/pile", {"issues": [{"comic_id": 1}]}), ("/api/read/not-now", {}), ("/api/read/surprise", {"series": "A"})):
            self.assertEqual(self.call(path, bad)[0], 400)

    def test_which_way_a_series_is_read(self):
        self.start()
        self.assertEqual(self.call("/api/read/book?key=k1")[1]["way"], "ltr")
        self.assertEqual(self.call("/api/read/way", {"comic_id": "A", "way": "rtl"})[0], 200)
        self.assertEqual([self.call("/api/read/book?key=" + k)[1]["way"] for k in ("k1", "k2")], ["rtl", "rtl"])
        self.call("/api/read/way", {"comic_id": "A", "way": "ltr"})
        self.assertEqual(self.cat.settings_get("reader_ways", None), {})  # the ordinary way isn't kept
        for bad in ({}, {"comic_id": "A"}, {"comic_id": "A", "way": "up"}, {"comic_id": 1, "way": "rtl"}):
            self.assertEqual(self.call("/api/read/way", bad)[0], 400)

    def test_reading_home(self):
        self.start()
        self.assertEqual(self.call("/api/read/home")[1]["continue"], [])
        self.call("/api/read/position", {"key": "k1", "page": 2})  # finished #1: #2 is next
        st, b = self.call("/api/read/home")
        self.assertEqual((st, [(x["kind"], x["key"]) for x in b["continue"]]), (200, [("series", "k2")]))
        self.assertEqual([(x["series"], x["count"]) for x in b["recent"]], [("Series A", 2)])  # one card per series

    def test_bundle(self):
        self.start()
        st, b = self.call("/api/read/bundle?key=k1")
        self.assertEqual((st, b["spec"], b["suggest"], b["label"]), (200, None, None, "Series A #1"))
        st, b = self.call("/api/read/bundle", {"key": "k1", "spec": "1-4"})
        self.assertEqual((st, b["covers"]), (200, ["1", "2", "3", "4"]))
        self.assertEqual(self.call("/api/read/bundle?key=k1")[1]["spec"], "1-4")
        self.assertEqual(self.call("/api/read/bundle", {"key": "k1", "spec": "x"})[0], 400)
        self.assertEqual(self.call("/api/read/bundle", {"key": "k1", "spec": "40-50"})[0], 400)
        self.assertEqual(self.call("/api/read/bundle", {"key": "nope", "spec": "1-2"})[0], 404)
        self.assertEqual(self.call("/api/read/bundle", {"key": "k1", "spec": ""})[1]["covers"], [])

    def test_reading_an_issue_inside_a_bundle(self):
        import zipfile
        from tests.test_library import jpeg
        self.start()
        book3 = os.path.join(self.tmp.name, "Series A 003-005.cbz")
        with zipfile.ZipFile(book3, "w") as z:
            for n, name in enumerate(["c003 p1", "c003 p2", "c004 p1", "c004 p2", "c005 p1"], 1):
                z.writestr(name + ".jpg", jpeg(n, n))
        c = sqlite3.connect(self.cat.path)
        with c:
            c.execute("insert into files (key, path, size, mtime, height, comic_id, issue_id, annual, kind, seen_at) "
                      "values ('k3', ?, 1, 1, 3000, 'A', 'a3', 0, 'digital', 2.0)", (book3,))
        c.close()
        self.cat.set_bundle("k3", "3-5")
        st, b = self.call("/api/read/book?key=k3&issue=a4")
        self.assertEqual((st, b["label"], b["issue_id"], b["pages"], b["part"]), (200, "Series A #4", "a4", 2, [2, 4]))
        self.assertEqual((b["next_series"]["key"], b["next_series"]["issue"], b["next_series"]["label"]),
                         ("k3", "a5", "Series A #5"))
        self.assertEqual(self.raw("/api/read/page?key=k3&issue=a4&n=0")[2], jpeg(3, 3))  # c004's first page
        self.assertEqual(self.call("/api/read/page?key=k3&issue=a4&n=2")[0], 404)  # past #4's last page
        st, r = self.call("/api/read/position", {"key": "k3", "issue": "a4", "page": 1})
        self.assertEqual((st, r["finished"]), (200, True))
        reading = self.call("/api/read/series/A")[1]["reading"]
        self.assertTrue(reading["a4:0"]["finished"])
        self.assertNotIn("a3:0", reading)
        st, b = self.call("/api/read/book?key=k3")  # its own issue, #3
        self.assertEqual((b["issue_id"], b["pages"]), ("a3", 2))
        self.assertIsNone(self.call("/api/read/book?key=k3&issue=a5")[1]["next_series"])  # the last part
        self.assertEqual(self.call("/api/read/book?key=k3&issue=a1")[0], 404)  # not in the bundle
        self.assertEqual(self.call("/api/read/book?key=k1&issue=a2")[0], 404)  # not a bundle

    def test_opds(self):
        import xml.etree.ElementTree as ET
        from tests.test_library import jpeg
        self.start()
        st, ctype, body = self.raw("/opds")
        self.assertTrue(ctype.startswith("application/atom+xml"))
        ET.fromstring(body)
        st, ctype, body = self.raw("/opds/series/A")
        root = ET.fromstring(body)
        A = "{http://www.w3.org/2005/Atom}"
        self.assertEqual([e.find(A + "title").text for e in root.findall(A + "entry")], ["Series A #1", "Series A #2"])
        self.assertIn(b'pse:count="3"', body)
        self.assertEqual(self.raw("/opds/page?key=k1&n=0")[2], jpeg(1, 1))
        st, ctype, body = self.raw("/opds/file?key=k1")
        with open(self.book, "rb") as f:
            self.assertEqual(body, f.read())
        self.call("/api/read/position", {"key": "k1", "page": 1})
        self.assertIn(b"Series A #1", self.raw("/opds/continue")[2])
        self.assertIn(b"/opds/unread/A", self.raw("/opds/unread?letter=S")[2])
        self.assertIn(b"Series A #1", self.raw("/opds/unread/A")[2])
        self.assertIn(b"/opds/series/A", self.raw("/opds/search?q=series%20a")[2])
        self.assertIn("opensearchdescription", self.raw("/opds/search.xml")[1])
        self.assertEqual(self.call("/opds/unread/nope")[0], 404)
        for p in ("/opds/pile", "/opds/unread", "/opds/search", "/opds/recent", "/opds/series", "/opds/series?letter=S", "/opds/publishers",
                  "/opds/publisher?name=Pub%20A", "/opds/franchises", "/opds/heroes", "/opds/lists"):
            ET.fromstring(self.raw(p)[2])
        c = store.open_db(self.cat.path)
        with c:
            c.execute("insert into franchises (id, name, kind, source) values ('own-1', 'Trek', 'franchise', 'own')")
            c.execute("insert into franchise_series (franchise_id, comic_id, how) values ('own-1', 'A', 'added')")
        c.close()
        self.assertIn(b"/opds/series/A", self.raw("/opds/franchise?id=own-1")[2])
        self.assertEqual(self.call("/opds/franchise?id=nope")[0], 404)
        self.assertEqual(self.call("/opds/file?key=nope")[0], 404)

    def test_opds_covers_and_files_have_short_addresses_ending_in_their_kind(self):
        # OpenComic saves what it fetches under a name made from the address: its ending says what the file is
        self.start()
        links = re.findall(r'href="(/opds/(?:cover|thumb|file)/[^"]+)"', self.raw("/opds/series/A")[2].decode())
        self.assertEqual(links[:3], ["/opds/file/A/a1.cbz", "/opds/cover/A/a1.jpg", "/opds/thumb/A/a1.jpg"])
        with open(self.book, "rb") as f:
            self.assertEqual(self.raw(links[0])[2], f.read())
        with self.assertLogs("mylar-airdcpp", "INFO") as said:
            for p in links[1:3]:
                st, ctype, body = self.raw(p)
                self.assertTrue(ctype.startswith("image/"), ctype)
                self.assertTrue(body)
            self.raw("/opds/series/A")  # a request is logged just after it's answered: once this one is, so were the rest
            end = time.monotonic() + 5
            while not any("/opds/series/A" in line for line in said.output) and time.monotonic() < end:
                time.sleep(0.01)
        # a series asks for fifty covers at once: not worth a line each
        self.assertEqual([x for x in said.output if "/opds/cover/" in x or "/opds/thumb/" in x], [])
        for p in ("/opds/cover/A/nope.jpg", "/opds/thumb/A/a1a.jpg", "/opds/file/A/nope.cbz"):
            self.assertEqual(self.call(p)[0], 404)


class FakeDrop:
    def __init__(self, folder):
        self.folder_fn, self.scans, self.woken, self.assigned, self.last = (lambda: folder), 0, 0, [], 5.0

    def folder(self):
        return self.folder_fn() or None

    def waiting(self):
        return [{"path": P("D:\\Drop\\X 001.cbz"), "name": "X 001.cbz", "size": 9, "reason": "no series called X"}]

    def scan(self):
        self.scans += 1
        return {"filed": 1, "waiting": 1}

    def wake(self):
        self.woken += 1

    def assign(self, path, comic_id, issue_id, annual):
        import drop
        if comic_id == "nope":
            raise drop.DropError(409, "not better than what you have")
        self.assigned.append((path, comic_id, issue_id, annual))
        return {"state": "filed", "message": "filed", "paths": []}

    def retry(self, paths):
        return {"trying": 7 if paths is None else len(paths)}

    def set_aside(self, paths):
        import drop
        if paths == ["gone"]:
            raise drop.DropError(404, "That file isn't in the drop folder any more")
        return {"moved": len(paths), "problems": []}


class TestDropRoutes(unittest.TestCase):
    start_server, call, tearDown = TestServer.start, TestServer.call, TestServer.tearDown

    def test_routes_and_setting(self):
        self.box = None
        saved = {}

        def build(t):
            t.cat.settings_set("drop_folder", "")
            self.box = FakeDrop(None)
            self.box.folder_fn = lambda: t.cat.settings_get("drop_folder", "") or None
            return self.box
        self.start_server(drop=build)
        st, b = self.call("/api/drop")
        self.assertEqual((st, b["folder"], len(b["waiting"])), (200, "", 1))
        other = tempfile.TemporaryDirectory()
        self.addCleanup(other.cleanup)
        self.assertEqual(self.call("/api/settings", {"drop_folder": self.tmp.name})[0], 400)  # staging's folder
        self.assertEqual(self.call("/api/settings", {"drop_folder": "relative"})[0], 400)
        st, b = self.call("/api/settings", {"drop_folder": other.name})
        self.assertEqual((st, b["drop_folder"], self.box.woken), (200, other.name, 1))
        self.assertEqual(self.call("/api/settings")[1]["drop_folder"], other.name)
        self.assertEqual(self.call("/api/drop/scan", {})[1], {"filed": 1, "waiting": 1})
        st, b = self.call("/api/drop/assign", {"path": P("D:\\Drop\\X 001.cbz"), "comic_id": "A", "issue_id": "a1",
                                               "annual": False})
        self.assertEqual((st, self.box.assigned), (200, [(P("D:\\Drop\\X 001.cbz"), "A", "a1", False)]))
        self.assertEqual(self.call("/api/drop/assign", {"path": "p.cbz", "comic_id": "nope", "issue_id": "a1"})[0], 409)
        self.assertEqual(self.call("/api/drop/assign", {"path": 3})[0], 400)
        self.assertEqual(self.call("/api/drop/retry", {})[1], {"trying": 7})
        self.assertEqual(self.call("/api/drop/retry", {"paths": ["a", "b"]})[1], {"trying": 2})
        self.assertEqual(self.call("/api/drop/aside", {"paths": ["a"]})[1], {"moved": 1, "problems": []})
        self.assertEqual(self.call("/api/drop/aside", {"paths": ["gone"]})[0], 404)
        for bad in ({}, {"paths": []}, {"paths": "a"}, {"paths": [1]}):
            self.assertEqual(self.call("/api/drop/aside", bad)[0], 400, bad)
        self.assertEqual(self.call("/api/drop/retry", {"paths": "a"})[0], 400)
        self.assertEqual(self.call("/api/settings", {"drop_folder": ""})[1]["drop_folder"], "")


class FakeExtra:
    def files(self, reviewed=False, key=None):
        return [{"key": key or "k", "reviewed": reviewed}]

    def pages(self, key):
        if key != "k":
            import reader
            raise reader.ReadError(404, "no such file")
        return {"pages": 9, "likely": [1], "show": 6}

    def progress(self):
        return {"checked": 1, "total": 9}

    def page(self, key, n):
        return b"\xff\xd8page%d" % n, "image/jpeg"

    def save(self, key, picks):
        if not picks:
            raise ValueError("Tick at least one page")
        return {"saved": len(picks), "skipped": [], "failed": 0, "batch": "b"}

    def dismiss(self, key, done):
        self.done = (key, done)


class TestExtraCoverRoutes(unittest.TestCase):
    start_server, call, tearDown = TestServer.start, TestServer.call, TestServer.tearDown

    def test_routes(self):
        x = FakeExtra()
        self.start_server(extra=x)
        self.assertEqual(self.call("/api/extra-covers")[1]["files"], [{"key": "k", "reviewed": False}])
        self.assertTrue(self.call("/api/extra-covers?reviewed=1")[1]["files"][0]["reviewed"])
        self.assertEqual(self.call("/api/extra-covers")[1]["looking"], {"checked": 1, "total": 9})
        self.assertEqual(self.call("/api/extra-covers?key=z")[1], {"files": [{"key": "z", "reviewed": False}], "looking": None})
        self.assertEqual(self.call("/api/extra-covers/pages?key=k")[1]["likely"], [1])
        self.assertEqual(self.call("/api/extra-covers/pages?key=z")[0], 404)
        with urllib.request.urlopen(self.base + "/api/extra-covers/page?key=k&n=3", timeout=10) as r:
            self.assertEqual((r.headers.get("Content-Type"), r.read()), ("image/jpeg", b"\xff\xd8page3"))
        self.assertEqual(self.call("/api/extra-covers/page?key=k&n=-1")[0], 400)
        self.assertEqual(self.call("/api/extra-covers/save", {"key": "k", "picks": [{"n": 1}]})[1]["saved"], 1)
        self.assertEqual(self.call("/api/extra-covers/save", {"key": "k", "picks": []})[0], 400)
        self.assertEqual(self.call("/api/extra-covers/reviewed", {"key": "k", "reviewed": True})[0], 200)
        self.assertEqual(x.done, ("k", True))
        self.assertEqual(self.call("/api/extra-covers/reviewed", {"key": "k"})[0], 400)


class FakeChecker:
    def __init__(self):
        self.on, self.done = False, None

    def status(self):
        return dict(running=self.on, checked=4, total=9, bytes_left=5, now=None, damaged=4)

    def damaged(self, comic_id=None):
        f = dict(name="x", comic_id="B", annual=False, variant=None, series="Series B", year="2019", wrong="it's empty", left=False)
        out = [dict(f, key="k1", path="b1", issue_id="b1", number="1"), dict(f, key="k2", path="b2", issue_id="b2", number="2"),
               dict(f, key="k3", path="b2v", issue_id="b2", number="2", variant="Cover B"),
               dict(f, key="k4", path="?", issue_id=None, number=None, comic_id=None, series=None)]
        return [x for x in out if comic_id in (None, x["comic_id"])]

    def set_running(self, on):
        self.on = on

    def leave(self, key, left):
        self.done = (key, left)
        return key == "k1"

    def check(self, key):
        if key != "k1":
            raise KeyError(key)
        return "it's empty"


class TestDamagedRoutes(unittest.TestCase):
    start_server, call, tearDown = TestServer.start, TestServer.call, TestServer.tearDown

    def begin(self):
        lib, chk = FakeLibrary(), FakeChecker()
        # issue 2 has a sound copy beside its damaged one
        lib.files_for = lambda cid, iid, annual: [{"path": "b1"}] if iid == "b1" else [{"path": "b2"}, {"path": "sound"}]
        self.start_server(library=lib, checker=chk)
        return chk

    def test_the_list(self):
        self.begin()
        st, b = self.call("/api/damaged")
        self.assertEqual((st, b["checked"], b["total"]), (200, 4, 9))
        self.assertEqual([(f["key"], f["findable"], f["spare"]) for f in b["files"]],
                         [("k1", True, False), ("k2", False, True), ("k3", False, False), ("k4", False, False)])
        self.assertEqual(self.call("/api/dashboard/waiting")[1]["damaged"], 4)

    def test_start_pause_leave_and_one_now(self):
        chk = self.begin()
        self.assertTrue(self.call("/api/damaged/run", {"run": True})[1]["running"])
        self.assertFalse(self.call("/api/damaged/run", {"run": False})[1]["running"])
        self.assertEqual(self.call("/api/damaged/run", {"run": "yes"})[0], 400)
        self.assertEqual(self.call("/api/damaged/leave", {"key": "k1", "left": True})[0], 200)
        self.assertEqual(chk.done, ("k1", True))
        self.assertEqual(self.call("/api/damaged/leave", {"key": "zz", "left": True})[0], 404)
        self.assertEqual(self.call("/api/damaged/check", {"key": "k1"})[1], {"wrong": "it's empty"})
        self.assertEqual(self.call("/api/damaged/check", {"key": "zz"})[0], 404)

    def test_searching_for_a_better_copy(self):
        self.begin()
        self.assertEqual([(s["comic_id"], s["missing"]) for s in self.call("/api/series?mode=damaged")[1]["series"]], [("B", 1)])
        got = self.call("/api/series/B/issues?mode=damaged")[1]["issues"]
        self.assertEqual([(i["issue_id"], i["status"]) for i in got], [("b1", "Damaged")])
        self.assertEqual(self.call("/api/series/B/search", {"mode": "damaged", "issue_ids": ["b1"]})[0], 200)
        self.assertEqual(self.call("/api/series/B/search", {"mode": "damaged", "issue_ids": ["b2"]})[0], 400)

    def test_without_a_checker(self):
        self.start_server(library=FakeLibrary())
        self.assertEqual(self.call("/api/damaged")[0], 503)
        self.assertEqual(self.call("/api/series?mode=damaged")[0], 503)


class FakeConnecting:
    def page(self):
        return {"sets": [], "pictures": []}

    def save(self, pieces, replaces=()):
        if not pieces:
            raise ValueError("A picture needs at least two covers")
        return {"id": 7, "replaced": replaces}

    def forget(self, pid):
        if pid != 7:
            raise KeyError(pid)

    def find(self, key):
        if key != "s":
            raise KeyError(key)
        return "j1-x"


class TestConnectingRoutes(unittest.TestCase):
    start_server, call, tearDown = TestServer.start, TestServer.call, TestServer.tearDown

    def test_routes(self):
        self.start_server(connecting=FakeConnecting())
        self.assertEqual(self.call("/api/connecting"), (200, {"sets": [], "pictures": []}))
        self.assertEqual(self.call("/api/connecting/save", {"pieces": [1], "replaces": [3]}), (200, {"id": 7, "replaced": [3]}))
        self.assertEqual(self.call("/api/connecting/save", {"pieces": []})[0], 400)
        self.assertEqual(self.call("/api/connecting/save", ["x"])[0], 400)
        self.assertEqual(self.call("/api/connecting/forget", {"id": 7})[0], 200)
        self.assertEqual(self.call("/api/connecting/forget", {"id": 8})[0], 404)
        self.assertEqual(self.call("/api/connecting/nope")[0], 404)
        self.assertEqual(self.call("/api/connecting/find", {"key": "s"}), (200, {"job": "j1-x"}))
        self.assertEqual(self.call("/api/connecting/find", {"key": "z"})[0], 404)

    def test_finding_needs_a_working_source(self):
        self.start_server(airdc_status="unreachable", connecting=FakeConnecting())
        self.assertEqual(self.call("/api/connecting/find", {"key": "s"})[0], 409)

    def test_not_set_up(self):
        self.start_server()
        self.assertEqual(self.call("/api/connecting")[0], 503)


class TestNotificationRoutes(unittest.TestCase):
    start, call, tearDown = TestServer.start, TestServer.call, TestServer.tearDown

    def test_settings_keep_secrets_in(self):
        self.start(notifier=FakeNotifier)
        st, b = self.call("/api/settings/notifications")
        self.assertEqual((st, b["providers"]["discord"]["enabled"], b["providers"]["discord"]["webhook"]),
                         (200, False, {"set": False}))
        st, b = self.call("/api/settings/notifications", {"digest": True, "providers": {"discord": {
            "enabled": True, "webhook": "https://discord.com/api/webhooks/1/SECRETHOOK", "events": ["filed"]}}})
        self.assertEqual((st, b["digest"], b["providers"]["discord"]["webhook"]), (200, True, {"set": True}))
        self.assertNotIn("SECRETHOOK", "".join(self.bodies))
        self.assertEqual(self.cat.settings_get("notifications", {})["providers"]["discord"]["webhook"],
                         "https://discord.com/api/webhooks/1/SECRETHOOK")
        st, b = self.call("/api/settings/notifications", {"providers": {"email": {"port": "abc"}}})
        self.assertEqual((st, b["error"]), (400, "Email's port must be a number"))

    def test_send_test(self):
        self.start(notifier=FakeNotifier)
        self.assertEqual(self.call("/api/notifications/discord/test", {}), (200, {"ok": True}))
        st, b = self.call("/api/notifications/pushover/test", {})
        self.assertEqual((st, b["error"]), (400, "Pushover needs its app token and user key"))

    def test_not_set_up(self):
        self.start()
        self.assertEqual(self.call("/api/notifications/discord/test", {})[0], 503)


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


class FakeDetails:
    def status(self):
        return {"fetched": 10, "total": 40, "enabled": True, "comicvine": True, "estimate_hours": 0.3}


class TestMetadataRoutes(TestServer):
    def test_status_and_switch(self):
        self.start(details=FakeDetails())
        self.assertEqual(self.call("/api/metadata")[1]["fetched"], 10)
        self.assertTrue(self.call("/api/settings")[1]["fetch_details"])
        self.assertEqual(self.call("/api/settings", {"fetch_details": False}), (200, {"fetch_details": False}))
        self.assertFalse(self.call("/api/settings")[1]["fetch_details"])
        self.assertEqual(self.call("/api/settings", {"fetch_details": "no"})[0], 400)

    def test_issue_details(self):
        queued = []
        d = FakeDetails()
        d.queue = lambda ids, priority="explore": queued.append((ids, priority)) or len(ids)
        self.start(details=d)
        st, b = self.call("/api/issue/a2/details")
        self.assertEqual((st, b["fetched"]), (200, False))
        self.cat.cache_cv_issue("a2", {"name": "Part Two", "description": "<p>A &amp; B</p>",
                                       "person_credits": [{"id": 1, "name": "W", "role": "writer"}]}, 1.0)
        st, b = self.call("/api/issue/a2/details")
        self.assertEqual((st, b["fetched"], b["title"], b["summary"], b["credits"][0]["role"]),
                         (200, True, "Part Two", ["A & B"], "Writer"))
        self.assertEqual(self.call("/api/issue/a2/details/fetch", {}), (200, {"queued": 1}))
        self.assertEqual(queued, [(["a2"], "filing")])
        self.assertEqual(self.call("/api/issue/..%2Fx/details")[0], 404)

    def test_issue_details_without_comicvine(self):
        self.start()
        self.assertEqual(self.call("/api/issue/a2/details")[1]["fetched"], False)
        self.assertEqual(self.call("/api/issue/a2/details/fetch", {})[0], 503)

    def test_removed_settings_are_gone(self):
        self.start()
        b = self.call("/api/settings")[1]
        for k in ("convert_cbr", "write_comicinfo", "originals_keep_days"):
            self.assertNotIn(k, b)
        self.assertEqual(self.call("/api/tools")[0], 404)


XKEY = "0123456789abcdef0123456789abcdef01234567"


class FakeExploreCV:
    """ComicVine as Explore sees it: a key, canned answers, and error text that would carry the key if unredacted."""
    api_key = XKEY
    per_hour = 200

    def __init__(self):
        self.fail, self.results = None, []
        self.detail = {"name": "Alan Moore", "site_url": None, "image_url": None, "issue_count": 4,
                       "issue_ids": ["a1", "a2", "a3", "9001"], "arcs": [], "first_issue_id": None,
                       "date_last_updated": "2026-01-01 00:00:00"}

    def _redact(self, text):
        return text.replace(XKEY, "***")

    def budgets(self):
        return {"buckets": {}, "paused_until": None, "resume": None, "backoff_step": 0}

    def entity(self, kind, entity_id, priority="user"):
        if self.fail is not None:
            raise self.fail
        return dict(self.detail, kind=kind, entity_id=str(entity_id))

    def issues_by_ids(self, ids, priority="user"):
        return [{"issue_id": i, "volume_id": "9", "volume_name": "Vol " + i, "number": "1", "int_number": 1000,
                 "cover_date": "1990-01-01", "name": None} for i in ids]

    def search_entities(self, query, priority="user"):
        if self.fail is not None:
            raise self.fail
        return list(self.results)

    def search_arcs(self, query, priority="user"):
        if self.fail is not None:
            raise self.fail
        return [{"kind": "arc", "entity_id": "40761", "name": '"Batman" Knightfall', "issue_count": None,
                 "image_url": None, "deck": None}]

    def story_arc(self, arc_id, priority="user"):
        return {"arc_id": str(arc_id), "name": "Big Arc", "deck": None, "publisher": None, "issue_count": 2,
                "issue_ids": ["a2", "9002"]}


class FakeFetcher:
    def queue(self, issue_ids, priority="explore"):
        return len(issue_ids)


class TestExploreRoutes(unittest.TestCase):
    """Its own case on TestServer's start and call (not a subclass: that would run every TestServer test again)."""
    start_server, call, tearDown = TestServer.start, TestServer.call, TestServer.tearDown

    def start(self, key=True, details=None):
        self.cv = FakeExploreCV() if key else None

        def build(t):
            self.db = cvdb.CvStore(t.cat.path)
            jobs = explore_mod.Jobs(inline=True, sleep=lambda s: None)
            return explore_mod.Explore(t.cat, self.cv, self.db, FakeFetcher(), jobs)
        self.start_server(cv=self.cv, details=details, explore=build,
                          vpass=lambda t: volume_pass.VolumePass(t.cat, self.cv or FakeExploreCV(), self.db))

    def test_local_search(self):
        self.start()
        self.db.save_names([{"kind": "person", "entity_id": "40439", "name": "Alan Moore", "issue_count": 3},
                            {"kind": "team", "entity_id": "7", "name": "Moorish Guard", "issue_count": 1}], 1.0)
        st, b = self.call("/api/explore/search?q=moor&kind=person")
        self.assertEqual((st, [r["entity_id"] for r in b["results"]]), (200, ["40439"]))
        self.assertEqual(self.call("/api/explore/search?q=a&kind=person")[0], 400)
        self.assertEqual(self.call("/api/explore/search?q=moor&kind=volume")[0], 400)
        self.assertEqual(self.call("/api/explore/search?q=moor")[0], 400)

    def test_search_cv_needs_key_and_saves(self):
        self.start(key=False)
        self.assertEqual(self.call("/api/explore/search-cv", {"q": "moore"})[0], 503)
        self.tearDown()
        self.start()
        self.cv.results = [{"kind": "person", "entity_id": "40439", "name": "Alan Moore", "issue_count": 3,
                            "image_url": None}]
        st, b = self.call("/api/explore/search-cv", {"q": "moore"})
        self.assertEqual((st, [r["entity_id"] for r in b["results"]]), (200, ["40439"]))
        self.assertEqual(self.call("/api/explore/search?q=moore&kind=person")[1]["results"][0]["name"], "Alan Moore")
        self.assertEqual(self.call("/api/explore/search-cv", {"q": "m"})[0], 400)
        self.assertEqual(self.call("/api/explore/search-cv", ["moore"])[0], 400)

    def test_search_cv_by_kind(self):
        self.start()
        self.cv.results = [{"kind": "person", "entity_id": "40439", "name": "Alan Moore", "issue_count": None,
                            "image_url": None}]
        st, b = self.call("/api/explore/search-cv", {"q": "knightfall", "kind": "arc"})
        self.assertEqual((st, [(r["kind"], r["entity_id"], r["issue_count"]) for r in b["results"]]),
                         (200, [("arc", "40761", None)]))
        self.assertEqual(self.call("/api/explore/search?q=knight&kind=arc")[1]["results"][0]["entity_id"], "40761")
        st, b = self.call("/api/explore/search-cv", {"q": "moore", "kind": "person"})
        self.assertEqual((st, [r["entity_id"] for r in b["results"]]), (200, ["40439"]))
        self.assertEqual(self.call("/api/explore/search-cv", {"q": "moore", "kind": "volume"})[0], 400)
        self.assertEqual(self.call("/api/explore/search-cv", {"q": "moore", "kind": ["arc"]})[0], 400)

    def test_search_cv_errors(self):
        self.start()
        self.cv.fail = comicvine.ComicVineBusy("ComicVine is busy", resume_at=None)
        self.assertEqual(self.call("/api/explore/search-cv", {"q": "moore"})[0], 503)
        self.cv.fail = comicvine.ComicVineError("ComicVine said no")
        self.assertEqual(self.call("/api/explore/search-cv", {"q": "moore"})[0], 502)

    def test_entity_fetch_job_and_view(self):
        self.start()
        jid = self.call("/api/explore/entity/person/40439/fetch", {})[1]["job"]
        self.assertTrue(jid.startswith("x"))
        self.assertEqual(self.call("/api/jobs/" + jid)[1]["state"], "done")
        v = self.call("/api/explore/entity/person/40439")[1]
        self.assertEqual(set(v["groups"]), {"have", "wanted", "skipped", "missing"})
        self.assertEqual([len(v["groups"][k]) for k in ("have", "wanted", "skipped", "missing")], [1, 1, 1, 1])
        jid = self.call("/api/explore/entity/person/40439/stubs", {})[1]["job"]
        self.assertEqual(self.call("/api/jobs/" + jid)[1]["result"], {"fetched": 1})
        self.assertEqual(self.call("/api/explore/entity/person/40439")[1]["groups"]["missing"][0]["stub"]
                         ["volume_name"], "Vol 9001")

    def test_fetch_needs_key(self):
        self.start(key=False)
        self.assertEqual(self.call("/api/explore/entity/person/40439/fetch", {})[0], 503)
        self.assertEqual(self.call("/api/explore/entity/person/40439/stubs", {})[0], 503)
        self.assertEqual(self.call("/api/explore/arc/55/fetch", {})[0], 503)

    def test_entity_unknown_and_bad_kind(self):
        self.start()
        self.assertEqual(self.call("/api/explore/entity/person/999")[0], 404)
        self.assertEqual(self.call("/api/explore/entity/volume/1")[0], 400)
        self.assertEqual(self.call("/api/explore/entity/person/abc")[0], 400)
        self.assertEqual(self.call("/api/explore/entity/person/1234567890123")[0], 400)
        self.assertEqual(self.call("/api/explore/entity/person/abc/fetch", {})[0], 400)
        self.assertEqual(self.call("/api/explore/entity/volume/1/stubs", {})[0], 400)
        self.assertEqual(self.call("/api/explore/arc/abc")[0], 400)
        self.assertEqual(self.call("/api/explore/arc/999")[0], 404)

    def test_arc_and_firsts(self):
        self.start()
        jid = self.call("/api/explore/arc/55/fetch", {})[1]["job"]
        self.assertEqual(self.call("/api/jobs/" + jid)[1]["result"], {"members": 2})
        v = self.call("/api/explore/arc/55")[1]
        self.assertEqual([(m["issue_id"], m["group"]) for m in v["members"]], [("a2", "wanted"), ("9002", "missing")])
        self.assertEqual(self.call("/api/explore/entity/arc/55")[0], 400)  # arcs have their own view and fetch routes
        self.assertEqual(self.call("/api/explore/entity/arc/55/fetch", {})[0], 400)
        self.assertEqual(self.call("/api/explore/entity/arc/abc/stubs", {})[0], 400)
        self.assertEqual(self.call("/api/explore/entity/volume/55/stubs", {})[0], 400)
        jid = self.call("/api/explore/entity/arc/55/stubs", {})[1]["job"]
        self.assertEqual(self.call("/api/jobs/" + jid)[1]["result"], {"fetched": 1})
        self.assertEqual(self.call("/api/explore/arc/55")[1]["members"][1]["series"], "Vol 9002")
        self.assertEqual(self.call("/api/explore/firsts")[1], {"firsts": []})
        self.assertEqual(self.call("/api/explore/firsts?kind=person")[1], {"firsts": []})

    def test_reading_orders_from_elsewhere(self):
        import metron
        from reading_lists import ReadingLists
        token = [""]

        class Client:
            token_fn = staticmethod(lambda: token[0])

            def lists(self, name):
                if name == "busy":
                    raise metron.MetronError("Metron didn't answer")
                return [{"id": 5, "name": name}]

            def reading_list(self, lid):
                return dict(name="Event", source={"by": "Metron", "url": None, "from": None, "from_url": None}, items=[
                    dict(issue_id="a2", series="Alpha", number="2", year=None, volume_id=None, role="core", date=None),
                    dict(issue_id="9002", series="Beta", number="1", year=None, volume_id=None, role=None, date=None)])

        class Covers:
            client = Client()
        self.start_server(cv=FakeExploreCV(), editing=True, metron_covers=lambda t: Covers(), explore=lambda t: explore_mod.Explore(
            t.cat, FakeExploreCV(), cvdb.CvStore(t.cat.path), FakeFetcher(), explore_mod.Jobs(inline=True)),
            lists=lambda t: ReadingLists(t.cat.path, cvdb.CvStore(t.cat.path)))
        self.assertEqual(self.call("/api/lists/metron?name=x")[0], 503)  # no token yet
        self.assertEqual(self.call("/api/lists/metron", {"id": 5})[0], 503)
        token[0] = "t"
        self.assertEqual(self.call("/api/lists/metron?name=event")[1], {"results": [{"id": 5, "name": "event"}]})
        self.assertEqual(self.call("/api/lists/metron?name=x")[0], 400)
        self.assertEqual(self.call("/api/lists/metron?name=busy"), (502, {"error": "Metron didn't answer"}))
        self.assertEqual(self.call("/api/lists/metron", {"id": "5"})[0], 400)
        got = self.call("/api/jobs/" + self.call("/api/lists/metron", {"id": 5})[1]["job"])[1]["result"]
        self.assertEqual((got["count"], got["here"]), (2, 1))
        items = self.call("/api/lists/%d" % got["list_id"])[1]["items"]
        self.assertEqual([(i["issue_id"], i["role"], i["group"]) for i in items], [("a2", "core", "wanted"), ("9002", None, "missing")])
        st, b = self.call("/api/lists/cbl", {"text": '<ReadingList><Name>Mine</Name><Books><Book Series="Q" Number="1"/></Books></ReadingList>'})
        self.assertEqual((st, b["count"], b["here"]), (200, 1, 0))
        self.assertEqual(self.call("/api/lists/cbl", {"text": "nope"})[0], 400)
        self.assertEqual(self.call("/api/lists/cbl", {})[0], 400)
        self.assertIn("job", self.call("/api/lists/%d/want" % got["list_id"], {})[1])
        self.assertEqual(self.call("/api/lists/999/want", {})[0], 404)

    def test_reading_list_routes(self):
        from reading_lists import ReadingLists
        self.start_server(cv=FakeExploreCV(), editing=True, explore=lambda t: explore_mod.Explore(
            t.cat, FakeExploreCV(), cvdb.CvStore(t.cat.path), FakeFetcher(), explore_mod.Jobs(inline=True)),
            lists=lambda t: ReadingLists(t.cat.path, cvdb.CvStore(t.cat.path)))
        st, b = self.call("/api/lists", {"name": " Mine "})
        self.assertEqual(st, 200)
        lid = b["list_id"]
        self.assertEqual(self.call("/api/lists/%d/items" % lid, {"issue_ids": ["a2"]}), (200, {"added": 1}))
        self.assertEqual([(l["name"], l["count"]) for l in self.call("/api/lists")[1]["lists"]], [("Mine", 1)])
        v = self.call("/api/lists/%d" % lid)[1]
        self.assertEqual([(i["issue_id"], i["group"]) for i in v["items"]], [("a2", "wanted")])
        self.assertEqual(self.call("/api/lists/holding/a2")[1], {"lists": [{"list_id": lid, "name": "Mine"}]})
        named = next(x for x in self.call("/api/lists/names")[1]["lists"] if x["list_id"] == lid)
        self.assertEqual(named["name"], "Mine")
        self.assertNotIn("count", named)  # the + List menu doesn't wait for every list to be counted
        rules = {"rules": [{"f": "have", "v": "wanted"}]}
        self.assertEqual(self.call("/api/lists/look", {"smart": {"rules": []}})[0], 400)
        n = self.call("/api/lists/look", {"smart": rules})[1]["count"]
        sid = self.call("/api/lists", {"name": "By rule", "smart": rules})[1]["list_id"]
        self.assertEqual((n > 0, len(self.call("/api/lists/%d" % sid)[1]["items"])), (True, n))
        self.assertEqual(self.call("/api/lists/%d/rules" % sid, {"smart": {"rules": [{"f": "read", "v": "read"}]}}), (200, {"ok": True}))
        self.assertEqual(self.call("/api/lists/%d/rules" % lid, {"smart": rules})[0], 409)
        self.assertEqual(self.call("/api/lists/%d/delete" % sid, {})[0], 200)
        self.assertEqual(self.call("/api/lists/%d" % lid, {"name": "Ours"})[1]["list"]["name"], "Ours")
        self.assertEqual(self.call("/api/lists", {"name": ""}), (400, {"error": "Give the list a name"}))
        self.assertEqual(self.call("/api/lists", {"franchise_id": "star-trek"})[0], 404)
        self.cat.sync_franchises(franchises.load())
        st, b = self.call("/api/lists", {"franchise_id": "star-trek"})
        self.assertEqual(self.call("/api/lists", {"franchise_id": "star-trek"}), (200, b))
        self.assertEqual(self.call("/api/lists/%d" % b["list_id"])[1]["list"]["name"], "Star Trek")
        self.assertEqual(self.call("/api/lists/%d/delete" % b["list_id"], {})[0], 200)
        self.assertEqual(self.call("/api/lists/999")[0], 404)
        self.assertEqual(self.call("/api/lists/%d/move" % lid, {"issue_id": "a2", "to": "x"})[0], 400)
        self.assertEqual(self.call("/api/lists/%d/remove" % lid, {"issue_id": "a2"})[0], 200)
        self.assertEqual(self.call("/api/lists/%d/delete" % lid, {})[0], 200)
        self.assertEqual(self.call("/api/lists")[1], {"lists": []})
        # a story arc: kept as a list, and Want missing
        self.call("/api/explore/arc/55/fetch", {})
        lid = self.call("/api/explore/arc/55/keep", {})[1]["list_id"]
        self.assertEqual([i["issue_id"] for i in self.call("/api/lists/%d" % lid)[1]["items"]], ["a2", "9002"])
        jid = self.call("/api/explore/arc/55/want", {})[1]["job"]
        self.assertEqual(self.call("/api/jobs/" + jid)[1]["result"],
                         {"wanted": 0, "added": [], "no_details": 1, "failed": []})
        self.assertEqual(self.call("/api/explore/arc/abc/keep", {})[0], 400)

    def test_series_strip_route(self):
        self.start()
        out = self.call("/api/explore/series/A")[1]
        self.assertEqual(set(out), {"people", "characters", "teams", "arcs", "firsts", "fetched", "details", "about"})
        self.assertEqual(self.call("/api/explore/series/abc/fetch", {})[0], 400)

    def test_firsts_fill_route(self):
        self.start()
        self.assertEqual(self.call("/api/explore/firsts/fill")[0], 404)
        jid = self.call("/api/explore/firsts/fill", {})[1]["job"]
        self.assertEqual(self.call("/api/jobs/" + jid)[1]["result"], {"checked": 0, "found": 0})
        self.assertEqual(self.call("/api/explore/status")[1]["firsts"], {"todo": 0})

    def test_firsts_fill_needs_key(self):
        self.start(key=False)
        self.assertEqual(self.call("/api/explore/series/123/fetch", {})[0], 503)
        self.assertEqual(self.call("/api/explore/firsts/fill", {})[0], 503)

    def test_status_and_volume_pass_switch(self):
        self.start(details=FakeDetails())
        self.assertEqual(self.call("/api/explore/volume-pass", {"run": True})[1]["running"], True)
        self.assertEqual(self.call("/api/explore/volume-pass", {"run": False})[1]["running"], False)
        self.assertEqual(self.call("/api/explore/volume-pass", {"run": "yes"})[0], 400)
        self.assertEqual(self.call("/api/explore/volume-pass", [True])[0], 400)
        st = self.call("/api/explore/status")[1]
        self.assertEqual(set(st), {"budgets", "volume_pass", "details", "firsts"})
        self.assertEqual(st["details"]["fetched"], 10)
        self.assertIsNotNone(st["budgets"])

    def test_status_without_key_or_pass(self):
        self.start(key=False)
        st = self.call("/api/explore/status")[1]
        self.assertIsNone(st["budgets"])
        self.assertIsNone(st["details"])

    def test_not_set_up(self):
        TestServer.start(self)
        for path in ("/api/explore/status", "/api/explore/firsts", "/api/explore/search?q=ab&kind=person"):
            self.assertEqual(self.call(path)[0], 503)
        self.assertEqual(self.call("/api/explore/volume-pass", {"run": True})[0], 503)

    def test_key_never_in_answers(self):
        self.start()
        self.cv.fail = comicvine.ComicVineError("rejected key=%s" % XKEY)
        self.call("/api/explore/search-cv", {"q": "moore"})
        jid = self.call("/api/explore/entity/person/40439/fetch", {})[1]["job"]
        job = self.call("/api/jobs/" + jid)[1]
        self.assertEqual(job["state"], "failed")
        self.assertIn("***", job["message"])
        self.call("/api/explore/entity/person/40439")
        self.call("/api/explore/status")
        self.assertTrue(self.bodies)
        for raw in self.bodies:
            self.assertNotIn(XKEY, raw)

    def test_search_jobs_unaffected(self):
        self.start()
        self.assertEqual(self.call("/api/jobs/j1")[1]["state"], "done")
        self.assertEqual(self.call("/api/jobs/j999")[0], 404)
        self.assertEqual(self.call("/api/jobs/x999-zzz")[0], 404)
        st, b = self.call("/api/jobs/x999-zzz")
        self.assertEqual(b["error"], "No such job")

    def test_jobs_without_explore_still_go_to_search(self):
        TestServer.start(self)
        self.assertEqual(self.call("/api/jobs/j1")[1]["state"], "done")
        self.assertEqual(self.call("/api/jobs/x1-abc")[0], 404)


class TestExploreRoutesNoKey(unittest.TestCase):
    """Explore with no ComicVine client at all (the dev server without a key): fetches say so plainly, stored data reads."""
    start_server, call, tearDown = TestServer.start, TestServer.call, TestServer.tearDown

    def start(self):
        def build(t):
            self.db = cvdb.CvStore(t.cat.path)
            return explore_mod.Explore(t.cat, None, self.db, FakeFetcher(), explore_mod.Jobs(inline=True, sleep=lambda s: None))
        self.start_server(cv=None, explore=build, vpass=lambda t: volume_pass.VolumePass(t.cat, None, self.db))

    def test_build_explore_wires_routes(self):
        built = []

        def build(t):
            exp, vp = server.build_explore(t.cat, None, None, t.cat.path)
            built.append(vp)
            self.db = exp.cvdb
            return exp
        self.start_server(cv=None, explore=build, vpass=lambda t: built[0])
        self.assertFalse(built[0].running())
        st, b = self.call("/api/explore/status")
        self.assertEqual((st, b["volume_pass"]["running"]), (200, False))
        self.assertEqual(self.call("/api/explore/arc/55/fetch", {})[0], 503)
        self.assertEqual(self.call("/api/explore/search?q=ab&kind=person")[1], {"results": []})

    def test_fetch_answers_the_plain_no_key_error(self):
        self.start()
        for path, body in (("/api/explore/entity/person/40439/fetch", {}), ("/api/explore/arc/55/fetch", {}),
                           ("/api/explore/search-cv", {"q": "moore"})):
            st, b = self.call(path, body)
            self.assertEqual(st, 503, path)
            self.assertIn("needs a ComicVine key", b["error"])

    def test_stored_entity_still_reads(self):
        self.start()
        self.db.save_entity({"kind": "person", "entity_id": "40439", "name": "Alan Moore", "site_url": None,
                             "image_url": None, "issue_count": 1, "issue_ids": ["a1"], "arcs": [],
                             "first_issue_id": None, "date_last_updated": None}, 1.0)
        st, b = self.call("/api/explore/entity/person/40439")
        self.assertEqual((st, b["entity"]["name"]), (200, "Alan Moore"))
        self.assertEqual(self.call("/api/explore/entity/person/999")[0], 404)

    def test_status_and_volume_pass_without_a_key(self):
        self.start()
        st, b = self.call("/api/explore/status")
        self.assertEqual(st, 200)
        self.assertIsNone(b["budgets"])
        self.assertFalse(b["volume_pass"]["running"])
        st, b = self.call("/api/explore/volume-pass", {"run": True})  # can't be switched on with nothing to ask
        self.assertEqual(st, 503)
        self.assertIn("needs a ComicVine key", b["error"])
        self.assertFalse(self.call("/api/explore/status")[1]["volume_pass"]["running"])
        self.assertEqual(self.call("/api/explore/volume-pass", {"run": False})[0], 200)


class TestVariantCollectRoutes(unittest.TestCase):
    start, call, tearDown = TestServer.start, TestServer.call, TestServer.tearDown

    def test_preview_and_apply(self):
        from unittest import mock
        lib, f = FakeLibrary(), FakeFiler()
        self.start(library=lib, filer=f, journal=FakeJournal())
        self.cat.settings_set("variant_sources", [P("q:\\Comics"), P(r"Q:\Media\mylar_complete")])
        found = dict(matched=[dict(key="k1", path=P("q:\\x\\a.cbz")), dict(key="k2", path=P("q:\\x\\b.cbz"))],
                     unmatched=[dict(path=P("q:\\x\\c.cbz"), reason="no series called C")])
        with mock.patch("variant_collect.find", return_value=found) as find:
            st, b = self.call("/api/variants/collect")
            self.assertEqual((st, b), (200, found))
            folders, cat, l = find.call_args[0]
            self.assertIn(P("q:\\Comics"), folders)
            self.assertIn(P(r"Q:\Media\mylar_complete"), folders)
            self.assertIs(l, lib)
            st, b = self.call("/api/variants/collect", {"keys": ["k2"]})
        self.assertEqual((st, b["moved"], b["batch"]), (200, 1, "b4"))
        self.assertEqual(f.calls[-1], ("collect", [found["matched"][1]]))
        self.assertEqual(lib.woken, 1)
        with mock.patch("variant_collect.find", return_value=found):
            st, b = self.call("/api/variants/collect", {"keys": ["k1", "gone"]})
        self.assertEqual(b["skipped"], [dict(path="gone", reason="no longer there")])
        for bad in ({"keys": "k1"}, {"keys": [1]}, {}):
            self.assertEqual(self.call("/api/variants/collect", bad)[0], 400, bad)

    def test_needs_filer(self):
        self.start(library=FakeLibrary())
        self.assertEqual(self.call("/api/variants/collect")[0], 503)

    def test_variant_sources_setting(self):
        self.start(library=FakeLibrary())
        got = self.call("/api/settings")[1]["variant_sources"]
        self.assertEqual(got, [P("q:\\Comics")] + ([r"Q:\Media\mylar_complete"] if os.name == "nt" else []))  # Q:\Comics is the library root, once
        new = [P(r"D:\Comics\Loose"), P(r"Q:\Media\mylar_complete")]
        self.assertEqual(self.call("/api/settings", {"variant_sources": new}), (200, {"variant_sources": new}))
        self.assertEqual(self.call("/api/settings")[1]["variant_sources"], new)
        for bad in ([""], ["relative\\x"], P("Q:\\x"), [P(r"Q:\x")] * 21, [5]):
            self.assertEqual(self.call("/api/settings", {"variant_sources": bad})[0], 400, bad)
        self.assertEqual(self.call("/api/settings")[1]["variant_sources"], new)


class FakeReleases:
    def __init__(self, stale=False):
        self.views, self.fetches, self.is_stale, self.busy = [], [], stale, False

    def view(self, mon):
        self.views.append(mon)
        return {"week": mon, "fetching": bool(self.fetches)}

    def stale(self, mon):
        return self.is_stale

    def start_fetch(self, mon, priority):
        if self.busy:
            return False
        self.fetches.append((mon, priority))
        return True


class TestReleasesRoutes(unittest.TestCase):
    start_server, call, tearDown = TestServer.start, TestServer.call, TestServer.tearDown

    def start(self, key=True, stale=False):
        self.rel = FakeReleases(stale)
        self.start_server(cv=FakeExploreCV() if key else None, releases=lambda t: self.rel)

    def test_default_and_given_week(self):
        import releases as releases_mod
        self.start()
        st, b = self.call("/api/releases")
        self.assertEqual((st, b["week"]), (200, releases_mod.week_of(datetime.date.today().isoformat())))
        st, b = self.call("/api/releases?week=2026-12-25")
        self.assertEqual((st, b["week"]), (200, "2026-12-21"))
        self.assertEqual(self.rel.fetches, [])
        st, b = self.call("/api/releases?week=last-tuesday")
        self.assertEqual((st, b["error"]), (400, "week must be a date like 2026-12-21"))

    def test_coming_up(self):
        self.start(stale=True)
        self.rel.coming = lambda: {"today": "2026-12-29", "this_week": "2026-12-28", "items": []}
        self.assertEqual(self.call("/api/releases/coming"), (200, self.rel.coming()))
        self.assertEqual(self.rel.fetches, [])  # it only uses what's here
        self.assertEqual(self.call("/api/releases/coming", {})[0], 404)

    def test_stale_week_fetches_first(self):
        self.start(stale=True)
        st, b = self.call("/api/releases?week=2026-12-21")
        self.assertEqual((st, b["fetching"], self.rel.fetches), (200, True, [("2026-12-21", "releases")]))

    def test_stale_without_key_does_not_fetch(self):
        self.start(key=False, stale=True)
        self.assertEqual(self.call("/api/releases?week=2026-12-21")[0], 200)
        self.assertEqual(self.rel.fetches, [])

    def test_refresh(self):
        self.start()
        st, b = self.call("/api/releases/refresh?week=2026-12-23", {})
        self.assertEqual((st, b, self.rel.fetches), (200, {"started": True}, [("2026-12-21", "user")]))
        self.rel.busy = True
        self.assertEqual(self.call("/api/releases/refresh?week=2026-12-23", {})[1], {"started": False})
        self.tearDown()
        self.start(key=False)
        st, b = self.call("/api/releases/refresh?week=2026-12-23", {})
        self.assertEqual((st, b["error"]), (409, "Add a ComicVine key in Settings first"))

    def test_not_set_up(self):
        TestServer.start(self)
        self.assertEqual(self.call("/api/releases")[0], 503)

    def test_second_source_setting(self):
        self.start()
        self.assertIs(self.call("/api/settings")[1]["releases_talkhard"], False)
        self.assertEqual(self.call("/api/settings", {"releases_talkhard": True})[1]["releases_talkhard"], True)
        self.assertIs(self.call("/api/settings")[1]["releases_talkhard"], True)
        self.assertEqual(self.call("/api/settings", {"releases_talkhard": "yes"})[0], 400)

    def test_hidden_publishers_setting(self):
        self.start()
        self.assertEqual(self.call("/api/settings")[1]["releases_hidden_publishers"], [])
        st, b = self.call("/api/settings", {"releases_hidden_publishers": [" Image ", "image", "Boom! Studios"]})
        self.assertEqual((st, b["releases_hidden_publishers"]), (200, ["Image", "Boom! Studios"]))
        self.assertEqual(self.call("/api/settings")[1]["releases_hidden_publishers"], ["Image", "Boom! Studios"])
        self.assertEqual(self.call("/api/settings", {"releases_hidden_publishers": "Image"})[0], 400)
        self.assertEqual(self.call("/api/settings", {"releases_hidden_publishers": [""]})[0], 400)
        self.assertEqual(self.call("/api/settings", {"releases_hidden_publishers": ["x" * 81]})[0], 400)


class FakeRemover:
    def __init__(self):
        self.calls = []

    def preview(self, cid):
        if cid == "Z":
            raise KeyError(cid)
        return {"comic_id": cid, "name": "Series A", "files": 3, "bytes": 3000, "kept": [], "busy": False}

    def remove(self, cid, delete_files):
        import remover
        if cid == "busy":
            raise remover.RemoveRefused("A download for this series hasn't been filed yet")
        if cid == "Z":
            raise KeyError(cid)
        self.calls.append((cid, delete_files))
        return {"removed": True, "recycled": 3 if delete_files else 0, "problems": [], "kept": []}


class TestRemoveRoutes(unittest.TestCase):
    start_server, call, tearDown = TestServer.start, TestServer.call, TestServer.tearDown

    def setUp(self):
        self.rm = FakeRemover()
        self.start_server(remover=lambda t: self.rm)

    def test_preview(self):
        st, b = self.call("/api/series/A/remove")
        self.assertEqual((st, b["files"]), (200, 3))
        self.assertEqual(self.call("/api/series/Z/remove")[0], 404)

    def test_remove(self):
        st, b = self.call("/api/series/A/remove", {"delete_files": True})
        self.assertEqual((st, b["recycled"], self.rm.calls), (200, 3, [("A", True)]))
        self.call("/api/series/A/remove", {})
        self.assertEqual(self.rm.calls[-1], ("A", False))  # files stay unless asked
        st, b = self.call("/api/series/busy/remove", {"delete_files": True})
        self.assertEqual((st, b["error"]), (409, "A download for this series hasn't been filed yet"))
        self.assertEqual(self.call("/api/series/Z/remove", {})[0], 404)


class FakeSwapper:
    def __init__(self):
        self.calls = []

    def plan(self, cid):
        if cid == "Z":
            raise KeyError(cid)
        return {"way": "trades", "busy": False, "books": [], "kept": []}

    def ready(self):
        return [{"comic_id": "A", "name": "Saga", "way": "trades"}]

    def run(self, cid, keys):
        import swap
        if keys == ["old"]:
            raise swap.SwapRefused("Something has changed since; look at the list again")
        self.calls.append((cid, keys))
        return {"recycled": len(keys), "bytes": 5, "problems": []}


class TestSwapRoutes(unittest.TestCase):
    start_server, call, tearDown = TestServer.start, TestServer.call, TestServer.tearDown

    def test_replace(self):
        sw = FakeSwapper()
        self.start_server(swapper=sw)
        self.assertEqual(self.call("/api/series/A/swap")[1]["way"], "trades")
        self.assertEqual(self.call("/api/series/Z/swap")[0], 404)
        self.assertEqual(self.call("/api/series/A/swap", {"keys": ["k1", "k2"]})[1]["recycled"], 2)
        self.assertEqual(self.call("/api/series/A/swap", {"keys": ["old"]})[0], 409)
        for bad in ({}, {"keys": "k1"}, {"keys": [1]}):
            self.assertEqual(self.call("/api/series/A/swap", bad)[0], 400)
        self.assertEqual(sw.calls, [("A", ["k1", "k2"])])

    def test_get_what_its_waiting_for(self):
        import swap

        class Getter:
            calls = []

            def get(self, cid, book, picked):
                if cid == "Z":
                    raise KeyError(cid)
                if book == 9:
                    raise swap.SwapRefused("Something has changed since")
                self.calls.append((cid, book, picked))
                return {"searching": [], "added": [], "choose": [], "problems": []}
        g = Getter()
        self.start_server(swapper=FakeSwapper(), swap_getter=g)
        self.assertEqual(self.call("/api/series/A/swap/get", {"book": 5, "picked": {"book": "77"}})[0], 200)
        self.assertEqual(self.call("/api/series/A/swap/get", {"book": 5})[0], 200)
        self.assertEqual(g.calls, [("A", 5, {"book": "77"}), ("A", 5, {})])
        self.assertEqual(self.call("/api/series/Z/swap/get", {"book": 5})[0], 404)
        self.assertEqual(self.call("/api/series/A/swap/get", {"book": 9})[0], 409)
        for bad in ({}, {"book": "5"}, {"book": True}, {"book": 5, "picked": []}, {"book": 5, "picked": {"book": "x/1"}}):
            self.assertEqual(self.call("/api/series/A/swap/get", bad)[0], 400, bad)
        self.assertEqual(self.call("/api/dashboard/waiting")[1]["swaps"], [{"comic_id": "A", "name": "Saga", "way": "trades"}])

    def test_not_set_up(self):
        self.start_server()
        self.assertEqual(self.call("/api/series/A/swap")[0], 503)
        self.assertEqual(self.call("/api/series/A/swap/get", {"book": 5})[0], 503)


class TestNetworkNames(unittest.TestCase):
    def test_this_machines_names(self):
        import socket
        names = server.network_names()
        self.assertIn(socket.gethostname().lower(), names)
        self.assertTrue(all(n == n.lower() for n in names))
        self.assertNotIn("0.0.0.0", names)


class TestOwnCoverRoute(unittest.TestCase):
    start, call, tearDown = TestServer.start, TestServer.call, TestServer.tearDown

    def open(self):
        self.start(covers=True)
        c = sqlite3.connect(self.cat.path)
        with c:
            c.execute("update issues set cover_url = 'https://cv/x.jpg'")
            c.executemany("insert into files (key, path, size, mtime, height, comic_id, issue_id, annual, kind, seen_at) "
                          "values (?, ?, 9, 1, 3000, 'A', ?, 0, 'digital', 1.0)", [("k1", "q:/1.cbz", "a1"), ("k2", "q:/2.cbz", "a2")])
        c.close()
        self.forgot = []
        self.covers.own = lambda f: self.covers.path if f["key"] == "k1" else None
        self.covers.forget = lambda *a: self.forgot.append(a)

    def set(self, own, *iids):
        return self.call("/api/series/A/issues/cover", {"issues": [{"issue_id": i, "annual": False} for i in iids], "own": own})

    def own(self):
        return {i["issue_id"]: i["own_cover"] for i in self.call("/api/series/A/gallery")[1]["issues"] if not i["annual"]}

    def test_on_and_off(self):
        self.open()
        self.assertEqual(self.set(True, "a1"), (200, {"changed": 1, "failed": []}))
        self.assertEqual((self.own()["a1"], self.own()["a2"]), (9, 0))
        self.assertEqual(self.forgot, [("A", "a1", 0)])
        self.assertEqual(self.set(False, "a1"), (200, {"changed": 1, "failed": []}))
        self.assertEqual(self.own()["a1"], 0)

    def test_one_that_cant_be_read_stays_as_it_was(self):
        self.open()
        self.assertEqual(self.set(True, "a1", "a2"), (200, {"changed": 1, "failed": ["a2"]}))
        self.assertEqual((self.own()["a1"], self.own()["a2"]), (9, 0))

    def test_bad_bodies(self):
        self.open()
        for body in ({"own": True}, {"issues": [{"issue_id": "a1"}]}, {"issues": [{"issue_id": "a1"}], "own": "yes"}):
            self.assertEqual(self.call("/api/series/A/issues/cover", body)[0], 400, body)


class TestAutoRoutes(unittest.TestCase):
    start_server, call, tearDown = TestServer.start, TestServer.call, TestServer.tearDown

    def test_the_log(self):
        self.start_server()
        self.assertEqual(self.call("/api/auto/log"), (200, {"sessions": [], "more": False}))
        for n in range(3):
            self.cat.record_auto_download(1000.0 * n + 1, "a2", "dc", "auto", dict(comic_id="A", series="Series A", number="2",
                                                                               annual=False), 1000.0 * n)
        self.cat.record_auto_download(2002.0, "z1", "dc", "auto", dict(comic_id="Z", series="Gone", number="1", annual=False), 2000.0)
        self.dl.items = lambda: [dict(issue_id="a2", state="queued"), dict(issue_id="aa1", state="failed")]
        st, b = self.call("/api/auto/log?limit=2")
        self.assertEqual((st, [s["at"] for s in b["sessions"]], b["more"]), (200, [2000.0, 1000.0], True))
        gone, a = b["sessions"][0]["series"]
        self.assertEqual((gone["series"], gone["here"], gone["wanted"], gone["coming"]), ("Gone", False, 0, 0))
        self.assertEqual((a["here"], a["wanted"], a["coming"]), (True, 2, 1))  # the annual is wanted too
        st, b = self.call("/api/auto/log?limit=2&before=1000")
        self.assertEqual(([s["at"] for s in b["sessions"]], b["more"]), ([0.0], False))
        self.assertEqual(self.call("/api/auto/log?before=x")[0], 400)

    def make_auto(self, t):
        import autosearch

        class Jobs:
            jobs, submitted = {}, []

            def submit(self, cid, series, issues, **kw):
                self.submitted.append((cid, [i["issue_id"] for i in issues], kw))
                self.jobs["j%d" % len(self.submitted)] = dict(state="queued")
                return "j%d" % len(self.submitted)
        t.jobs = Jobs()
        return autosearch.AutoSearch(t.cat, t.jobs, today=lambda: "2026-11-30", feed=t.feed)

    def test_503_without_it(self):
        self.start_server()
        self.assertEqual(self.call("/api/auto")[0], 503)

    def test_status_and_run_now(self):
        self.start_server(auto=self.make_auto)
        st, b = self.call("/api/auto")
        self.assertEqual((st, b["on"], b["last"]), (200, True, None))
        self.assertEqual([(p["series"], p["numbers"]) for p in b["preview"]],
                         [("Series A", ["2", "Annual 1"])])  # an annual goes with its series; aa2 is deleted
        st, b = self.call("/api/auto/run", {})
        self.assertEqual((st, b["last"]["searched"], b["busy"]), (200, 2, True))
        self.assertEqual(self.jobs.submitted[0][2], dict(auto=True, smart=True, scheduled=True))
        self.assertEqual(self.call("/api/auto/run", {})[0], 409)  # still going
