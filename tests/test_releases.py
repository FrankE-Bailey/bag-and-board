import os
import sqlite3
import tempfile
import threading
import unittest

import catalogue
import comicvine
import releases
import talkhard
from tests.fakes import make_fixture_db
from tests.fixture_catalogue import seed

MON, NEXT = "2026-12-21", "2026-12-28"


def wi(iid, vol, num="1", store="2026-12-23"):
    return {"issue_id": iid, "number": num, "name": None, "cover_date": "2027-02-01", "store_date": store,
            "cover_url": "https://cv/%s.jpg" % iid, "volume_id": vol, "volume_name": "Vol " + vol}


def vol(vid, publisher="Image", name="New Thing", issues=5, deck=None):
    return {"volume_id": vid, "name": name, "start_year": "2026", "publisher": publisher, "issues": issues,
            "cover_url": None, "deck": deck}


class FakeCV:
    api_key = "KEY"

    def __init__(self):
        self.weeks, self.vols, self.week_calls, self.vol_calls = {}, {}, [], []
        self.fail, self.gate = None, None

    def week_issues(self, mon, sun, priority="releases", max_pages=5):
        self.week_calls.append((mon, sun, priority))
        if self.gate is not None:
            self.gate.wait(5)
        if self.fail is not None:
            raise self.fail
        return self.weeks.get(mon, []), False

    def volumes_by_ids(self, ids, priority="releases"):
        self.vol_calls.append(list(ids))
        return [self.vols[i] for i in ids if i in self.vols]


class Feed:
    def __init__(self):
        self.lines = []

    def add(self, src, msg, detail=None, poll=False, level="info", event=None):
        self.lines.append(msg)


class ReleasesCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        mylar = os.path.join(self.tmp.name, "mylar.db")
        make_fixture_db(mylar)
        self.cat = catalogue.Catalogue(os.path.join(self.tmp.name, "app.db"))
        seed(self.cat, mylar)
        self.cv, self.feed = FakeCV(), Feed()
        self.now = [1000.0]
        self.r = releases.Releases(self.cat, self.cv, self.feed, True, clock=lambda: self.now[0],
                                   today=lambda: "2026-12-22")

    def tearDown(self):
        self.tmp.cleanup()

    def sql(self, q, *a):
        c = sqlite3.connect(self.cat.path)
        try:
            out = c.execute(q, a).fetchall()
            c.commit()
            return out
        finally:
            c.close()


class TestWeeks(unittest.TestCase):
    def test_week_of(self):
        self.assertEqual(releases.week_of("2026-12-25"), MON)
        self.assertEqual(releases.week_of(MON), MON)
        self.assertEqual(releases.week_of("2026-12-27"), MON)
        self.assertEqual(releases.week_end(NEXT), "2027-01-03")


class TestFetch(ReleasesCase):
    def test_fetch_saves_and_looks_up_only_new_volumes(self):
        self.cv.weeks[MON] = [wi("n1", "A", "50"), wi("x1", "900")]
        self.cv.vols["900"] = vol("900")
        self.r.fetch(MON)
        self.assertEqual(self.cv.vol_calls, [["900"]])
        self.assertEqual(self.cv.week_calls, [(MON, "2026-12-27", "releases")])
        self.assertEqual(len(self.cat.week_cached(MON)["issues"]), 2)
        self.r.fetch(MON)
        self.assertEqual(self.cv.vol_calls, [["900"]])  # cached: no second lookup

    def test_pull_list_adds_without_marking_refreshed(self):
        self.sql("update series set cv_refreshed_at = 100 where comic_id = 'A'")
        self.cv.weeks[MON] = [wi("n1", "A", "50")]
        self.r.fetch(MON)
        self.assertEqual(self.sql("select status from issues where issue_id = 'n1'"), [("Wanted",)])
        self.assertEqual(self.sql("select cv_refreshed_at from series where comic_id = 'A'"), [(100.0,)])
        self.assertEqual(self.feed.lines, ["Pull list: 1 new issue for Series A (2020)"])
        self.r.fetch(MON)
        self.assertEqual(len(self.feed.lines), 1)  # nothing new the second time

    def test_pull_list_paused_series_skipped(self):
        self.sql("update series set status = 'Paused' where comic_id = 'A'")
        self.cv.weeks[MON] = [wi("n1", "A", "50")]
        self.r.fetch(MON)
        self.assertEqual(self.sql("select status from issues where issue_id = 'n1'"), [("Skipped",)])

    def test_pull_list_adds_undated(self):
        self.cv.weeks[MON] = [wi("n2", "A", "51", store=None)]
        self.r.fetch(MON)
        self.assertEqual(self.sql("select count(*) from issues where issue_id = 'n2'"), [(1,)])


