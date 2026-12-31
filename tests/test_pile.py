import random
import unittest

import dashboard
import pile
import reader
from tests.test_opds import OpdsCase


class PileCase(OpdsCase):
    """Saga #1-2 (k101, k102), and series 20 and 30 with an issue each (see test_opds)."""
    def setUp(self):
        super().setUp()
        self.now = [100.0]
        clock = lambda: self.now[0]
        self.state = reader.ReadState(self.path, clock=clock)
        self.p = pile.Pile(self.path, clock=clock)

    def keys(self):
        return [x["key"] for x in self.p.items(self.shelf)]


class TestPile(PileCase):
    def test_in_the_order_they_were_added_each_once(self):
        self.assertEqual(self.p.add([("20", "201", 0), ("10", "102", 0)]), 2)
        self.assertEqual(self.p.add([("20", "201", 0), ("10", "101", 0)]), 1)
        self.assertEqual(self.keys(), ["k201", "k102", "k101"])
        self.p.top("10", "101", 0)
        self.assertEqual(self.keys(), ["k101", "k201", "k102"])
        self.assertTrue(self.p.remove("20", "201", 0))
        self.assertFalse(self.p.remove("20", "201", 0))
        self.assertEqual(self.keys(), ["k101", "k102"])

    def test_read_ones_leave(self):
        self.p.add([("10", "101", 0), ("10", "102", 0)])
        self.now[0] = 200.0
        self.state.save("10", "101", 0, 19, 20)
        self.state.save("10", "102", 0, 4, 20)
        self.assertEqual([(x["key"], x["progress"]) for x in self.p.items(self.shelf)], [("k102", 0.25)])

    def test_one_read_before_can_go_on_to_be_read_again(self):
        self.state.save("10", "101", 0, 19, 20)
        self.now[0] = 200.0
        self.p.add([("10", "101", 0)])
        self.assertEqual([(x["key"], x["progress"]) for x in self.p.items(self.shelf)], [("k101", None)])
        self.now[0] = 300.0
        self.state.save("10", "101", 0, 19, 20)
        self.assertEqual(self.keys(), [])

    def test_an_issue_without_a_file_isnt_shown(self):
        self.p.add([("10", "999", 0)])
        self.assertEqual(self.keys(), [])


class TestNotNow(PileCase):
    def go(self):
        return [x["key"] for x in dashboard.continue_reading(self.state, self.shelf, None, hidden=self.p.hidden())]

    def test_out_of_continue_reading_until_its_opened_again(self):
        self.state.save("10", "101", 0, 3, 20)
        self.state.save("20", "201", 0, 3, 20)
        self.now[0] = 200.0
        self.p.not_now("10")
        self.assertEqual(self.go(), ["k201"])
        self.now[0] = 300.0
        self.state.save("10", "101", 0, 4, 20)
        self.assertEqual(self.go(), ["k101", "k201"])

    def test_undone(self):
        self.state.save("10", "101", 0, 3, 20)
        self.p.not_now("10")
        self.p.not_now("10", undo=True)
        self.assertEqual(self.go(), ["k101"])


class TestSurprise(PileCase):
    def test_the_first_unread_issue_of_a_series_picked_at_random(self):
        got = {self.p.surprise(self.shelf, rng=random.Random(n))["key"] for n in range(40)}
        self.assertIn("k101", got)
        self.assertIn("k201", got)
        self.assertNotIn("k102", got)  # not the middle of a run
        self.state.save("10", "101", 0, 19, 20)
        self.assertEqual(self.p.surprise(self.shelf, ["10"])["key"], "k102")

    def test_only_among_the_series_given(self):
        for n in range(10):
            self.assertEqual(self.p.surprise(self.shelf, ["20"], rng=random.Random(n))["key"], "k201")

    def test_nothing_unread(self):
        self.state.save("20", "201", 0, 19, 20)
        self.assertIsNone(self.p.surprise(self.shelf, ["20"]))
        self.assertIsNone(self.p.surprise(self.shelf, []))


if __name__ == "__main__":
    unittest.main()
