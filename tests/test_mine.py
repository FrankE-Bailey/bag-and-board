import unittest

import mine
import smart
from reading_lists import ListError
from tests.test_reading_lists import ListsCase


class MineCase(ListsCase):
    def setUp(self):
        super().setUp()
        self.m = mine.Mine(self.path, clock=lambda: self.now[0])

    def q(self, sql, args=()):
        import store
        c = store.open_db(self.path)
        with c:
            c.execute(sql, args)
        c.close()


class TestMine(MineCase):
    def test_stars_tags_and_a_note(self):
        self.assertEqual(self.m.series("10"), {"series": None, "issues": {}})
        self.assertEqual(self.m.keep("10", "101", False, stars=4), {"stars": 4, "tags": [], "note": ""})
        self.m.keep("10", "101", False, tags=[" Space ", "space", "Lent to  Bob", ""])
        self.assertEqual(self.m.keep("10", "101", False, note=" Great \n ending "), {"stars": 4, "tags": ["Space", "Lent to Bob"], "note": "Great \n ending"})
        self.m.keep("10", "", False, stars=5)
        self.assertEqual(self.m.series("10"), {"series": {"stars": 5, "tags": [], "note": ""}, "issues": {"101:0": {"stars": 4, "tags": ["Space", "Lent to Bob"], "note": "Great \n ending"}}})

    def test_taking_them_off(self):
        self.m.keep("10", "101", False, stars=4, tags=["a"], note="n")
        self.assertEqual(self.m.keep("10", "101", False, stars=None, tags=[], note=""), None)
        self.assertEqual(self.m.series("10")["issues"], {})

    def test_tags_in_use(self):
        self.m.keep("10", "101", False, tags=["b", "A"])
        self.m.keep("10", "102", False, tags=["B"])  # the spelling that was there first
        self.assertEqual(self.m.tags(), [{"tag": "A", "count": 1}, {"tag": "b", "count": 2}])

    def test_refuses_nonsense(self):
        for kw in (dict(stars=6), dict(stars=0), dict(stars="4"), dict(stars=True), dict(tags="a"), dict(tags=[1]), dict(tags=["x" * 41]), dict(tags=[str(i) for i in range(31)]),
                   dict(note=5), dict(note="x" * 5001), dict()):
            with self.assertRaises(mine.MineError, msg=str(kw)[:40]):
                self.m.keep("10", "101", False, **kw)
        with self.assertRaises(mine.MineError):
            self.m.keep("10", "999", False, stars=3)
        with self.assertRaises(mine.MineError):
            self.m.keep("99", "", False, stars=3)


