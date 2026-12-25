"""Removing a series: out of the catalogue, and its files to the Recycle Bin when asked."""
import os
import tempfile
import unittest

from journal import Journal
from remover import RemoveRefused, SeriesRemover


class FakeCat:
    def __init__(self, series):
        self.series, self.removed = series, []

    def series_detail(self, cid):
        return self.series.get(cid)

    def remove_series(self, cid):
        self.removed.append(cid)
        self.series.pop(cid)


class FakeLib:
    def __init__(self, rows):
        self.rows, self.forgot, self.rematched, self.woken = rows, [], [], 0

    def rows_for(self, cid=None):
        return [dict(r) for r in self.rows if cid is None or r["comic_id"] == cid]

    def forget(self, keys):
        self.forgot += list(keys)
        self.rows = [r for r in self.rows if r["key"] not in set(keys)]

    def rematch(self, folder):
        self.rematched.append(folder)

    def wake(self):
        self.woken += 1


class RemoverCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = os.path.join(self.tmp.name, "Comics")
        self.a = os.path.join(self.root, "DC", "Series A")
        self.b = os.path.join(self.root, "DC", "Series B")
        self.rows = []
        self.put("A", self.a, "Series A 001.cbz", "a1")
        self.put("A", self.a, "Series A 002.cbz", "a2")
        self.put("A", os.path.join(self.a, "Variants"), "Series A 001 (Variant).cbz", "a1", variant="Variant")
        self.put("B", self.b, "Series B 001.cbz", "b1")
        self.cat = FakeCat({"A": dict(comic_id="A", name="Series A", year="2020", location=self.a),
                            "B": dict(comic_id="B", name="Series B", year="2021", location=self.b)})
        self.lib = FakeLib(self.rows)
        self.binned, self.stuck = [], set()
        self.journal = Journal(os.path.join(self.tmp.name, "app.db"), recycle=self.recycle)
        self.busy = set()
        self.rm = SeriesRemover(self.cat, self.lib, self.journal, lambda: [self.root], lambda cid: cid in self.busy)

    def tearDown(self):
        self.tmp.cleanup()

    def put(self, cid, folder, name, iid, variant=None, size=1000):
        os.makedirs(folder, exist_ok=True)
        p = os.path.join(folder, name)
        with open(p, "wb") as f:
            f.write(b"x" * size)
        self.rows.append(dict(key=os.path.normcase(p), path=p, size=size, comic_id=cid, issue_id=iid, annual=0,
                              variant=variant))
        return p

    def recycle(self, path):
        if path in self.stuck:
            raise OSError("in use")
        os.remove(path)
        self.binned.append(path)


class TestPreview(RemoverCase):
    def test_counts_the_series_files_and_what_stays(self):
        stray = self.put(None, self.a, "notes 001.cbz", None)
        p = self.rm.preview("A")
        self.assertEqual((p["name"], p["year"], p["folder"], p["files"], p["bytes"]), ("Series A", "2020", self.a, 3, 3000))
        self.assertEqual(p["kept"], [stray])
        self.assertFalse(p["busy"])

    def test_unknown_series(self):
        with self.assertRaises(KeyError):
            self.rm.preview("Z")


class TestRemove(RemoverCase):
    def test_keep_files(self):
        out = self.rm.remove("A", delete_files=False)
        self.assertEqual((out["removed"], out["recycled"], out["problems"]), (True, 0, []))
        self.assertEqual(self.cat.removed, ["A"])
        self.assertEqual(self.binned, [])
        self.assertTrue(os.path.isfile(os.path.join(self.a, "Series A 001.cbz")))
        self.assertIn(self.a, self.lib.rematched)
        [b] = self.journal.batches()
        self.assertEqual((b["kind"], b["title"], [e["op"] for e in b["entries"]]),
                         ("remove", "Removed Series A (2020)", ["remove"]))

    def test_delete_files_recycles_only_this_series_and_empty_folders_go(self):
        out = self.rm.remove("A", delete_files=True)
        self.assertEqual((out["removed"], out["recycled"], out["problems"]), (True, 3, []))
        self.assertEqual(len(self.binned), 3)
        self.assertFalse(os.path.exists(self.a))  # the series folder, its Variants folder too
        self.assertTrue(os.path.isfile(os.path.join(self.b, "Series B 001.cbz")))
        self.assertTrue(os.path.isdir(os.path.join(self.root, "DC")))  # the parent stays
        self.assertEqual(sorted(self.lib.forgot), sorted(r["key"] for r in self.rows if r["comic_id"] == "A"))
        self.assertEqual(self.lib.woken, 1)
        [b] = self.journal.batches()
        self.assertEqual((b["title"], [e["op"] for e in b["entries"]]),
                         ("Removed Series A (2020) and its files", ["recycle", "recycle", "recycle", "remove"]))

    def test_other_files_keep_the_folder(self):
        stray = self.put(None, self.a, "notes 001.cbz", None)
        with open(os.path.join(self.a, "cover.jpg"), "wb") as f:
            f.write(b"j")
        out = self.rm.remove("A", delete_files=True)
        self.assertTrue(out["removed"])
        self.assertTrue(os.path.isfile(stray))
        self.assertEqual(out["kept"], [stray])
        self.assertTrue(os.path.isdir(self.a))
        self.assertFalse(os.path.exists(os.path.join(self.a, "Variants")))

    def test_a_stuck_file_keeps_the_series(self):
        stuck = os.path.join(self.a, "Series A 002.cbz")
        self.stuck.add(stuck)
        out = self.rm.remove("A", delete_files=True)
        self.assertFalse(out["removed"])
        self.assertEqual(out["recycled"], 2)
        self.assertIn("Couldn't send %s to the Recycle Bin: in use" % stuck, out["problems"])
        self.assertEqual(self.cat.removed, [])
        self.assertTrue(os.path.isfile(stuck))
        self.assertNotIn(os.path.normcase(stuck), self.lib.forgot)
        self.assertEqual(len(self.lib.forgot), 2)

    def test_refused_while_downloading(self):
        self.busy.add("A")
        with self.assertRaises(RemoveRefused):
            self.rm.remove("A", delete_files=True)
        self.assertEqual((self.cat.removed, self.binned), ([], []))

    def test_never_touches_a_root_or_outside_it(self):
        out_of_lib = os.path.join(self.tmp.name, "elsewhere")
        os.makedirs(out_of_lib)
        p = self.put("A", out_of_lib, "Series A 003.cbz", "a3")
        self.cat.series["A"]["location"] = self.root
        loose = self.put("A", self.root, "Series A 004.cbz", "a4")
        out = self.rm.remove("A", delete_files=True)
        self.assertFalse(out["removed"])
        self.assertIn("%s isn't inside a library folder; left as it is" % p, out["problems"])
        self.assertEqual(self.binned, [])  # nothing goes when any file is outside the library
        self.assertTrue(os.path.isfile(loose) and os.path.isdir(self.root))

    def test_undo_says_how_to_get_it_back(self):
        self.rm.remove("A", delete_files=True)
        [b] = self.journal.batches()
        problems = self.journal.undo(b["id"])
        self.assertIn("Add Series A (2020) again with Add series", problems)
        self.assertIn("Restore %s from the Recycle Bin" % os.path.join(self.a, "Series A 001.cbz"), problems)


if __name__ == "__main__":
    unittest.main()
