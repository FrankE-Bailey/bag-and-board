import os
import tempfile
import threading
import unittest

import store


class TestMemo(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = os.path.join(self.tmp.name, "app.db")
        store.open_db(self.db).close()
        self.calls = 0

    def count(self):
        self.calls += 1
        return self.calls

    def watch(self):
        store.watch(self.db)
        self.addCleanup(store.unwatch, self.db)

    def change(self, key="k"):
        c = store.open_db(self.db)
        with c:
            c.execute("insert or replace into meta (key, value) values (?, '1')", (key,))
        c.close()

    def test_an_unwatched_database_is_asked_every_time(self):
        self.assertEqual([store.remembered(self.db, "a", self.count) for _ in range(3)], [1, 2, 3])

    def test_an_answer_is_kept_until_the_database_changes(self):
        self.watch()
        self.assertEqual([store.remembered(self.db, "a", self.count) for _ in range(3)], [1, 1, 1])
        self.change()
        self.assertEqual([store.remembered(self.db, "a", self.count) for _ in range(3)], [2, 2, 2])

    def test_reading_the_database_is_no_change(self):
        self.watch()
        store.remembered(self.db, "a", self.count)
        c = store.open_db(self.db)
        c.execute("select * from meta").fetchall()
        c.close()
        self.assertEqual(store.remembered(self.db, "a", self.count), 1)

    def test_each_question_has_its_own_answer(self):
        self.watch()
        self.assertEqual(store.remembered(self.db, ("a", 1), lambda: "one"), "one")
        self.assertEqual(store.remembered(self.db, ("a", 2), lambda: "two"), "two")

    def test_a_change_made_while_it_was_being_worked_out_isnt_missed(self):
        self.watch()

        def slow():
            self.change()
            return self.count()
        self.assertEqual(store.remembered(self.db, "a", slow), 1)
        self.assertEqual(store.remembered(self.db, "a", self.count), 2)

    def test_many_asking_at_once_work_it_out_once(self):
        self.watch()
        go, out = threading.Event(), []

        def slow():
            go.wait(5)
            return self.count()
        ts = [threading.Thread(target=lambda: out.append(store.remembered(self.db, "a", slow))) for _ in range(5)]
        [t.start() for t in ts]
        go.set()
        [t.join(10) for t in ts]
        self.assertEqual(out, [1] * 5)

    def test_a_failure_isnt_kept(self):
        self.watch()
        with self.assertRaises(ValueError):
            store.remembered(self.db, "a", lambda: int("x"))
        self.assertEqual(store.remembered(self.db, "a", self.count), 1)

    def test_an_answer_that_ages_is_asked_again(self):
        self.watch()
        now = [0]
        ask = lambda: store.remembered(self.db, "a", self.count, lasts=60, clock=lambda: now[0])  # noqa: E731
        self.assertEqual([ask(), ask()], [1, 1])
        now[0] = 61
        self.assertEqual(ask(), 2)


if __name__ == "__main__":
    unittest.main()