class TestView(ReleasesCase):
    def test_view_without_cache(self):
        self.sql("insert into issues (issue_id, comic_id, series_name, number, int_number, status, issue_date, "
                 "release_date, annual, deleted, source) values ('y1', 'A', 'Series A', '9', 9000, 'Wanted', "
                 "'2027-02-01', '2026-12-23', 0, 0, 'comicvine')")
        v = self.r.view(MON)
        self.assertEqual((v["week"], v["end"], v["this_week"], v["new"], v["fetched_at"], v["truncated"]),
                         (MON, "2026-12-27", MON, [], None, False))
        self.assertEqual([(g["publisher"], [i["issue_id"] for i in g["items"]]) for g in v["yours"]],
                         [("Pub A", ["y1"])])

    def test_new_groups_and_format(self):
        self.cv.weeks[MON] = [wi("x1", "900"), wi("x2", "901"), wi("x3", "902"), wi("n1", "A")]
        self.cv.vols.update({"900": vol("900", "Image"), "901": vol("901", "Boom! Studios", "Big Book",
                                                                    issues=1, deck="A hardcover collection")})
        self.r.fetch(MON)
        v = self.r.view(MON)
        self.assertEqual([g["publisher"] for g in v["new"]], ["Boom! Studios", "Image", "Unknown publisher"])
        boom = v["new"][0]["items"][0]
        self.assertEqual((boom["issue_id"], boom["volume"]["volume_id"], boom["volume"]["format"]), ("x2", "901", "hc"))
        self.assertNotIn("n1", [i["issue_id"] for g in v["new"] for i in g["items"]])  # in the catalogue
        self.assertIsNotNone(v["fetched_at"])

    def test_unknown_publisher_group(self):
        self.cv.weeks[MON] = [wi("x3", "902")]
        self.r.fetch(MON)
        self.assertEqual([g["publisher"] for g in self.r.view(MON)["new"]], ["Unknown publisher"])
        self.r.fetch(MON)
        self.assertEqual(self.cv.vol_calls, [["902"], ["902"]])  # asked again: an empty publisher isn't cached

    def test_hidden_publishers(self):
        self.sql("update series set publisher = 'Image' where comic_id = 'A'")
        self.sql("insert into issues (issue_id, comic_id, series_name, number, int_number, status, issue_date, "
                 "release_date, annual, deleted, source) values ('y1', 'A', 'Series A', '9', 9000, 'Wanted', "
                 "'2027-02-01', '2026-12-23', 0, 0, 'comicvine')")
        self.cv.weeks[MON] = [wi("x1", "900")]
        self.cv.vols["900"] = vol("900", "Image")
        self.r.fetch(MON)
        self.cat.settings_set("releases_hidden_publishers", ["image"])
        v = self.r.view(MON)
        self.assertEqual(v["new"], [])
        self.assertEqual(v["hidden"], ["image"])
        self.assertEqual([g["publisher"] for g in v["yours"]], ["Image"])

    def test_stale(self):
        self.assertTrue(self.r.stale(MON))
        self.r.fetch(MON)
        self.assertFalse(self.r.stale(MON))
        self.now[0] += 86401
        self.assertTrue(self.r.stale(MON))


class TestScheduling(ReleasesCase):
    def test_one_fetch_per_week(self):
        self.cv.gate = threading.Event()
        try:
            self.assertTrue(self.r.start_fetch(MON, "user"))
            self.assertFalse(self.r.start_fetch(MON, "user"))
            self.assertTrue(self.r.view(MON)["fetching"])
            self.assertTrue(self.r.start_fetch(NEXT, "user"))
        finally:
            self.cv.gate.set()
        for t in list(self.r._threads.values()):
            t.join(5)
        self.assertFalse(self.r.view(MON)["fetching"])

    def test_tick_daily_and_busy(self):
        self.r.tick()
        self.assertEqual(self.cv.week_calls, [])  # not within 10 minutes of starting
        self.now[0] += 600
        self.r.tick()
        self.assertEqual([c[0] for c in self.cv.week_calls], [MON, NEXT])
        self.now[0] += 3600
        self.r.tick()
        self.assertEqual(len(self.cv.week_calls), 2)
        self.now[0] += 86400
        self.cv.fail = comicvine.ComicVineBusy("budget")
        self.r.tick()
        self.assertEqual(self.feed.lines, [])
        self.now[0] += 86400
        self.cv.fail = comicvine.ComicVineError("ComicVine: boom")
        self.r.tick()
        self.assertEqual(self.feed.lines, ["Releases: ComicVine: boom"])
        self.now[0] += 86400
        self.r.tick()
        self.assertEqual(len(self.feed.lines), 1)  # the same error is said once


