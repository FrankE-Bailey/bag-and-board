import json
import os
import re
import tempfile
import unittest

import franchises
from franchises import FranchiseError, load, norm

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
            for text in ("{", "[]", "{}", '{"franchises": [{"name": "x"}]}', '{"franchises": [3]}',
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


if __name__ == "__main__":
    unittest.main()
