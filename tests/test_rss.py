import os
import tempfile
import unittest

import catalogue
from activity import Activity
from rss import RssWatch
from sources import Hit, SourceError


def wanted(iid, series, number, year, cid="C1", annual=False, fmt="issues"):
    return dict(issue_id=iid, comic_id=cid, series=series, number=str(number), year=year, status="Wanted",
                annual=annual, volume=None, format=fmt, count=12, volumes=False, last_searched=None)


def nzb(guid, title):
    return Hit("usenet", "Ix|" + guid, title, 30_000_000, key=guid, link="https://ix.example/getnzb/" + guid)


class FakeUsenet:
    name = "usenet"

    def __init__(self, hits):
        self.hits, self.asked, self.fail = hits, 0, None

    def newest(self, limit=100):
        self.asked += 1
        if self.fail:
            raise self.fail
        return list(self.hits)


class Sources:
    def __init__(self, src):
        self.src = src

    def get(self, name):
        return self.src if name == "usenet" else None


class FakeGate:
    def __init__(self):
        self.queued = []

    def queue_hit(self, name, hit, iss, how):
        self.queued.append((name, hit.name, iss["issue_id"], iss["result_name"], how))
        return dict(rid=hit.rid, issue_id=iss["issue_id"], ok=True, error=None)


class FakeCat:
    """Settings, seen guids and bad releases from a real catalogue; Wanted issues given."""
    def __init__(self, cat, issues):
        self.cat, self.issues = cat, issues

    def __getattr__(self, name):
        return getattr(self.cat, name)

    def auto_candidates(self, today, annuals_on, now, limit):
        return [dict(i) for i in self.issues]


class TestRss(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.real = catalogue.Catalogue(os.path.join(self.tmp.name, "app.db"))
        self.issues = [wanted("b5", "Batman", 5, 2026), wanted("s1", "Saga", 61, 2026, cid="C2")]
        self.cat = FakeCat(self.real, self.issues)
        self.src = FakeUsenet([nzb("g1", "Batman 005 (2026) (Digital) (Zone-Empire)"),
                               nzb("g2", "Saga 061 (2026) (c2c) (scan)"),
                               nzb("g3", "Superman 010 (2026) (Digital)"),
                               nzb("g4", "Batman 006 (2026) (Digital)")])
        self.gate, self.feed = FakeGate(), Activity()
        self.now = 1_800_000_000.0
        self.w = RssWatch(self.cat, Sources(self.src), self.gate, self.feed, today=lambda: "2026-12-26",
                          wall=lambda: self.now)

    def tearDown(self):
        self.tmp.cleanup()

    def test_queues_a_digital_match_of_a_wanted_issue(self):
        self.w.run_once()
        self.assertEqual(self.gate.queued, [("usenet", "Batman 005 (2026) (Digital) (Zone-Empire)", "b5",
                                             "Batman 005 (2026) (Digital) (Zone-Empire)", "rss")])

    def test_scans_too_when_digital_only_is_off(self):
        self.real.settings_set("rss_digital_only", False)
        self.w.run_once()
        self.assertEqual(sorted(q[2] for q in self.gate.queued), ["b5", "s1"])

    def test_a_pdf_waits_for_the_scheduled_search(self):  # which takes one only when there's nothing better
        self.src.hits = [nzb("g9", "Batman 005 (2026) (Digital).pdf")]
        self.w.run_once()
        self.assertEqual(self.gate.queued, [])

    def test_each_item_looked_at_once(self):
        self.w.run_once()
        self.gate.queued.clear()
        self.w.run_once()
        self.assertEqual(self.gate.queued, [])

    def test_a_release_that_failed_before_is_skipped(self):
        self.real.record_bad_release("b5", False, "Batman 005 (2026) (Digital) (Zone-Empire)", "usenet", "damaged", 1.0)
        self.w.run_once()
        self.assertEqual(self.gate.queued, [])

    def test_a_rule_that_leaves_it_out_and_another_name(self):
        self.src.hits.append(nzb("g9", "The Dark Knight 005 (2026) (Digital)"))
        self.issues[0]["aliases"] = ["The Dark Knight"]
        self.real.settings_set("rules", [{"label": "no Zone", "type": "words", "value": "Zone-Empire", "score": "exclude"}])
        self.w.run_once()
        self.assertEqual([q[1] for q in self.gate.queued], ["The Dark Knight 005 (2026) (Digital)"])
        self.assertTrue(any("excluded: no Zone" in x for e in self.feed.since(0) for x in e.get("lines") or [])
                        or "excluded: no Zone" in str(self.feed.since(0)))

    def test_off_without_usenet(self):
        w = RssWatch(self.cat, Sources(None), self.gate, self.feed, today=lambda: "2026-12-26", wall=lambda: self.now)
        self.assertFalse(w.due())
        self.assertEqual(w.run_once(), None)

    def test_every_n_minutes(self):
        self.assertTrue(self.w.due())
        self.w.run_once()
        self.now += 14 * 60
        self.assertFalse(self.w.due())
        self.now += 61
        self.assertTrue(self.w.due())
        self.real.settings_set("rss_every_minutes", 0)  # 0 turns it off
        self.assertFalse(self.w.due())

    def test_a_failing_indexer_is_said_once_and_retried_next_time(self):
        self.src.fail = SourceError("unreachable", "Ix didn't answer")
        self.w.run_once()
        self.w.run_once()
        self.assertEqual(sum("Ix didn't answer" in e["msg"] for e in self.feed.since(0)), 1)
        self.src.fail = None
        self.w.run_once()
        self.assertEqual(len(self.gate.queued), 1)


if __name__ == "__main__":
    unittest.main()
