import unittest

import warm


class TestWarm(unittest.TestCase):
    def setUp(self):
        self.version, self.now, self.done = 1, 0.0, []
        self.w = warm.Warm(lambda: self.version, [lambda: self.done.append("a"), lambda: self.done.append("b")],
                           quiet=15, clock=lambda: self.now)

    def look(self, at, version=None):
        self.now, self.version = at, version or self.version
        self.w.look()

    def test_ready_at_the_start_and_again_once_changes_have_settled(self):
        self.look(0)
        self.assertEqual(self.done, ["a", "b"])  # at once: nothing is ready yet
        self.look(5)
        self.assertEqual(len(self.done), 2)
        for at, v in ((10, 2), (20, 3), (30, 4), (40, 4)):  # still changing: it would only be done again
            self.look(at, v)
        self.assertEqual(len(self.done), 2)
        self.look(46)
        self.assertEqual(len(self.done), 4)
        self.look(90)
        self.assertEqual(len(self.done), 4)

    def test_one_that_fails_doesnt_stop_the_rest(self):
        def bad():
            raise ValueError("no")
        self.w.jobs.insert(0, bad)
        with self.assertLogs("mylar-airdcpp", "WARNING"):
            self.look(0)
        self.assertEqual(self.done, ["a", "b"])


if __name__ == "__main__":
    unittest.main()
