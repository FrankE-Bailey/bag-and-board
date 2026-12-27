"""Search jobs over more than one source (phase 4)."""
import threading
import time
import unittest

from activity import Activity
from search_job import JobRunner
from sources import Batch, Hit, SourceError
from tests.test_search_job import issue


class FakeSource:
    def __init__(self, name, answers=None, fail=None, delay=0.0):
        self.name, self.answers, self.fail, self.delay = name, answers or {}, fail, delay
        self.searched, self.released, self.st = [], [], "ok"
        self.n = 0
        self.lock = threading.Lock()

    def search(self, pattern, limit, cancelled):
        with self.lock:
            self.searched.append(pattern)
            self.n += 1
            handle = "%s-%d" % (self.name, self.n)
        if self.delay:
            time.sleep(self.delay)
        if self.fail:
            raise self.fail
        hits = [Hit(self.name, "%s/%s" % (handle, n), name, size) for n, (name, size) in
                enumerate(self.answers.get(pattern, []))]
        return Batch(handle, hits)

    def release(self, handle):
        self.released.append(handle)

    def status(self):
        return self.st


class Set:
    def __init__(self, *srcs):
        self.srcs = list(srcs)

    def enabled(self):
        return self.srcs

    def get(self, name):
        return next((s for s in self.srcs if s.name == name), None)


def runner(*srcs, rules=None):
    feed = Activity()
    r = JobRunner(sources=Set(*srcs), feed=feed, **({"rules": rules} if rules else {}))
    return r, feed


DIG = "Terra Obscura 003 (2003) (digital) (Zone-Empire).cbz"


class TestPooledSearch(unittest.TestCase):
    def test_failing_source_does_not_stop_the_others(self):
        a = FakeSource("easynews", fail=SourceError("unreachable", "Easynews didn't answer"))
        b = FakeSource("dc", answers={"Terra Obscura 003": [(DIG, 100)]})
        r, feed = runner(a, b)
        got = []
        r.on_searched = lambda cid, out: got.append(out)
        jid = r.submit("C1", "Terra Obscura", [issue(3)])
        r.run_pending()
        j = r.get(jid)
        self.assertEqual(j["state"], "done")
        self.assertEqual([x["source"] for x in j["issues"][0]["results"]], ["dc"])
        self.assertTrue(any("Easynews didn't answer" in e["msg"] and e["level"] == "error" for e in feed.since(0)))
        self.assertEqual(got, [])  # a source failed: its empty answers say nothing about dead ends

    def test_all_sources_failing_fails_the_job(self):
        a = FakeSource("easynews", fail=SourceError("auth", "login refused"))
        b = FakeSource("dc", fail=SourceError("unreachable", "AirDC++ is down"))
        r, _ = runner(a, b)
        jid = r.submit("C1", "Terra Obscura", [issue(3)])
        r.run_pending()
        j = r.get(jid)
        self.assertEqual(j["state"], "error")
        self.assertIn("No source could search", j["error"])
        self.assertIn("Easynews: login refused", j["error"])
        self.assertIn("DC: AirDC++ is down", j["error"])

    def test_no_source_enabled_fails_the_job(self):
        r, _ = runner()
        jid = r.submit("C1", "Terra Obscura", [issue(3)])
        r.run_pending()
        self.assertIn("No source is enabled", r.get(jid)["error"])

    def test_sources_search_side_by_side(self):
        a = FakeSource("easynews", answers={"Terra Obscura 003": [(DIG, 1)]}, delay=0.3)
        b = FakeSource("usenet", answers={"Terra Obscura 003": [(DIG, 2)]}, delay=0.3)
        r, _ = runner(a, b)
        jid = r.submit("C1", "Terra Obscura", [issue(3)])
        t = time.monotonic()
        r.run_pending()
        self.assertLess(time.monotonic() - t, 0.55)
        self.assertEqual(len(r.get(jid)["issues"][0]["results"]), 2)

    def test_same_release_on_two_sources(self):
        a = FakeSource("easynews", answers={"Terra Obscura 003": [(DIG, 100)]})
        b = FakeSource("dc", answers={"Terra Obscura 003": [(DIG, 100)]})
        r, _ = runner(a, b)
        jid = r.submit("C1", "Terra Obscura", [issue(3)])
        r.run_pending()
        rows = r.get(jid)["issues"][0]["results"]
        self.assertEqual(sorted(x["source"] for x in rows), ["dc", "easynews"])
        self.assertEqual([x["source"] for x in rows if x["best"]], ["dc"])  # +2 DC decides
        en = next(x for x in rows if x["source"] == "easynews")
        self.assertEqual((en["label"], en["pick"]), ("Easynews", 15))
        self.assertNotIn("link", en)
        name, hit, iss = r.lookup(jid, en["rid"])
        self.assertEqual((name, hit.source, iss["issue_id"]), ("easynews", "easynews", "i3"))

    def test_pick_breakdown_in_activity(self):
        b = FakeSource("dc", answers={"Terra Obscura 003": [(DIG, 100)]})
        r, feed = runner(b)
        r.submit("C1", "Terra Obscura", [issue(3)])
        r.run_pending()
        picks = [e["msg"] for e in feed.since(0) if " pick: " in e["msg"]]
        self.assertEqual(len(picks), 1)
        self.assertIn("+10 digital, +5 Empire, +2 DC", picks[0])
        self.assertIn(DIG, picks[0])

    def test_pick_tie_goes_to_larger_file(self):
        b = FakeSource("dc", answers={"Terra Obscura 003": [
            ("Terra Obscura 003 (2003) (digital) (A).cbz", 100), ("Terra Obscura 003 (2003) (digital) (B).cbz", 900)]})
        r, _ = runner(b)
        jid = r.submit("C1", "Terra Obscura", [issue(3)])
        r.run_pending()
        self.assertEqual([x["size"] for x in r.get(jid)["issues"][0]["results"] if x["best"]], [900])

    def test_unkept_batches_are_released(self):
        b = FakeSource("dc", answers={"Terra Obscura 3": [("Terra Obscura 003 (2003).cbr", 5)]})
        r, _ = runner(b)
        jid = r.submit("C1", "Terra Obscura", [issue(3)])
        r.run_pending()
        self.assertEqual(b.released, ["dc-1"])  # "Terra Obscura 003" found nothing; "3" was kept
        r.submit("C1", "Terra Obscura", [issue(3)])  # replaces the finished job of the same series
        self.assertEqual(b.released, ["dc-1", "dc-2"])
        self.assertEqual(r.get(jid)["state"], "cancelled")

    def test_smart_search_fills_from_the_pool(self):
        en = FakeSource("easynews", answers={"Terra Obscura 2003 digital empire": [
            ("Terra Obscura 003 (2003) (digital-Empire).cbz", 1), ("Terra Obscura 004 (2003) (digital-Empire).cbz", 1)]})
        dc = FakeSource("dc")
        r, _ = runner(en, dc)
        jid = r.submit("C1", "Terra Obscura", [issue(3), issue(4)], smart=True)
        r.run_pending()
        j = r.get(jid)
        self.assertEqual([x["results"][0]["source"] for x in j["issues"]], ["easynews", "easynews"])
        self.assertEqual(dc.searched, ["Terra Obscura 2003 digital empire"])  # no per-issue searches needed



