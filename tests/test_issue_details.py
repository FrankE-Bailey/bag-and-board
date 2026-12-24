import os
import tempfile
import unittest

import comicvine
import issue_details
from catalogue import Catalogue

CV = {"id": 702390, "name": "Part One", "issue_number": "1", "person_credits": [{"name": "Jai Nitz", "role": "writer"}],
      "character_credits": [{"name": "Astro Hustle"}], "story_arc_credits": []}


class FakeCV:
    api_key, per_hour = "K", 180

    def __init__(self):
        self.calls, self.fail, self.once = [], None, False

    def issue(self, issue_id, priority="filing"):
        self.calls.append((issue_id, priority))
        if self.fail:
            e = self.fail
            if self.once:
                self.fail = None
            raise e
        return dict(CV, id=issue_id)


class Lib:
    def __init__(self, ids):
        self.ids = ids

    def rows_for(self, comic_id=None):
        return [dict(issue_id=i, path="x%s.cbz" % i) for i in self.ids] + [dict(issue_id=None, path="loose.cbz")]


class TestIssueFields(unittest.TestCase):
    def test_issue_fields_requested(self):
        urls = []

        def fetch(url):
            urls.append(url)
            return {"status_code": 1, "error": "OK", "results": CV}
        cv = comicvine.ComicVine("KEY", fetch=fetch, clock=lambda: 0.0, sleep=lambda s: None)
        self.assertEqual(cv.issue("702390")["name"], "Part One")
        self.assertIn("issue/4000-702390", urls[0])
        self.assertIn("field_list=" + comicvine.ComicVine.ISSUE_FIELDS + "&", urls[0])


class TestIssueFieldsComplete(unittest.TestCase):
    def test_issue_fields_complete(self):
        for f in ("concept_credits", "object_credits", "characters_died_in", "first_appearance_characters",
                  "first_appearance_teams", "first_appearance_locations", "first_appearance_objects",
                  "first_appearance_concepts", "first_appearance_storyarcs", "teams_disbanded_in"):
            self.assertIn(f, comicvine.ComicVine.ISSUE_FIELDS.split(","))


