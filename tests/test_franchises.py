import json
import os
import re
import tempfile
import unittest

import catalogue
import franchises
import store
from franchises import FranchiseError, Rules, load, norm

CASES = [  # title, publisher, year, ids expected in any order
    ("Star Trek/Green Lantern", "IDW Publishing", "2015", {"star-trek", "green-lantern"}),
    ("Darth Vader", "Marvel", "2015", {"star-wars"}),
    ("Avengers Vs. X-Men", "Marvel", "2012", {"avengers", "x-men"}),
    ("Detective Comics", "DC Comics", "1937", {"batman"}),
    ("Justice League", "DC Comics", "2011", {"justice-league"}),
    ("Flashpoint", "DC Comics", "2011", {"the-flash"}),
    ("Flashpoint: Batman Knight of Vengeance", "DC Comics", "2011", {"batman"}),
    ("Deathstroke the Terminator", "DC Comics", "1991", {"teen-titans"}),
    ("Captain Marvel", "Marvel", "2012", {"captain-marvel-ms-marvel"}),
    ("Captain Marvel Adventures", "Fawcett", "1941", {"shazam"}),
    ("The Sandman", "DC Comics", "1974", set()),
    ("The Sandman", "DC Comics", "1989", {"the-sandman-universe"}),
    ("G.I. Joe", "Ziff-Davis", "1950", set()),
    ("G.I. Joe: A Real American Hero", "Marvel", "1982", {"gi-joe"}),
    ("Transformers", "IDW Publishing", "2023", {"transformers"}),
    ("Alien Worlds", "Pacific", "1982", set()),
    ("Gunslinger Girl", "ADV Manga", "2003", set()),
    ("Angel Catbird", "Dark Horse Comics", "2016", set()),
    ("Penguin Dreams and Stranger Things", "Little, Brown", "1985", set()),
    ("Dracula", "Dell", "1962", set()),  # a classic: ships switched off
    ("Star Trek/Green Lantern", None, None, {"star-trek", "green-lantern"}),  # nothing known but the title
    ("Captain Marvel", None, None, set()),  # needs its publisher to tell the two apart
]