PACK = "Terra Obscura 001-006 (2003) (digital) (Zone-Empire).zip"


class PackSource(FakeSource):
    """GetComics-like: pack hits carry their range."""

    def search(self, pattern, limit, cancelled):
        b = super().search(pattern, limit, cancelled)
        for h in b.hits:
            if h.name.endswith(".zip") and "-0" in h.name:
                h.pack = (1, 6)
        return b


class TestPacks(unittest.TestCase):
    def test_pack_row_matches_every_issue_it_covers(self):
        gc = PackSource("getcomics", answers={"Terra Obscura 003": [(PACK, 300)], "Terra Obscura 004": [(PACK, 300)],
                                              "Terra Obscura 009": [(PACK, 300)]})
        r, _ = runner(gc)
        jid = r.submit("C1", "Terra Obscura", [issue(3), issue(4), issue(9)])
        r.run_pending()
        j = r.get(jid)
        three, four, nine = (x["results"] for x in j["issues"])
        self.assertEqual((three[0]["pack"], three[0]["how"], three[0]["best"]), ("#1-6", "pack #1-6", True))
        self.assertTrue(four[0]["best"])
        self.assertEqual(nine, [])  # #9 isn't in a 1-6 pack
        covered = r.pack_cover(jid, three[0]["rid"])
        self.assertEqual([i["issue_id"] for i in covered], ["i3", "i4"])

    def test_single_beats_pack_for_the_pick(self):
        gc = PackSource("getcomics", answers={"Terra Obscura 003": [(PACK, 300), ("Terra Obscura 003 (2003).cbr", 20)]})
        r, _ = runner(gc)
        jid = r.submit("C1", "Terra Obscura", [issue(3)])
        r.run_pending()
        rows = r.get(jid)["issues"][0]["results"]
        self.assertEqual(len(rows), 2)
        self.assertEqual([x["name"] for x in rows if x["best"]], ["Terra Obscura 003 (2003).cbr"])


    def test_no_packs_in_upgrade_mode(self):
        gc = PackSource("getcomics", answers={"Terra Obscura 003": [(PACK, 300)]})
        r, _ = runner(gc)
        jid = r.submit("C1", "Terra Obscura", [issue(3)], upgrade=True)
        r.run_pending()
        self.assertEqual(r.get(jid)["issues"][0]["results"], [])

    def test_a_single_zip_is_matched_as_a_comic(self):
        gc = FakeSource("getcomics", answers={"Terra Obscura 003": [("Terra Obscura 003 (2003) (digital).zip", 20)]})
        r, _ = runner(gc)
        jid = r.submit("C1", "Terra Obscura", [issue(3)])
        r.run_pending()
        rows = r.get(jid)["issues"][0]["results"]
        self.assertEqual(([x["name"] for x in rows], rows[0]["pack"]), (["Terra Obscura 003 (2003) (digital).zip"], None))

    def test_pack_cover_unknown_rid(self):
        r, _ = runner(FakeSource("getcomics"))
        jid = r.submit("C1", "Terra Obscura", [issue(3)])
        r.run_pending()
        with self.assertRaises(KeyError):
            r.pack_cover(jid, "getcomics:nope")


