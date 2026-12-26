import logging
import os
import tempfile
import unittest
import urllib.error

import catalogue
import comicvine
import cvdb
import store
import volume_pass
from comicvine import ComicVineBusy, ComicVineError

KEY = "a" * 40
DAY = 86400.0


def reply(credits=None):
    r = {"id": 1}
    for k, v in (credits or {}).items():
        r[k] = v
    return {"status_code": 1, "error": "OK", "results": r}


class PassCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "app.db")
        self.cat = catalogue.Catalogue(self.path)
        self.db = cvdb.CvStore(self.path)
        self.now = 1000.0
        self.urls, self.errors = [], {}
        self.cvnow = 0.0

    def tearDown(self):
        self.tmp.cleanup()

    def fetch(self, url, **kw):
        self.urls.append(url)
        vid = url.split("/volume/4050-")[1].split("/")[0]
        if vid in self.errors:
            raise self.errors[vid]
        return reply({"people": [{"id": 40, "name": "Person %s" % vid, "count": "2"}]})

    def cv(self, **kw):
        kw.setdefault("gap", 0)
        return comicvine.ComicVine(KEY, fetch=self.fetch, clock=lambda: self.cvnow, sleep=lambda s: None,
                                   wall=lambda: self.now, **kw)

    def vp(self, cv=None, on=True, ongoing=()):
        vp = volume_pass.VolumePass(self.cat, cv or self.cv(), self.db, clock=lambda: self.now,
                                    today=lambda: "2026-12-24")
        if on:
            vp.set_running(True)
        return vp

    def series(self, *ids, issue_date=None):
        c = store.open_db(self.path)
        with c:
            for i in ids:
                c.execute("insert into series (comic_id, name) values (?, ?)", (i, "S" + i))
                if issue_date:
                    c.execute("insert into issues (issue_id, comic_id, number, source, issue_date) "
                              "values (?, ?, '1', 'x', ?)", ("i" + i, i, issue_date))
        c.close()

    def fetched_ids(self):
        return [u.split("/volume/4050-")[1].split("/")[0] for u in self.urls]


class TestVolumeCredits(unittest.TestCase):
    def make(self, data):
        self.urls, self.kws = [], []

        def fetch(url, **kw):
            self.urls.append(url)
            self.kws.append(kw)
            return data
        return comicvine.ComicVine(KEY, fetch=fetch, clock=lambda: 0.0, sleep=lambda s: None, gap=0)

    def test_volume_credits_request(self):
        cv = self.make(reply({"people": [{"id": 5, "name": "A", "site_detail_url": "u", "count": "12"}],
                              "concepts": [{"id": 6, "name": "T", "count": "1"}]}))
        got = cv.volume_credits("796")
        self.assertIn("/volume/4050-796/", self.urls[0])
        self.assertIn("field_list=id,people,characters,concepts,locations", self.urls[0])
        self.assertEqual(got["person"], [{"entity_id": "5", "name": "A", "count": 12}])
        self.assertEqual(got["concept"], [{"entity_id": "6", "name": "T", "count": 1}])
        for k in ("character", "location"):
            self.assertEqual(got[k], [])
        self.assertEqual(sorted(got), ["about", "character", "concept", "location", "person"])
        self.assertEqual(got["about"], {"deck": None, "description": None})

    def test_volume_credits_long_timeout(self):
        # a big volume's credit lists (Detective Comics) are slow to come back, like a person's
        self.make(reply()).volume_credits("18058")
        self.assertEqual(self.kws, [{"timeout": comicvine.LONG_TIMEOUT}])

    def test_null_list_and_missing_count(self):
        got = self.make(reply({"people": None, "locations": [{"id": 1, "name": None}]})) \
            .volume_credits("1")
        self.assertEqual(got["person"], [])
        self.assertEqual(got["location"], [{"entity_id": "1", "name": "", "count": 0}])

    def test_malformed_reply_raises(self):
        for bad in (reply(None) | {"results": []}, reply({"people": [{"name": "no id"}]}),
                    reply({"people": "x"})):
            with self.assertRaises(ComicVineError):
                self.make(bad).volume_credits("1")