class TestMatcher(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rules = load()

    def test_cases(self):
        for title, publisher, year, want in CASES:
            with self.subTest(title=title, publisher=publisher, year=year):
                self.assertEqual(set(self.rules.match(title, publisher, year)), want)

    def test_list_is_sound(self):
        e = self.rules.entries
        ids = [f["id"] for f in e]
        self.assertEqual((len(ids), len(set(ids))), (231, 231))
        self.assertTrue(all(re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", i) and i != "none" for i in ids))
        self.assertEqual(len({franchises.same_name(f["name"]) for f in e}), 231)
        self.assertEqual({f["kind"] for f in e}, {"franchise", "hero"})
        self.assertEqual(sum(f["kind"] == "hero" for f in e), 44)
        self.assertEqual(sum(not f["on"] for f in e), 6)
        self.assertEqual([f["id"] for f in e if not (f["words"] or f["starts"] or f["exact"])], [])

    def test_norm(self):
        self.assertEqual(norm("Élektra & the X-Men's"), "elektra and the x mens")

    def test_odd_input(self):
        for args in (("", None, None), (None, None, "abcd"), ("★", "", 0)):
            self.assertEqual(self.rules.match(*args), [])

    def test_bad_files(self):
        entry = {"id": "x", "name": "X", "kind": "hero", "words": ["x"]}
        with tempfile.TemporaryDirectory() as t:
            with self.assertRaises(FranchiseError):
                load(os.path.join(t, "missing.json"))
            p = os.path.join(t, "list.json")
            for text in ("{", "[]", "{}", '{"franchises": []}', '{"franchises": [{"name": "x"}]}', '{"franchises": [3]}',
                         json.dumps({"franchises": [dict(entry, words=3)]}),
                         json.dumps({"franchises": [dict(entry, kind="odd")]}),
                         json.dumps({"franchises": [entry, entry]})):
                with self.subTest(text=text), open(p, "w", encoding="utf-8") as f:
                    f.write(text)
                    f.flush()
                    self.assertRaises(FranchiseError, load, p)
            with open(p, "w", encoding="utf-8") as f:
                json.dump({"franchises": [entry]}, f)
            self.assertEqual(load(p).match("The X", None, None), ["x"])


class TestSorting(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cat = catalogue.Catalogue(os.path.join(self.tmp.name, "app.db"))
        self.rules = load()
        self.cat.sync_franchises(self.rules)

    def sql(self, q, *args):
        c = store.open_db(self.cat.path)
        try:
            with c:
                return c.execute(q, args).fetchall()
        finally:
            c.close()

    def add(self, cid, name, year=None, publisher=None):
        self.cat.add_series(cid, name, year, publisher, None, None)

    def hand(self, cid, fid, how):
        self.sql("insert or replace into franchise_series (franchise_id, comic_id, how) values (?, ?, ?)", fid, cid, how)

    def ids(self, cid):
        row = next(r for r in self.cat.shelf("2026-12-27", True) if r["comic_id"] == cid)
        return {f["id"] for f in row["franchises"]}

    def without(self, *ids, **renamed):
        """The shipped list with some entries dropped or renamed."""
        return Rules([dict(id=i["id"], name=renamed.get(i["id"].replace("-", "_"), i["name"]), kind=i["kind"], on=i["on"],
                           words=i["words"]) for i in self.rules.entries if i["id"] not in ids])

    def test_added_series_is_sorted(self):
        self.add("1", "Star Trek", "1967", "Gold Key")
        self.assertEqual(self.ids("1"), {"star-trek"})
        row = self.cat.shelf("2026-12-27", True)[0]
        self.assertEqual(row["franchises"], [{"id": "star-trek", "name": "Star Trek", "kind": "franchise"}])

    def test_imported_series_are_sorted(self):
        base = dict(location=None, have=0, total=0, volume=None, status="Active", cover_url=None, format="issues")
        self.cat.import_series([dict(base, comic_id="1", name="Batman", year="1940", publisher="DC Comics"),
                                dict(base, comic_id="2", name="Saga", year="2012", publisher="Image")], [])
        self.assertEqual((self.ids("1"), self.ids("2")), ({"batman"}, set()))

    def test_name_publisher_and_year_edits_resort(self):
        self.add("1", "Star Trek", "1967", "Gold Key")
        changes = self.cat.set_series_fields("1", {"name": "Saga"})
        self.assertEqual(self.ids("1"), set())
        self.cat.revert_edits(changes)
        self.assertEqual(self.ids("1"), {"star-trek"})
        self.add("2", "The Sandman", "1989", "DC Comics")
        self.cat.set_series_fields("2", {"year": "1974"})
        self.assertEqual(self.ids("2"), set())
        self.add("3", "Captain Marvel", "2012", "Marvel")
        self.cat.set_series_fields("3", {"publisher": "DC Comics"})
        self.assertNotIn("captain-marvel-ms-marvel", self.ids("3"))

    def test_hand_rows_win(self):
        self.add("1", "Star Trek", "1967", "Gold Key")
        self.hand("1", "star-trek", "removed")
        self.hand("1", "batman", "added")
        self.cat.set_series_fields("1", {"name": "Star Trek: Year Five"})
        self.assertEqual(self.ids("1"), {"batman"})
        self.cat.sync_franchises(self.rules)
        self.assertEqual(self.ids("1"), {"batman"})

    def test_sync_applies_a_new_list(self):
        self.add("1", "Star Trek", "1967", "Gold Key")
        self.add("2", "Saga", "2012", "Image")
        self.add("3", "Doctor Who", "2010", "IDW Publishing")
        self.hand("2", "star-trek", "added")
        self.cat.sync_franchises(self.without("star-trek", "doctor-who"))
        self.assertEqual([self.ids(i) for i in "123"], [set(), {"star-trek"}, set()])
        self.assertEqual(self.sql("select id from franchises where id in ('star-trek', 'doctor-who')"), [("star-trek",)])
        self.cat.sync_franchises(self.without(star_trek="Trek"))
        self.assertEqual([self.ids(i) for i in "123"], [{"star-trek"}, {"star-trek"}, {"doctor-who"}])
        self.assertEqual(self.sql("select name from franchises where id = 'star-trek'"), [("Trek",)])
        self.assertEqual(self.sql("select how from franchise_series where comic_id = '2'"), [("added",)])

    def test_a_removal_outlives_an_update_that_drops_the_franchise(self):
        self.add("1", "Star Trek", "1967", "Gold Key")
        self.hand("1", "star-trek", "removed")
        self.cat.sync_franchises(self.without("star-trek"))
        self.cat.sync_franchises(self.rules)
        self.assertEqual(self.ids("1"), set())

    def test_sync_keeps_own(self):
        self.add("1", "Moomin", "2006", "Drawn & Quarterly")
        self.sql("insert into franchises (id, name, kind, source) values ('own-1', 'Moomin', 'franchise', 'own')")
        self.hand("1", "own-1", "added")
        self.cat.sync_franchises(self.rules)
        self.assertEqual(self.ids("1"), {"own-1"})

    def test_switched_off_is_not_sorted_but_can_be_added(self):
        self.add("1", "Dracula", "1962", "Dell")
        self.assertEqual(self.ids("1"), set())
        self.hand("1", "dracula", "added")
        self.assertEqual(self.ids("1"), {"dracula"})

    def test_no_rules_then_rules(self):
        cat = self.cat = catalogue.Catalogue(os.path.join(self.tmp.name, "other.db"))
        self.add("1", "Star Trek", "1967", "Gold Key")
        self.assertEqual(self.ids("1"), set())
        cat.sync_franchises(self.rules)
        self.assertEqual(self.ids("1"), {"star-trek"})

    def test_second_sync_writes_nothing(self):
        self.add("1", "Star Trek", "1967", "Gold Key")
        c = store.open_db(self.cat.path)
        try:
            franchises.sync(c, self.rules)
            self.assertEqual(c.total_changes, 0)
        finally:
            c.close()

    def test_remove_and_return(self):
        for remove in (self.cat.remove_series, lambda cid: self.cat.remove_series_many([cid])):
            self.add("1", "Star Trek/Green Lantern", "2015", "IDW Publishing")
            self.hand("1", "star-trek", "removed")
            remove("1")
            self.assertEqual(self.sql("select franchise_id, how from franchise_series"), [("star-trek", "removed")])
            self.add("1", "Star Trek/Green Lantern", "2015", "IDW Publishing")
            self.assertEqual(self.ids("1"), {"green-lantern"})
            remove("1")


if __name__ == "__main__":
    unittest.main()