class TestFetcher(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cat = Catalogue(os.path.join(self.tmp.name, "app.db"))
        self.cv, self.on = FakeCV(), True
        self.f = issue_details.Fetcher(self.cat, self.cv, Lib(["i1", "i2", "i3"]), enabled=lambda: self.on,
                                       clock=lambda: 50.0, inline=True)

    def tearDown(self):
        self.tmp.cleanup()

    def test_cache(self):
        self.assertIsNone(self.cat.cv_issue_cached("i9"))
        self.cat.cache_cv_issue("i9", CV, 1.0)
        self.assertEqual(self.cat.cv_issue_cached("i9")["name"], "Part One")
        self.assertEqual(self.cat.cv_issue_cached_ids(), {"i9"})

    def test_new_fetch_writes_version_2(self):
        self.f.prefetch("i1")
        self.assertEqual(self.cat.cv_issue_versions(), {"i1": 2})
        self.assertEqual(self.cat.cv_issue_version("i1"), 2)
        self.assertIsNone(self.cat.cv_issue_version("nope"))

    def test_old_version_refetched_last(self):
        self.cat.cache_cv_issue("i1", CV, 1.0, version=1)  # library has i1, i2, i3
        self.assertEqual(self.f._todo(), (["i2", "i3", "i1"], 3))
        self.assertEqual(self.f.fill_pass(), 3)
        self.assertEqual([c[0] for c in self.cv.calls], ["i2", "i3", "i1"])
        self.assertEqual(self.f.fill_pass(), 0)

    def test_status_counts_old_fields(self):
        self.cat.cache_cv_issue("i1", CV, 1.0, version=1)
        st = self.f.status()
        self.assertEqual((st["fetched"], st["old_fields"]), (1, 1))

    def test_prefetch_caches_once(self):
        self.f.prefetch("i1")
        self.f.prefetch("i1")
        self.assertEqual(self.cv.calls, [("i1", "filing")])

    def test_prefetch_failure_is_quiet(self):
        self.cv.fail = comicvine.ComicVineBusy("budget")
        self.f.prefetch("i1")
        self.assertIsNone(self.cat.cv_issue_cached("i1"))

    def test_fill_pass_fetches_what_you_have_at_bulk_priority(self):
        self.f.prefetch("i1")
        self.assertEqual(self.f.fill_pass(limit=1), 1)
        self.assertEqual(self.cv.calls[-1], ("i2", "bulk"))
        self.assertEqual(self.f.status()["fetched"], 2)
        self.assertEqual(self.f.status()["total"], 3)
        self.assertEqual(self.f.fill_pass(), 1)
        self.assertEqual(self.f.fill_pass(), 0)

    def test_fill_pass_stops_on_budget_and_outage(self):
        for fail in (comicvine.ComicVineBusy("budget"), comicvine.ComicVineError("timed out")):
            self.cv.fail = fail
            self.assertEqual(self.f.fill_pass(), 0)
            self.assertEqual(len(self.cv.calls), 1)
            self.cv.calls.clear()

    def test_switched_off(self):
        self.on = False
        self.assertEqual(self.f.fill_pass(), 0)
        self.assertFalse(self.f.status()["enabled"])

    def test_no_comicvine(self):
        f = issue_details.Fetcher(self.cat, None, Lib(["i1"]), inline=True)
        f.prefetch("i1")
        self.assertEqual(f.fill_pass(), 0)


class TestQueue(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cat = Catalogue(os.path.join(self.tmp.name, "app.db"))
        self.cv, self.slept = FakeCV(), []

    def tearDown(self):
        self.tmp.cleanup()

    def fetcher(self, **kw):
        return issue_details.Fetcher(self.cat, self.cv, Lib([]), clock=lambda: 50.0, sleep=self.slept.append, **kw)

    def test_queue_explore(self):
        f = self.fetcher(inline=True)
        self.cat.cache_cv_issue("i1", CV, 1.0)  # already at FIELDS_VERSION
        self.assertEqual(f.queue(["i1", "i2"]), 1)
        self.assertEqual(self.cv.calls, [("i2", "explore")])
        self.assertEqual(self.cat.cv_issue_version("i2"), comicvine.FIELDS_VERSION)
        self.cat.cache_cv_issue("i3", CV, 1.0, version=1)  # older fields are queued again
        self.assertEqual(f.queue(["i3"], "explore"), 1)
        self.assertEqual(self.cv.calls[-1], ("i3", "explore"))

    def test_filing_before_explore(self):
        f = self.fetcher(start=False)
        self.assertEqual(f.queue(["i1"]), 1)
        f.prefetch("i2")
        self.assertEqual(self.cv.calls, [])  # nothing runs until the queue is drained
        self.assertTrue(f._worker_once())
        self.assertEqual(self.cv.calls, [("i2", "filing")])
        self.assertTrue(f._worker_once())
        self.assertEqual(self.cv.calls, [("i2", "filing"), ("i1", "explore")])
        self.assertFalse(f._worker_once())
        self.assertFalse(f._started)

    def test_explore_in_queue_order(self):
        f = self.fetcher(start=False)
        f.queue(["i3", "i1"])
        f.queue(["i2"])
        while f._worker_once():
            pass
        self.assertEqual([c[0] for c in self.cv.calls], ["i3", "i1", "i2"])

    def test_explore_busy_waits_and_retries(self):
        f = self.fetcher(inline=True)
        self.cv.fail, self.cv.once = comicvine.ComicVineBusy("budget", resume_at=50.0 + 90), True
        self.assertEqual(f.queue(["i1"]), 1)
        self.assertEqual(self.slept, [90])
        self.assertEqual(self.cv.calls, [("i1", "explore"), ("i1", "explore")])
        self.assertEqual(self.cat.cv_issue_version("i1"), comicvine.FIELDS_VERSION)

    def test_explore_busy_without_resume_waits_a_minute(self):
        f = self.fetcher(inline=True)
        self.cv.fail, self.cv.once = comicvine.ComicVineBusy("budget"), True
        f.queue(["i1"])
        self.assertEqual(self.slept, [60])
        self.assertEqual(self.cat.cv_issue_version("i1"), comicvine.FIELDS_VERSION)

    def test_explore_error_drops_the_item(self):
        f = self.fetcher(inline=True)
        self.cv.fail = comicvine.ComicVineError("timed out")
        self.assertEqual(f.queue(["i1", "i2"]), 2)
        self.assertEqual([c[0] for c in self.cv.calls], ["i1", "i2"])
        self.assertEqual(self.slept, [])

    def test_busy_explore_does_not_hold_up_filing(self):
        now = [50.0]
        f = issue_details.Fetcher(self.cat, self.cv, Lib([]), clock=lambda: now[0], sleep=self.slept.append,
                                  start=False)
        f.queue(["i1"])
        self.cv.fail, self.cv.once = comicvine.ComicVineBusy("explore floor", resume_at=50.0 + 600), True
        self.assertTrue(f._worker_once())  # refused: held, not slept on
        f.prefetch("i2")
        self.assertTrue(f._worker_once())
        self.assertEqual(self.cv.calls, [("i1", "explore"), ("i2", "filing")])
        self.assertEqual(self.slept, [])
        self.assertFalse(f._worker_once())  # i1 isn't due yet
        now[0] = 651.0
        self.assertTrue(f._worker_once())
        self.assertEqual(self.cv.calls[-1], ("i1", "explore"))
        self.assertEqual(self.cat.cv_issue_version("i1"), comicvine.FIELDS_VERSION)
        self.assertEqual(self.slept, [])

    def test_worker_thread_takes_filing_while_explore_is_held(self):
        import threading
        import time
        f = issue_details.Fetcher(self.cat, self.cv, Lib([]), sleep=self.slept.append)
        self.cv.fail, self.cv.once = comicvine.ComicVineBusy("explore floor", resume_at=time.time() + 600), True
        f.queue(["i1"])
        for _ in range(300):
            if self.cv.calls:
                break
            threading.Event().wait(0.01)
        f.prefetch("i2")
        for _ in range(300):
            if self.cat.cv_issue_version("i2"):
                break
            threading.Event().wait(0.01)
        self.assertEqual(self.cat.cv_issue_version("i2"), comicvine.FIELDS_VERSION)
        self.assertIsNone(self.cat.cv_issue_version("i1"))
        self.assertEqual(self.slept, [])

    def test_inline_always_busy_gives_up(self):
        f = self.fetcher(inline=True)
        self.cv.fail = comicvine.ComicVineBusy("budget")
        self.assertEqual(f.queue(["i1"]), 1)
        self.assertEqual(self.slept, [60] * issue_details.INLINE_WAITS)
        self.assertEqual(len(self.cv.calls), issue_details.INLINE_WAITS + 1)

    def test_errors_logged_redacted(self):
        key = "0123456789abcdef0123456789abcdef01234567"
        self.cv._redact = lambda t: t.replace(key, "***")
        f = self.fetcher(inline=True)
        self.cv.fail = comicvine.ComicVineError("bad reply api_key=" + key)
        with self.assertLogs("mylar-airdcpp", "INFO") as logs:
            f.queue(["i1"])
        self.assertTrue(logs.output)
        self.assertFalse([x for x in logs.output if key in x])