class TestPass(PassCase):
    def test_saves_credits_and_names(self):
        self.series("1")
        self.assertEqual(self.vp().run_pass(), 1)
        self.assertEqual(self.db.volume_fetches()["1"], (self.now, None))
        self.assertEqual(self.db.search_names("person 1", "person")[0]["name"], "Person 1")

    def test_resumes_after_restart(self):
        self.series("1", "2", "3")
        self.assertEqual(self.vp().run_pass(limit=2), 2)
        self.assertEqual(self.fetched_ids(), ["1", "2"])
        self.urls.clear()
        again = volume_pass.VolumePass(self.cat, self.cv(), cvdb.CvStore(self.path), clock=lambda: self.now,
                                       today=lambda: "2026-12-24")
        self.assertTrue(again.running())  # the on switch is stored too
        self.assertEqual(again.run_pass(), 1)
        self.assertEqual(self.fetched_ids(), ["3"])

    def test_honours_bulk_floor(self):
        self.series(*[str(i) for i in range(1, 26)])
        cv = self.cv(per_hour=100)
        vp = self.vp(cv)
        self.assertEqual(vp.run_pass(), 20)
        self.assertEqual(len(self.urls), 20)
        self.assertEqual(cv.remaining("volume"), comicvine.FLOORS["bulk"])

    def test_skips_and_records_failures(self):
        self.series("1", "2", "3")
        self.errors["2"] = ComicVineError("ComicVine: nope")
        vp = self.vp()
        self.assertEqual(vp.run_pass(), 2)
        f = self.db.volume_fetches()
        self.assertEqual(f["1"], (self.now, None))
        self.assertEqual(f["2"], (self.now, "ComicVine: nope"))
        self.assertEqual(f["3"], (self.now, None))
        self.assertNotIn("2", vp.due(self.now + DAY - 1))
        self.assertEqual(vp.due(self.now + DAY), ["2"])

    def test_due_order_never_then_failed_then_stale(self):
        self.series("1", "2", "3", "4")
        self.db.save_volume_credits("1", {}, 0.0)           # stale (ended: 365 d)
        self.db.volume_failed("2", 0.0, "old failure")      # failed long ago
        now = 400 * DAY
        self.assertEqual(self.vp().due(now), ["3", "4", "2", "1"])

    def test_fetched_before_descriptions_are_due_after_failures(self):
        self.series("1", "2", "3", "4", "5")
        about = {"deck": "x", "description": None}
        self.db.save_volume_credits("1", {"about": about}, 0.0)   # stale (ended: 365 d)
        self.db.volume_failed("2", 0.0, "old failure")
        self.db.save_volume_credits("5", {}, 400 * DAY)           # fresh, but fetched before descriptions
        self.db.save_volume_credits("4", {"about": about}, 400 * DAY)
        self.assertEqual(self.vp().due(400 * DAY), ["3", "2", "5", "1"])

    def test_non_numeric_ids_do_not_count_as_fetched_or_due(self):
        self.series("12", "M12x")
        vp = self.vp()
        self.assertEqual(vp.due(self.now), ["12"])

    def test_busy_stops_pass(self):
        self.series("1", "2", "3")
        self.errors["2"] = ComicVineBusy("slow down", resume_at=self.now + 600)
        vp = self.vp()
        self.assertEqual(vp.run_pass(), 1)
        self.assertEqual(self.fetched_ids(), ["1", "2"])
        self.assertEqual(list(self.db.volume_fetches()), ["1"])  # 2 is not recorded as failed
        self.assertEqual(vp.status()["failed"], 0)

    def test_busy_waits_until_resume_at(self):
        self.series("1", "2")
        self.errors["1"] = ComicVineBusy("slow down", resume_at=self.now + 600)
        vp = self.vp()
        self.assertEqual(vp.run_pass(), 0)
        del self.errors["1"]
        n = len(self.urls)
        self.now += 599
        self.assertEqual(vp.run_pass(), 0)
        self.assertEqual(len(self.urls), n)  # not spinning
        self.now += 2
        self.assertEqual(vp.run_pass(), 2)

    def test_paused_does_nothing(self):
        self.series("1")
        vp = self.vp(on=False)
        self.assertFalse(vp.running())
        self.assertEqual(vp.run_pass(), 0)
        self.assertEqual(self.urls, [])
        vp.set_running(True)
        self.assertTrue(vp.running())
        vp.set_running(False)
        self.assertFalse(vp.running())

    def test_no_key_no_calls(self):
        self.series("1")
        cv = self.cv()
        cv.api_key = ""
        vp = self.vp(cv)
        self.assertEqual(vp.run_pass(), 0)
        self.assertEqual(self.urls, [])
        self.assertEqual(self.db.volume_fetches(), {})

    def test_no_volume_id_listed(self):
        self.series("12", "M12x")
        vp = self.vp()
        self.assertNotIn("M12x", vp.due(self.now))
        self.assertEqual(vp.status()["no_volume_id"], [{"comic_id": "M12x", "name": "SM12x"}])
        self.assertEqual(vp.no_volume_id(), [{"comic_id": "M12x", "name": "SM12x"}])

    def test_refetch_ages(self):
        self.series("1", issue_date="2026-06-01")  # ongoing relative to 2026-12-24
        self.series("2", issue_date="1990-01-01")  # ended
        about = {"about": {"deck": None, "description": None}}  # fetched with descriptions
        self.db.save_volume_credits("1", about, 0.0)
        self.db.save_volume_credits("2", about, 0.0)
        vp = self.vp()
        self.assertEqual(vp.due(30 * DAY - 1), [])
        self.assertEqual(vp.due(30 * DAY), ["1"])
        self.assertEqual(vp.due(365 * DAY - 1), ["1"])
        self.assertEqual(vp.due(365 * DAY), ["1", "2"])

    def test_failure_redacted(self):
        self.series("1")
        url = "https://comicvine.gamespot.com/api/volume/4050-1/?api_key=%s" % KEY
        self.errors["1"] = urllib.error.HTTPError(url, 500, "bad %s" % url, {}, None)
        vp = self.vp()
        with self.assertLogs("mylar-airdcpp", level="WARNING") as logs:
            self.assertEqual(vp.run_pass(), 0)
        err = self.db.volume_fetches()["1"][1]
        self.assertTrue(err)
        self.assertNotIn(KEY, err)
        self.assertNotIn(KEY, "\n".join(r.getMessage() for r in logs.records))

    def test_unexpected_exception_recorded_redacted(self):
        self.series("1")
        cv = self.cv()

        def boom(vid, priority):
            raise ValueError("oops " + KEY)
        cv.volume_credits = boom
        vp = self.vp(cv)
        vp.run_pass()
        err = self.db.volume_fetches()["1"][1]
        self.assertEqual(err, "ValueError: oops ***")

    def test_status(self):
        self.series("1", "2", "3", "M1")
        self.errors["2"] = ComicVineError("x")
        vp = self.vp(self.cv(per_hour=180))
        vp.run_pass()
        s = vp.status()
        self.assertEqual((s["running"], s["done"], s["total"], s["due"], s["failed"]), (True, 2, 3, 0, 1))
        self.assertEqual(s["no_volume_id"], [{"comic_id": "M1", "name": "SM1"}])
        self.assertEqual(s["estimate_hours"], 0.0)
        self.series("4", "5")
        self.assertEqual(vp.status()["estimate_hours"], 2 / (180 - comicvine.FLOORS["bulk"]))

    def test_stop_mid_batch(self):
        self.series("1", "2", "3")
        vp = self.vp()
        real = self.fetch

        def fetch_then_stop(url, **kw):
            out = real(url, **kw)
            vp.set_running(False)
            return out
        vp.cv.fetch = fetch_then_stop
        self.assertEqual(vp.run_pass(), 1)
        self.assertEqual(self.fetched_ids(), ["1"])

    def test_outage_marks_nothing_failed(self):
        self.series("1", "2", "3")
        self.errors["1"] = urllib.error.URLError("connection refused " + KEY)
        vp = self.vp()
        self.assertEqual(vp.run_pass(), 0)
        self.assertEqual(self.fetched_ids(), ["1"])  # the batch stopped at the first
        self.assertEqual(self.db.volume_fetches(), {})
        self.assertEqual(vp.status()["failed"], 0)
        self.assertEqual(vp.due(self.now), ["1", "2", "3"])

    def test_unreachable_three_times_marks_failed(self):
        # a volume that never answers usably (too slow, not JSON) is failed after 3 tries in a row, so the pass
        # moves on instead of asking for it first every round
        self.series("1", "2", "3")
        self.errors["1"] = urllib.error.URLError("timed out " + KEY)
        vp = self.vp()
        for _ in range(2):
            with self.assertLogs("mylar-airdcpp", level="WARNING"):
                self.assertEqual(vp.run_pass(), 0)
            self.assertEqual(self.db.volume_fetches(), {})
        self.urls.clear()
        with self.assertLogs("mylar-airdcpp", level="WARNING") as logs:
            self.assertEqual(vp.run_pass(), 2)
        self.assertEqual(self.fetched_ids(), ["1", "2", "3"])
        f = self.db.volume_fetches()
        self.assertTrue(f["1"][1])
        self.assertNotIn(KEY, f["1"][1])
        self.assertNotIn(KEY, "\n".join(r.getMessage() for r in logs.records))
        self.assertEqual((f["2"][1], f["3"][1]), (None, None))
        self.assertEqual(vp.status()["failed"], 1)
        del self.errors["1"]
        self.assertEqual(vp.due(self.now + DAY), ["1"])  # retried like any failure
        self.now += DAY
        self.assertEqual(vp.run_pass(), 1)
        self.assertEqual(self.db.volume_fetches()["1"], (self.now, None))

    def test_unreachable_count_resets_on_success(self):
        self.series("1")
        self.now = 10 * DAY
        vp = self.vp()
        err = urllib.error.URLError("timed out")
        for _ in range(2):
            self.errors["1"] = err
            with self.assertLogs("mylar-airdcpp", level="WARNING"):
                vp.run_pass()
        del self.errors["1"]
        self.db.volume_failed("1", 0.0, "old")  # make it due again at once after the success below
        self.assertEqual(vp.run_pass(), 1)
        self.db.volume_failed("1", 0.0, "old")
        for _ in range(2):
            self.errors["1"] = err
            with self.assertLogs("mylar-airdcpp", level="WARNING"):
                self.assertEqual(vp.run_pass(), 0)
        self.assertEqual(self.db.volume_fetches()["1"], (0.0, "old"))  # 2 in a row since the success: not failed

    def test_http_error_still_marks_that_volume(self):
        self.series("1", "2")
        self.errors["1"] = urllib.error.HTTPError("u", 404, "not found", {}, None)
        self.assertEqual(self.vp().run_pass(), 1)
        self.assertIsNotNone(self.db.volume_fetches()["1"][1])