class TestExcludedAndBundles(unittest.TestCase):
    NO_C2C = [{"label": "ignore words", "type": "words", "value": "c2c", "score": "exclude"}]
    BOOK = "Terra Obscura 001-004 (2003) (digital).cbz"

    def run_job(self, answers, issues, rules=None, **kw):
        r, _ = runner(PackSource("easynews", answers=answers))
        if rules is not None:
            r.rules = lambda: rules
        r.autopick = kw.pop("autopick", None)
        jid = r.submit("C1", "Terra Obscura", issues, **kw)
        r.run_pending()
        return r.get(jid)["issues"]

    def test_excluded_is_listed_but_never_the_pick(self):
        got = []
        [i] = self.run_job({"Terra Obscura 003": [("Terra Obscura 003 (2003) (c2c).cbr", 90), ("Terra Obscura 003 (2003).cbr", 20)]},
                           [issue(3)], self.NO_C2C, auto=True, autopick=lambda j, rids: got.extend(rids))
        by = {x["name"]: x for x in i["results"]}
        self.assertEqual([n for n, x in by.items() if x["best"]], ["Terra Obscura 003 (2003).cbr"])
        bad = by["Terra Obscura 003 (2003) (c2c).cbr"]
        self.assertEqual(bad["excluded"], "ignore words")
        self.assertIn("excluded: ignore words", bad["why"])
        self.assertEqual(got, [by["Terra Obscura 003 (2003).cbr"]["rid"]])

    def test_only_excluded_results_keep_the_search_going(self):
        [i] = self.run_job({"Terra Obscura 003": [("Terra Obscura 003 (2003) (c2c).cbr", 90)],
                            "Terra Obscura 3": [("Terra Obscura 003 (2003).cbr", 20)]}, [issue(3)], self.NO_C2C)
        self.assertEqual([x["name"] for x in i["results"] if x["best"]], ["Terra Obscura 003 (2003).cbr"])
        [i] = self.run_job({"Terra Obscura 003": [("Terra Obscura 003 (2003) (c2c).cbr", 90)]}, [issue(3)], self.NO_C2C)
        self.assertEqual([(x["name"], x["best"]) for x in i["results"]], [("Terra Obscura 003 (2003) (c2c).cbr", False)])

    def test_a_bundle_is_offered_and_downloaded_once(self):
        got = []
        three, four = self.run_job({"Terra Obscura 003": [(self.BOOK, 90)], "Terra Obscura 004": [(self.BOOK, 90)]},
                                   [issue(3), issue(4)], auto=True, autopick=lambda j, rids: got.extend(rids))
        self.assertEqual((three["results"][0]["bundle"], three["results"][0]["best"]), ("#1-4", True))
        self.assertEqual(four["results"][0]["bundle"], "#1-4")
        self.assertEqual(got, [three["results"][0]["rid"]])

    def test_a_single_issue_beats_a_bundle(self):
        [i] = self.run_job({"Terra Obscura 003": [(self.BOOK, 900), ("Terra Obscura 003 (2003).cbr", 20)]}, [issue(3)])
        self.assertEqual([x["name"] for x in i["results"] if x["best"]], ["Terra Obscura 003 (2003).cbr"])
        self.assertEqual(len(i["results"]), 2)

    def test_other_names_are_searched_when_the_first_finds_nothing(self):
        iss = dict(issue(3), aliases=["Hidden Earth"])
        [i] = self.run_job({"Hidden Earth 003": [("Hidden Earth 003 (2003).cbr", 20)]}, [iss])
        self.assertEqual([(x["name"], x["best"]) for x in i["results"]], [("Hidden Earth 003 (2003).cbr", True)])


class TestAutomaticSearchLeavesOut(unittest.TestCase):
    def job(self, auto_ok, **kw):
        dc, tor = FakeSource("dc"), FakeSource("torrents", answers={"Terra Obscura 003": [(DIG, 100)]})
        tor.auto_ok = auto_ok
        r, _ = runner(dc, tor)
        jid = r.submit("C1", "Terra Obscura", [issue(3)], **kw)
        r.run_pending()
        return r, jid, bool(tor.searched)

    def test_torrents_until_allowed(self):
        self.assertFalse(self.job(False, scheduled=True)[2])
        self.assertTrue(self.job(True, scheduled=True)[2])
        self.assertTrue(self.job(False)[2])  # a person's own search always asks them

    def test_a_retry_never_takes_one_either(self):
        for ok in (True, False):
            r, jid, _ = self.job(ok)
            iid = r.get(jid)["issues"][0]["issue_id"]
            self.assertEqual(r.next_result(jid, iid, {}) is not None, ok)


if __name__ == "__main__":
    unittest.main()