class TestReviewFixes(ReleasesCase):
    def test_tick_and_page_fetch_never_overlap(self):
        self.now[0] += 600
        self.cv.gate = threading.Event()
        t = threading.Thread(target=self.r.tick)
        t.start()
        try:
            for _ in range(100):
                if self.cv.week_calls:
                    break
                threading.Event().wait(0.02)
            self.assertTrue(self.r.fetching(MON))
            self.assertFalse(self.r.start_fetch(MON, "user"))
        finally:
            self.cv.gate.set()
            t.join(5)
        self.assertFalse(self.r.fetching(MON))

    def test_publisher_lookup_failure_still_adds_pull_list(self):
        self.cv.weeks[MON] = [wi("n1", "A", "50"), wi("x1", "900")]

        def boom(ids, priority="releases"):
            raise comicvine.ComicVineBusy("budget")
        self.cv.volumes_by_ids = boom
        self.r._run(MON, "releases")
        self.assertEqual(self.sql("select count(*) from issues where issue_id = 'n1'"), [(1,)])
        self.assertIsNone(self.cat.week_cached(MON))  # not marked fresh: fetched again later

    def test_busy_tick_retried_soon(self):
        self.now[0] += 600
        self.cv.fail = comicvine.ComicVineBusy("budget")
        self.r.tick()
        self.assertEqual(len(self.cv.week_calls), 1)
        self.cv.fail = None
        self.now[0] += releases.RETRY - 1
        self.r.tick()
        self.assertEqual(len(self.cv.week_calls), 1)
        self.now[0] += 1
        self.r.tick()
        self.assertEqual([c[0] for c in self.cv.week_calls[1:]], [MON, NEXT])

    def test_failure_shown_and_not_restarted_at_once(self):
        self.cv.fail = comicvine.ComicVineError("ComicVine: key rejected")
        self.r._run(MON, "releases")
        v = self.r.view(MON)
        self.assertEqual((v["error"], v["fetching"]), ("ComicVine: key rejected", False))
        self.assertFalse(self.r.stale(MON))  # the page doesn't start it again straight away
        self.now[0] += releases.FAIL_WAIT
        self.assertTrue(self.r.stale(MON))
        self.cv.fail = None
        self.r._run(MON, "releases")
        self.assertIsNone(self.r.view(MON)["error"])

    def test_pull_list_only_this_and_next_week(self):
        self.cv.weeks["2026-11-30"] = [wi("old", "A", "40", store="2026-12-02")]
        self.r.fetch("2026-11-30")
        self.assertEqual(self.sql("select count(*) from issues where issue_id = 'old'"), [(0,)])
        self.cv.weeks[NEXT] = [wi("nx", "A", "52", store="2026-12-30")]
        self.r.fetch(NEXT)
        self.assertEqual(self.sql("select count(*) from issues where issue_id = 'nx'"), [(1,)])


def early(vol, num="1", store="2026-12-23", name=None, publisher="Image Comics", iid=None, year="2026"):
    return {"issue_id": iid, "number": num, "store_date": store, "volume_id": vol, "volume_name": name or "Vol %s" % vol,
            "start_year": year, "publisher": publisher}


class FakeTalkHard:
    def __init__(self):
        self.weeks, self.calls, self.fail = {}, [], None

    def week(self, mon):
        self.calls.append(mon)
        if self.fail is not None:
            raise self.fail
        return self.weeks.get(mon, [])


