import os
import tempfile
import unittest
import unittest.mock

import catalogue
import credits
import store

MOORE = {"id": 40439, "name": "Alan Moore", "role": "Writer, Artist"}


class CreditRowsTest(unittest.TestCase):
    def test_roles_split_and_lowercased(self):
        self.assertEqual(credits.credit_rows({"person_credits": [MOORE]}),
                         [("person", "40439", "artist"), ("person", "40439", "writer")])

    def test_split_roles_blank(self):
        self.assertEqual(credits.split_roles(None), [""])
        self.assertEqual(credits.split_roles(""), [""])
        self.assertEqual(credits.split_roles(" Writer ,, Inker "), ["writer", "inker"])

    def test_non_person_role_blank(self):
        self.assertEqual(credits.credit_rows({"character_credits": [{"id": 1699, "name": "Batman"}]}),
                         [("character", "1699", "")])

    def test_all_kinds(self):
        d = {k: [{"id": i + 1, "name": "n%d" % i}] for i, k in enumerate(credits.LISTS)}
        rows = credits.credit_rows(d)
        self.assertEqual(sorted(r[0] for r in rows),
                         sorted(["person", "character", "team", "location", "concept", "object", "arc"]))
        self.assertIn(("arc", "7", ""), rows)
        self.assertEqual(len(credits.names(d)), 7)
        self.assertIn(("arc", "7", "n6"), credits.names(d))

    def test_duplicate_credit_once(self):
        self.assertEqual(len(credits.credit_rows({"person_credits": [MOORE, MOORE]})), 2)

    def test_odd_shapes(self):
        d = {"person_credits": None, "team_credits": {"id": 5, "name": "JLA"},
             "character_credits": [{"name": "no id"}, "junk"]}
        self.assertEqual(credits.credit_rows(d), [("team", "5", "")])
        self.assertEqual(credits.names(d), [("team", "5", "JLA")])
        self.assertEqual(credits.as_list([{"a": 1}, 2]), [{"a": 1}])
        self.assertEqual(credits.as_list({"a": 1}), [{"a": 1}])
        self.assertEqual(credits.as_list("x"), [])

    def test_first_rows(self):
        self.assertEqual(credits.first_rows({"first_appearance_characters": [{"id": 1699}],
                                             "first_appearance_storyarcs": [{"id": 55}]}),
                         [("arc", "55"), ("character", "1699")])
        self.assertEqual(credits.FIRSTS["first_appearance_storyarcs"], "arc")
        self.assertEqual(len(credits.FIRSTS), 6)

    def test_first_rows_odd_shapes(self):
        self.assertEqual(credits.first_rows({"first_appearance_teams": None, "first_appearance_objects": [],
                                             "first_appearance_concepts": {"id": 7}}), [("concept", "7")])
        self.assertEqual(credits.first_rows({"first_appearance_teams": "x", "first_appearance_objects": [None, 3],
                                             "first_appearance_locations": [{"id": None}, {"name": "no id"}]}), [])
        self.assertEqual(credits.first_rows(None), [])
        self.assertEqual(credits.first_rows({"first_appearance_characters": [{"id": 1}, {"id": 1}]}),
                         [("character", "1")])


class CatalogueCreditsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "app.db")
        self.cat = catalogue.Catalogue(self.path)

    def tearDown(self):
        self.tmp.cleanup()

    def sql(self, q, *a):
        c = store.open_db(self.path)
        try:
            return c.execute(q, a).fetchall()
        finally:
            c.close()

    def credit_rows(self, issue="10"):
        return self.sql("select kind, entity_id, role from cv_issue_credit where issue_id = ? order by 1,2,3", issue)

    def test_cache_rebuilds_credits(self):
        self.cat.cache_cv_issue("10", {"person_credits": [MOORE]}, 1.0)
        self.assertEqual(self.credit_rows(), [("person", "40439", "artist"), ("person", "40439", "writer")])
        self.cat.cache_cv_issue("10", {"person_credits": [{"id": 9, "name": "Bob", "role": "Inker"}]}, 2.0)
        self.assertEqual(self.credit_rows(), [("person", "9", "inker")])

    def test_duplicate_person_still_saves(self):
        self.cat.cache_cv_issue("10", {"person_credits": [MOORE, MOORE], "first_appearance_characters": None}, 1.0)
        self.assertEqual(len(self.credit_rows()), 2)
        self.assertEqual(len(self.sql("select 1 from cv_issue_details where issue_id = '10'")), 1)

    def test_rebuild_idempotent(self):
        self.cat.cache_cv_issue("10", {"person_credits": [MOORE]}, 1.0)
        self.cat.cache_cv_issue("11", {"team_credits": [{"id": 5, "name": "JLA"}]}, 1.0)
        self.sql  # noqa
        c = store.open_db(self.path)
        with c:
            c.execute("delete from cv_issue_credit")
        c.close()
        self.assertEqual(self.cat.rebuild_cv_credits(), 2)
        first = self.sql("select * from cv_issue_credit order by 1,2,3,4")
        self.assertEqual(self.cat.rebuild_cv_credits(), 2)
        self.assertEqual(self.sql("select * from cv_issue_credit order by 1,2,3,4"), first)
        self.assertEqual(len(first), 3)

    def test_names_added_not_overwriting(self):
        c = store.open_db(self.path)
        with c:
            c.execute("insert into cv_entity (kind, entity_id, name, fetched_at) values ('person', '40439', 'Fetched Name', 5.0)")
        c.close()
        self.cat.cache_cv_issue("10", {"person_credits": [MOORE], "team_credits": [{"id": 5, "name": "JLA"}]}, 1.0)
        rows = dict(((k, i), (n, f)) for k, i, n, f in
                    self.sql("select kind, entity_id, name, fetched_at from cv_entity"))
        self.assertEqual(rows[("person", "40439")], ("Fetched Name", 5.0))
        self.assertEqual(rows[("team", "5")], ("JLA", None))

    def test_non_string_name_still_saves(self):
        d = {"person_credits": [{"id": 3, "name": {"x": 1}, "role": "Writer"}, {"id": 4, "name": 12}]}
        self.assertEqual(credits.names(d), [("person", "3", None), ("person", "4", "12")])
        self.cat.cache_cv_issue("10", d, 1.0)
        self.assertEqual(len(self.sql("select 1 from cv_issue_details where issue_id = '10'")), 1)
        self.assertEqual(self.credit_rows(), [("person", "3", "writer"), ("person", "4", "")])
        self.assertEqual(self.sql("select name from cv_entity where entity_id = '3'"), [(None,)])

    def test_rebuild_in_batches(self):
        for n in range(450):
            self.cat.cache_cv_issue(str(n), {"character_credits": [{"id": n, "name": "c%d" % n}]}, 1.0)
        c = store.open_db(self.path)
        with c:
            c.execute("delete from cv_issue_credit")
        c.close()
        writes = []
        real = self.cat._write
        self.cat._write = lambda fn: (writes.append(1), real(fn))[1]
        self.assertEqual(self.cat.rebuild_cv_credits(), 450)
        self.assertEqual(len(writes), 3)
        self.assertEqual(self.sql("select count(distinct issue_id) from cv_issue_credit"), [(450,)])

    def test_rebuild_skips_bad_json(self):
        self.cat.cache_cv_issue("10", {"team_credits": [{"id": 5, "name": "JLA"}]}, 1.0)
        c = store.open_db(self.path)
        with c:
            c.execute("update cv_issue_details set json = '{bad'")
        c.close()
        with self.assertLogs("catalogue", "WARNING"):
            self.assertEqual(self.cat.rebuild_cv_credits(), 0)
        self.assertEqual(self.credit_rows(), [("team", "5", "")])


    def firsts(self):
        return self.sql("select kind, entity_id, issue_id, source from cv_first_appearance order by 1,2")

    def test_cache_writes_first_appearances(self):
        self.cat.cache_cv_issue("10", {"first_appearance_characters": [{"id": 1699, "name": "Rorschach"}],
                                       "first_appearance_storyarcs": {"id": 55, "name": "An Arc"}}, 1.0)
        self.assertEqual(self.firsts(), [("arc", "55", "10", "issue"), ("character", "1699", "10", "issue")])
        self.assertEqual(self.sql("select kind, entity_id, name, fetched_at from cv_entity order by 1,2"),
                         [("arc", "55", "An Arc", None), ("character", "1699", "Rorschach", None)])
        self.cat.cache_cv_issue("10", {"first_appearance_characters": [{"id": 1699}]}, 2.0)  # arc no longer listed
        self.assertEqual(self.firsts(), [("character", "1699", "10", "issue")])
        self.assertEqual(self.sql("select name from cv_entity where entity_id = '1699'"), [("Rorschach",)])

    def test_first_rows_odd_shapes_still_saves(self):
        self.cat.cache_cv_issue("10", {"person_credits": [MOORE], "first_appearance_teams": None,
                                       "first_appearance_objects": [], "first_appearance_concepts": {"id": 7}}, 1.0)
        self.assertEqual(len(self.sql("select 1 from cv_issue_details where issue_id = '10'")), 1)
        self.assertEqual(self.firsts(), [("concept", "7", "10", "issue")])
        self.assertEqual(len(self.credit_rows()), 2)
        self.cat.cache_cv_issue("11", {"first_appearance_teams": None, "first_appearance_objects": "junk"}, 1.0)
        self.assertEqual(len(self.sql("select 1 from cv_issue_details where issue_id = '11'")), 1)
        self.assertEqual(self.firsts(), [("concept", "7", "10", "issue")])

    def test_start_up_rebuilds_only_when_the_rules_changed(self):
        self.cat.cache_cv_issue("10", {"person_credits": [MOORE]}, 1.0)
        self.assertEqual(self.cat.refresh_cv_credits(), 1)  # never done with these rules
        writes = []
        real = self.cat._write
        self.cat._write = lambda fn: (writes.append(1), real(fn))[1]
        self.assertEqual(self.cat.refresh_cv_credits(), 0)
        self.assertEqual(writes, [])
        with unittest.mock.patch.object(catalogue, "_credit_rules", lambda: "other rules"):
            self.assertEqual(self.cat.refresh_cv_credits(), 1)
            self.assertEqual(self.cat.refresh_cv_credits(), 0)

    def test_a_rebuild_cut_short_is_done_again(self):
        self.cat.cache_cv_issue("10", {"person_credits": [MOORE]}, 1.0)
        with unittest.mock.patch.object(self.cat, "rebuild_cv_credits", side_effect=catalogue.CatalogueError("busy")):
            with self.assertRaises(catalogue.CatalogueError):
                self.cat.refresh_cv_credits()
        self.assertEqual(self.cat.refresh_cv_credits(), 1)

    def test_rebuild_rewrites_first_appearances(self):
        self.cat.cache_cv_issue("10", {"first_appearance_characters": [{"id": 1}]}, 1.0)
        c = store.open_db(self.path)
        with c:
            c.execute("delete from cv_first_appearance")
        c.close()
        self.cat.rebuild_cv_credits()
        self.assertEqual(self.firsts(), [("character", "1", "10", "issue")])


if __name__ == "__main__":
    unittest.main()
