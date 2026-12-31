import os
import unittest

from activity import Activity
import filetypes
from airdcpp import AirDCError, Bundle, Result
from sources import DCSource, Hit, Progress, SourceError
from tests.test_search_job import Clock, FakeAirDC
from tests.paths import P


def make(air, clock, gap=10, collect=5):
    return DCSource(air, gap, collect, sleep=clock.sleep, clock=clock.now, feed=Activity())


class TestDCSource(unittest.TestCase):
    def test_dc_search_paces_and_collects(self):
        clock = Clock()
        air = FakeAirDC(clock, answers={"A 001": [Result("r1", "A 001 (2001).cbz", 10, "T1", 3, 1)]})
        dc = make(air, clock)
        b = dc.search("A 001", 200, lambda: False)
        self.assertEqual([h.rid for h in b.hits], ["dc:1:r1"])
        h = b.hits[0]
        self.assertEqual((h.source, h.name, h.size, h.sources, h.free_slots, h.key), ("dc", "A 001 (2001).cbz", 10, 3, 1, "T1"))
        self.assertEqual(b.handle, 1)
        dc.search("A 002", 200, lambda: False)
        self.assertEqual(air.searches[1][0] - air.searches[0][0], 10)  # gap 10 (collect 5 is inside it)

    def test_only_what_can_be_opened_is_asked_for(self):
        clock = Clock()
        air = FakeAirDC(clock)
        asked = []
        real = air.hub_search
        air.hub_search = lambda inst, pattern, exts: asked.append(exts) or real(inst, pattern, exts)
        filetypes.use(lambda: {"cbr": False, "pdf": False})
        self.addCleanup(filetypes.use, None)
        make(air, clock).search("A 001", 200, lambda: False)
        self.assertEqual(asked, [["cbz"]])

    def test_dc_queue_time_adds_to_gap(self):
        clock = Clock()
        air = FakeAirDC(clock, queue_time=3.0)
        dc = make(air, clock)
        dc.search("A 001", 200, lambda: False)
        dc.search("A 002", 200, lambda: False)
        self.assertEqual(air.searches[1][0] - air.searches[0][0], 13)

    def test_dc_search_cancelled_mid_wait_returns_none_and_frees_instance(self):
        clock = Clock()
        air = FakeAirDC(clock)
        dc = make(air, clock)
        dc.search("A 001", 200, lambda: False)
        stop = {"now": False}

        def cancelled():
            if clock.t >= 1003:
                stop["now"] = True
            return stop["now"]
        self.assertIsNone(dc.search("A 002", 200, cancelled))
        self.assertEqual(len(air.searches), 1)  # never sent
        clock2 = Clock()
        air2 = FakeAirDC(clock2)
        dc2 = make(air2, clock2)
        self.assertIsNone(dc2.search("A 001", 200, lambda: clock2.t > 1001))  # cancelled while collecting
        self.assertEqual(air2.deleted, [1])

    def test_dc_stops_waiting_once_results_stop(self):
        clock = Clock()

        class Arriving(FakeAirDC):
            def results(self, i, count=200):
                n = sum(1 for at in self.arrive if clock.t >= 1000 + at)
                return [Result("r%d" % k, "A 001.cbz", 10, "T%d" % k, 1, 1) for k in range(n)][:count]
        for arrive, limit, waited, found in (((1.0, 2.0), 200, 3.5, 2), ((1.0, 2.2, 3.4), 200, 5.0, 3), ((), 200, 5.0, 0),
                                             ((4.9,), 200, 5.0, 1), ((0.5, 0.5), 2, 5.0, 2)):
            clock.t = 1000.0
            air = Arriving(clock)
            air.arrive = arrive
            b = make(air, clock).search("A 001", limit, lambda: False)
            self.assertEqual((clock.t - 1000, len(b.hits)), (waited, found), arrive)

    def test_dc_release_deletes_instance(self):
        clock = Clock()
        air = FakeAirDC(clock)
        dc = make(air, clock)
        dc.release(7)
        self.assertEqual(air.deleted, [7])

    def test_dc_progress_by_folder(self):
        clock = Clock()
        air = FakeAirDC(clock)
        air.bundles = lambda: [Bundle(1, "X.cbz", P("q:\\stage\\i1\\X.cbz"), "downloading", 0.5, None),
                               Bundle(2, "Y", P("q:\\stage\\i2\\Y\\"), "failed", 0.1, "disk full")]
        got = make(air, clock).progress()
        self.assertEqual(got[os.path.normcase(P("q:\\stage\\i1"))], Progress("downloading", 0.5, None))
        self.assertEqual(got[os.path.normcase(P("q:\\stage\\i2"))], Progress("failed", 0.1, "disk full"))

    def test_dc_download_passes_instance_and_result(self):
        clock = Clock()
        air = FakeAirDC(clock)
        got = []
        air.download = lambda inst, res, target: got.append((inst, res, target))
        make(air, clock).download(Hit("dc", "4:r9", "n", 1), P("q:\\stage\\i1\\"))
        self.assertEqual(got, [(4, "r9", P("q:\\stage\\i1\\"))])

    def test_dc_status(self):
        clock = Clock()
        air = FakeAirDC(clock)
        air.st = "no_hubs"
        self.assertEqual(make(air, clock).status(), "no_hubs")

    def test_airdc_error_is_a_source_error(self):
        e = AirDCError("expired", "gone")
        self.assertIsInstance(e, SourceError)
        self.assertEqual((e.kind, str(e)), ("expired", "gone"))
        self.assertEqual(Hit("easynews", "abc", "n", 1).rid, "easynews:abc")

    def test_hit_mirrors_and_pack_default_empty(self):
        h = Hit("getcomics", "1-0", "n.zip", 1, mirrors=("b",), pack=(1, 6))
        self.assertEqual((h.mirrors, h.pack), (("b",), (1, 6)))
        self.assertEqual((Hit("dc", "x", "n", 1).mirrors, Hit("dc", "x", "n", 1).pack), ((), None))


if __name__ == "__main__":
    unittest.main()