class TestSecondSource(ReleasesCase):
    def setUp(self):
        super().setUp()
        self.th = self.r.early = FakeTalkHard()
        self.cat.settings_set("releases_talkhard", True)

    def new(self, mon=MON):
        return {i["volume"]["name"]: i for g in self.r.view(mon)["new"] for i in g["items"]}

    def test_off_unless_switched_on(self):
        self.cat.settings_set("releases_talkhard", False)
        self.th.weeks[MON] = [early("900")]
        self.r.fetch(MON)
        self.assertEqual((self.th.calls, self.new()), ([], {}))

    def test_switching_it_off_hides_what_it_listed(self):
        self.th.weeks[MON] = [early("900")]
        self.r.fetch(MON)
        self.assertEqual(len(self.new()), 1)
        self.cat.settings_set("releases_talkhard", False)
        self.assertEqual(self.new(), {})

    def test_adds_what_comicvine_lacks(self):
        self.cv.weeks[MON] = [wi("x1", "900", "3"), dict(wi("x2", "901", "1"), volume_name="The Department of Truth")]
        self.cv.vols = {"900": vol("900", name="Saga"), "901": vol("901", name="The Department of Truth"),
                        "902": vol("902", name="Radiant Red")}
        self.th.weeks[MON] = [early("900", "003", name="Saga"),              # same series and number
                              early(None, "1", name="Department of Truth"),  # same name and number
                              early("555", "9", iid="x2"),                   # same ComicVine issue
                              early("902", "4"), early(None, "2", name="Brand New")]
        self.r.fetch(MON)
        got = self.new()
        self.assertEqual(sorted(got), ["Brand New", "Radiant Red", "Saga", "The Department of Truth"])
        self.assertEqual((got["Radiant Red"]["early"], got["Radiant Red"]["volume"]["volume_id"]), (True, "902"))
        self.assertEqual((got["Brand New"]["volume"]["volume_id"], got["Brand New"]["volume"]["start_year"]), (None, "2026"))
        self.assertNotIn("early", got["Saga"])

    def test_the_same_issue_twice_shows_once(self):
        self.th.weeks[MON] = [early(None, "2", name="Brand New"), early(None, "2", name="Brand New")]
        self.r.fetch(MON)
        self.assertEqual(sum(len(g["items"]) for g in self.r.view(MON)["new"]), 1)

    def test_publishers_go_by_comicvines_names(self):
        self.cv.weeks[MON] = [wi("x1", "900"), wi("x2", "901")]
        self.cat.save_volumes([vol("950", "Marvel")], 1000.0)
        self.cv.vols = {"900": vol("900", "Image", "One"), "901": vol("901", "Boom! Studios", "Two")}
        self.th.weeks[MON] = [early(None, name="Three"), early(None, name="Four", publisher="BOOM! Studios"),
                              early(None, name="Five", publisher="Other"), early(None, name="Six", publisher="Marvel Comics")]
        self.r.fetch(MON)
        self.assertEqual([(g["publisher"], len(g["items"])) for g in self.r.view(MON)["new"]],
                         [("Boom! Studios", 2), ("Image", 2), ("Marvel", 1), (releases.UNKNOWN, 1)])
        self.cat.settings_set("releases_hidden_publishers", ["Image", "Marvel"])
        self.assertEqual([g["publisher"] for g in self.r.view(MON)["new"]], ["Boom! Studios", releases.UNKNOWN])

    def test_your_series_early(self):
        self.th.weeks[NEXT] = [early("A", "51", "2026-12-30")]
        self.r.fetch(NEXT)
        v = self.r.view(NEXT)
        self.assertEqual(v["new"], [])
        i = [i for g in v["yours"] for i in g["items"] if i["number"] == "51"][0]
        self.assertEqual((i["comic_id"], i["issue_id"], i["status"], i["date"], i["annual"]),
                         ("A", None, "Announced", "2026-12-30", 0))
        self.assertEqual(i["series"], self.sql("select name from series where comic_id = 'A'")[0][0])
        self.cv.weeks[NEXT] = [wi("n51", "A", "51", "2026-12-30")]  # ComicVine has it now: the real one takes its place
        self.now[0] += 90000
        self.r.fetch(NEXT)
        got = [i for g in self.r.view(NEXT)["yours"] for i in g["items"] if i["number"] == "51"]
        self.assertEqual([i["issue_id"] for i in got], ["n51"])

    def test_covers_for_what_comicvine_has_none_of(self):
        class Covers:
            fetched, is_due = [], True

            def due(self, mon):
                return self.is_due

            def fetch(self, mon, weeks):
                self.fetched.append((mon, weeks))
                self.is_due = False

            def find(self, mon):
                return lambda name, number: {"image": "https://p/%s.jpg" % number, "from": "Metron"} if name != "None Yet" else None
        self.r.covers = Covers()
        self.r.fetch(MON)
        self.assertEqual(Covers.fetched, [])  # nothing without a cover: nobody is asked
        self.cv.weeks[MON] = [wi("x1", "900")]
        self.cv.vols["900"] = vol("900", name="Listed")
        self.th.weeks[MON] = [early(None, "2", name="Brand New"), early(None, "3", name="None Yet"), early("A", "51")]
        self.now[0] += 86400
        self.r.fetch(MON)
        self.assertEqual(Covers.fetched, [(MON, (MON, NEXT))])
        got, v = self.new(), self.r.view(MON)
        self.assertEqual(got["Brand New"]["early_cover"], {"image": "https://p/2.jpg", "from": "Metron"})
        self.assertIsNone(got["None Yet"]["early_cover"])
        self.assertNotIn("early_cover", got["Listed"])
        i = [i for g in v["yours"] for i in g["items"] if i["number"] == "51"][0]
        self.assertEqual(i["early_cover"]["image"], "https://p/51.jpg")
        self.assertFalse(self.r.stale(MON))
        self.r.covers.is_due = True
        self.assertTrue(self.r.stale(MON))
        self.assertFalse(self.r._covers_due("2026-12-14"))  # only this week and next
        self.cat.settings_set("releases_talkhard", False)
        self.assertFalse(self.r.stale(MON))

    def test_covers_failing_never_hold_up_the_week(self):
        class Broken:
            def due(self, mon):
                return True

            def fetch(self, mon, weeks):
                raise RuntimeError("no")

            def find(self, mon):
                return lambda name, number: None
        self.r.covers = Broken()
        self.th.weeks[MON] = [early(None, "2", name="Brand New")]
        with self.assertLogs("releases", "ERROR"):
            self.r.fetch(MON)
        self.assertIsNotNone(self.cat.week_cached(MON))
        self.assertIn("Brand New", self.new())

    def test_asked_once_a_day_and_only_for_this_week_and_next(self):
        self.r.fetch(MON)
        self.r.fetch(MON)
        self.r.fetch("2026-12-14")
        self.assertEqual(self.th.calls, [MON])
        self.now[0] += 86400
        self.r.fetch(MON)
        self.assertEqual(self.th.calls, [MON, MON])

    def test_its_failure_never_holds_up_comicvine(self):
        self.cv.weeks[MON] = [wi("x1", "900")]
        self.cv.vols["900"] = vol("900")
        self.th.weeks[MON] = [early(None, name="Early")]
        self.r.fetch(MON)
        self.th.fail = talkhard.TalkHardError("TalkHard didn't answer")
        self.now[0] += 86400
        self.r.fetch(MON)
        v = self.r.view(MON)
        self.assertEqual((v["error"], v["early_error"]), (None, "TalkHard didn't answer"))
        self.assertEqual(sorted(self.new()), ["Early", "New Thing"])  # its last list stays
        self.r.fetch(MON)  # not asked again at once
        self.assertEqual(len(self.th.calls), 2)
        self.th.fail = None
        self.now[0] += releases.EARLY_RETRY
        self.r.fetch(MON)
        self.assertIsNone(self.r.view(MON)["early_error"])

    def test_comicvine_failing_still_shows_its_list(self):
        self.cv.fail = comicvine.ComicVineError("down")
        self.th.weeks[MON] = [early(None, name="Early")]
        self.assertFalse(self.r._run(MON, "releases"))
        self.assertEqual(sorted(self.new()), ["Early"])

    def test_opening_the_page_after_switching_on_fetches(self):
        self.cat.settings_set("releases_talkhard", False)
        self.r.fetch(MON)
        self.r.fetch("2026-12-14")
        self.assertFalse(self.r.stale(MON))
        self.cat.settings_set("releases_talkhard", True)
        self.assertTrue(self.r.stale(MON))
        self.assertFalse(self.r.stale("2026-12-14"))  # only this week and next are asked for
        self.r.fetch(MON)
        self.assertFalse(self.r.stale(MON))


if __name__ == "__main__":
    unittest.main()