class TestSmart(MineCase):
    def setUp(self):
        super().setUp()
        self.q("update series set publisher = 'Image Comics'")
        self.q("insert into reading (comic_id, issue_id, annual, page, pages, finished, updated) values ('10', '101', 0, 21, 22, 1, 5)")
        self.q("insert into cv_entity (kind, entity_id, name) values ('person', '7', 'Fiona Staples')")
        self.q("insert into cv_issue_credit (issue_id, kind, entity_id, role) values ('103', 'person', '7', 'artist')")
        self.q("insert into gcd_keys values ('20', '201', 'Erin', '', 40)")

    def found(self, *rules, **more):
        return [i["issue_id"] for i in self.rl.view(self.rl.create("S", dict(rules=[dict(f=f, v=v, **(n[0] if n else {})) for f, v, *n in rules], **more)))["items"]]

    def test_each_rule(self):
        self.m.keep("10", "101", False, stars=4, tags=["Space"], note="hm")
        self.m.keep("20", "", False, stars=3, tags=["Bikes"])
        for rule, want in ((("have", "have"), ["201", "101"]), (("have", "wanted"), ["102"]), (("have", "skipped"), ["103"]),
                           (("read", "read"), ["101"]), (("read", "unread"), ["201", "102", "103"]), (("read", "begun"), []),
                           (("stars", 4), ["101"]), (("stars", 5), []), (("series_stars", 3), ["201"]), (("tag", "space"), ["101"]), (("tag", "bikes"), ["201"]),
                           (("publisher", "image"), ["201", "101", "102", "103"]), (("series", "girl"), ["201"]), (("series", "100%"), []),
                           (("from", 2015), ["201"]), (("to", 2012), ["101", "102", "103"]), (("who", "staples"), ["103"]), (("key", True), ["201"]), (("note", True), ["101"])):
            self.assertEqual(self.found(rule), want, rule)

    def test_together_any_of_them_and_not(self):
        self.assertEqual(self.found(("series", "saga"), ("have", "wanted")), ["102"])
        self.assertEqual(self.found(("series", "girl"), ("have", "wanted"), any=True), ["201", "102"])
        self.assertEqual(self.found(("series", "saga"), ("have", "have", {"no": True})), ["102", "103"])

    def test_order_and_length(self):
        self.m.keep("10", "103", False, stars=5)
        self.m.keep("20", "201", False, stars=2)
        self.assertEqual(self.found(("from", 1900), order="date"), ["101", "102", "103", "201"])
        self.assertEqual(self.found(("from", 1900), order="stars"), ["103", "201", "101", "102"])
        self.assertEqual(self.found(("from", 1900), order="date", limit=2), ["101", "102"])

    def test_it_keeps_itself_up_to_date(self):
        lid = self.rl.create("Unread", {"rules": [{"f": "read", "v": "unread"}, {"f": "have", "v": "have"}]})
        self.assertEqual([i["issue_id"] for i in self.rl.view(lid)["items"]], ["201"])
        self.q("delete from reading")
        self.assertEqual([i["issue_id"] for i in self.rl.view(lid)["items"]], ["201", "101"])
        v = self.rl.view(lid)["list"]
        self.assertEqual(v["smart"], {"rules": [{"f": "read", "v": "unread"}, {"f": "have", "v": "have"}], "any": False, "order": "series", "limit": smart.MOST})
        self.rl.set_rules(lid, {"rules": [{"f": "have", "v": "wanted"}]})
        self.assertEqual([i["issue_id"] for i in self.rl.view(lid)["items"]], ["102"])
        self.assertEqual([(l["count"], l["have"]) for l in self.rl.lists()], [(1, 0)])

    def test_not_edited_by_hand(self):
        lid, by_hand = self.rl.create("S", {"rules": [{"f": "key", "v": True}]}), self.rl.create("H")
        for act in (lambda: self.rl.add(lid, ["101"]), lambda: self.rl.remove(lid, "201"), lambda: self.rl.move(lid, "201", 0),
                    lambda: self.rl.set_rules(by_hand, {"rules": [{"f": "key", "v": True}]})):
            with self.assertRaises(ListError):
                act()

    def test_a_look_before_keeping_it(self):
        self.assertEqual(self.rl.look({"rules": [{"f": "series", "v": "saga"}]}), {"count": 3, "first": ["Saga #1", "Saga #2", "Saga #3"]})

    def test_refuses_nonsense(self):
        for bad in (None, {}, {"rules": []}, {"rules": [{"f": "nope", "v": 1}]}, {"rules": [{"f": "stars", "v": 9}]}, {"rules": [{"f": "series", "v": " "}]}, {"rules": [{"f": "read", "v": "x"}]},
                    {"rules": [{"f": "from", "v": "2012"}]}, {"rules": [{"f": "key", "v": 1}] * 21}, {"rules": [{"f": "key", "v": True}], "order": "up"},
                    {"rules": [{"f": "key", "v": True}], "limit": 0}, {"rules": "x"}, {"rules": [5]}):
            with self.assertRaises(ListError, msg=str(bad)[:50]):
                self.rl.create("S", bad) if bad is not None else self.rl.look(bad)


if __name__ == "__main__":
    unittest.main()
