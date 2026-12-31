import os
import sqlite3
import unittest

import gcd
import keys
from tests.test_collected import CollectedCase


class TestWords(unittest.TestCase):
    def test_what_a_note_says(self):
        for note, first, more in (("introduction", True, ""), ("Villain, first appearance", True, ""), ("first full appearance", True, "first full appearance"),
                                  ("introduction in furry form", True, "in furry form"), ("first appearance as Ms. Marvel", True, "as Ms. Marvel"),
                                  ("introduction, see notes", True, ""), ("introduction, only as Igor", True, "only as Igor"),
                                  ("introduction, unnamed", True, ""), ("cameo flashback", False, ""), ("", False, ""), (None, False, ""),
                                  ("mentions his introduction to Bob", False, ""), ("introduction, in a dream", False, ""), ("first appearance as a team", False, ""), ("first appearance, flashback", False, "")):
            self.assertEqual(keys.first(note), (first, more), note)


class KeysCase(CollectedCase):
    def setUp(self):
        super().setUp()
        c = sqlite3.connect(self.copy)
        with c:
            c.executescript("""
                create table gcd_character (id integer primary key, name text, disambiguation text, year_first_published integer, deleted integer);
                create table gcd_character_name_detail (id integer primary key, name text, character_id integer, deleted integer);
                create table gcd_story_character (id integer primary key, story_id integer, character_id integer, notes text, deleted integer);
                insert into gcd_character values (1, 'Mystique', 'Raven Darkholme', 2012, 0), (2, 'Raven Darkholme', 'Mystique', null, 0), (3, 'A doorman', '', null, 0),
                    (4, 'Ghus', '', 2011, 0), (5, 'Old Cap', '', 1941, 0), (6, 'Reborn', '', 1941, 0), (7, 'Busy', '', 2011, 0);
                insert into gcd_character_name_detail values (11, 'Mystique', 1, 0), (12, 'Mystik', 1, 0), (21, 'Raven Darkholme', 2, 0), (31, 'A doorman', 3, 0), (41, 'Ghus', 4, 0), (51, 'Old Cap', 5, 0), (61, 'Reborn', 6, 0), (71, 'Busy', 7, 0);
                insert into gcd_issue values (300, 23, '1', '', 40, '2011-02-00', null, '', 0), (301, 23, '2', '', 40, '2011-03-00', null, '', 0), (302, 23, '3', '', 40, '2011-04-00', null, '', 0);
                insert into gcd_story values (30, 300, 19, 20, 0), (31, 301, 19, 20, 0), (32, 302, 19, 20, 0);
                insert into gcd_story_character (story_id, character_id, notes, deleted) values (1, 11, 'introduction', 0), (1, 21, 'introduction', 0), (1, 31, 'introduction', 0),
                    (3, 41, 'first appearance', 1), (5, 41, '', 0), (6, 41, 'villain, first appearance', 0),
                    (6, 51, 'introduction', 0), (3, 61, 'introduction as a ghost', 0),
                    (30, 71, '', 0), (31, 71, '', 0), (32, 71, '', 0), (6, 71, 'introduction', 0);
            """)
            for who, n in ((11, 20), (12, 15), (21, 32), (31, 3), (41, 60), (51, 90), (61, 35), (71, 70)):
                c.executemany("insert into gcd_story_character (story_id, character_id, notes, deleted) values (?, ?, '', 0)", [(9000 + i, who) for i in range(n)])
        c.close()
        self.k = keys.Keys(self.db, self.cat)

    def test_first_appearances_of_someone_who_came_back(self):
        self.assertEqual(self.k.run_once(), 1)
        self.assertEqual(self.k.of("A"), {self.iid(1): ["Mystique"], self.iid(4): ["Ghus"], self.iid(2): ["Reborn (as a ghost)"]})
        # not the doorman, not the same person twice, and not somebody who was around for decades (a slip, or a reprint)

    def test_reads_once_until_something_changes(self):
        self.k.run_once()
        self.assertEqual(self.k.run_once(), 0)
        self.q("delete from gcd_keys_done")
        self.assertEqual(self.k.run_once(), 1)

    def test_all_of_them_best_known_first(self):
        self.k.run_once()
        got = self.k.all()
        self.assertEqual([(x["number"], x["who"], x["have"]) for x in got], [("4", ["Ghus"], False), ("1", ["Mystique"], False), ("2", ["Reborn (as a ghost)"], False)])
        self.assertEqual((got[0]["comic_id"], got[0]["series"], got[0]["year"]), ("A", "Saga", "2012"))

    def test_no_copy_no_keys(self):
        self.cat.settings_set(gcd.SETTING, "")
        self.assertEqual((self.k.run_once(), self.k.of("A"), self.k.all()), (0, {}, []))

    def iid(self, n):
        return self.q("select issue_id from issues where comic_id = 'A' and number = ?", (str(n),))[0][0]


if __name__ == "__main__":
    unittest.main()
