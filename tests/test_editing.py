import os
import tempfile
import unittest

import catalogue
import editing
from editing import EditError, Editor
from franchises import load
from journal import Journal
import store
from tests.fakes import make_fixture_db
from tests.fixture_catalogue import seed
from tests.paths import same_whatever_the_case


class EditorCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = self.tmp.name
        self.root = os.path.join(t, "Comics")
        self.a, self.b = os.path.join(self.root, "Pub", "A"), os.path.join(self.root, "Pub", "B")
        for d in (self.a, self.b, os.path.join(t, "Comics2", "X"), os.path.join(t, "Elsewhere")):
            os.makedirs(d)
        mylar = os.path.join(t, "mylar.db")
        make_fixture_db(mylar)
        self.cat = catalogue.Catalogue(os.path.join(t, "app.db"))
        seed(self.cat, mylar)
        self.sql("update series set location = ? where comic_id = 'A'", self.a)
        self.sql("update series set location = ? where comic_id = 'B'", self.b)
        self.wakes = 0
        self.journal = Journal(self.cat.path, revert=lambda changes: self.ed.revert(changes))
        self.ed = Editor(self.cat, self.journal, lambda: (self.root,), self.wake)

    def tearDown(self):
        self.tmp.cleanup()

    def wake(self):
        self.wakes += 1

    def sql(self, q, *args):
        c = store.open_db(self.cat.path)
        try:
            with c:
                return c.execute(q, args).fetchall()
        finally:
            c.close()

    def status(self, iid, annual=0):
        return self.sql("select status from issues where issue_id = ? and annual = ?", iid, annual)[0][0]

    def refused(self, code, fn, *args):
        with self.assertRaises(EditError) as cm:
            fn(*args)
        self.assertEqual(cm.exception.status, code, str(cm.exception))
        return str(cm.exception)


class TestEditor(EditorCase):
    def test_bulk_skip_is_one_batch(self):
        got = self.ed.set_issues("A", [("a2", 0), ("aa1", 1)], "Skipped")
        self.assertEqual(got["changed"], 2)
        [b] = self.journal.batches()
        self.assertEqual((b["id"], b["kind"], b["title"]), (got["batch"], "edit", "Skipped 2 issues of Series A (2020)"))
        got = self.ed.set_issues("A", [("a2", 0)], "Wanted")
        self.assertEqual(self.journal.batches()[0]["title"], "Wanted 1 issue of Series A (2020)")

    def test_no_change_no_batch(self):
        self.assertEqual(self.ed.set_issues("A", [("a3", 0)], "Skipped"), {"changed": 0, "batch": None})
        self.assertEqual(self.journal.batches(), [])

    def test_first_edit_sets_the_mark(self):
        self.ed.set_issues("A", [("a2", 0)], "Skipped")
        self.assertTrue(self.cat.settings_get("catalogue_edited", False))

    def test_pause_and_resume(self):
        got = self.ed.set_series("A", {"paused": True})
        self.assertTrue(got["series"]["paused"])
        self.assertEqual(self.journal.batches()[0]["title"], "Paused Series A (2020)")
        self.ed.set_series("A", {"paused": False})
        self.assertEqual(self.journal.batches()[0]["title"], "Resumed Series A (2020)")
        self.assertFalse(self.cat.series_detail("A")["paused"])
        self.ed.set_series("A", {"skip_annuals": True})
        self.assertEqual(self.journal.batches()[0]["title"], "Skipping annuals of Series A (2020)")

    def test_rename_and_undo(self):
        got = self.ed.set_series("A", {"name": " Series Alpha ", "year": 2021, "publisher": "Pub A"})
        self.assertEqual((got["series"]["name"], got["series"]["year"]), ("Series Alpha", "2021"))
        self.assertEqual(self.journal.batches()[0]["title"], "Edited Series A (2020): name, start year")
        self.assertEqual(self.journal.undo(got["batch"]), [])
        d = self.cat.series_detail("A")
        self.assertEqual((d["name"], d["year"]), ("Series A", "2020"))

    def test_folder_must_exist_under_a_root(self):
        t = self.tmp.name
        for bad in (os.path.join(self.root, "Pub", "Nope"), os.path.join(t, "Elsewhere"),
                    os.path.join(t, "Comics2", "X"), self.root, ""):
            self.refused(400, self.ed.set_series, "A", {"location": bad})
        new = os.path.join(self.root, "Pub", "A2")
        os.makedirs(new)
        self.assertEqual(self.ed.set_series("A", {"location": new})["series"]["location"], new)

    @same_whatever_the_case
    def test_folder_used_by_another_series_refused(self):
        msg = self.refused(409, self.ed.set_series, "A", {"location": self.b.upper() + os.sep})
        self.assertIn("Series B", msg)
        self.assertEqual(self.cat.series_detail("A")["location"], self.a)
        self.assertEqual(self.ed.set_series("A", {"location": self.a})["batch"], None)  # its own folder: no change

    def test_folder_change_and_its_undo_wake_the_index(self):
        new = os.path.join(self.root, "Pub", "A2")
        os.makedirs(new)
        b = self.ed.set_series("A", {"location": new})["batch"]
        self.assertEqual(self.wakes, 1)
        self.ed.set_series("A", {"paused": True})
        self.assertEqual(self.wakes, 1)
        self.assertEqual(self.journal.undo(b), [])
        self.assertEqual((self.cat.series_detail("A")["location"], self.wakes), (self.a, 2))

    def test_bad_values_refused(self):
        self.refused(400, self.ed.set_issues, "A", [("a2", 0)], "Ignored")
        self.refused(400, self.ed.set_issues, "A", [], "Skipped")
        self.refused(400, self.ed.set_issues, "A", [("zz", 0)], "Skipped")
        self.refused(404, self.ed.set_issues, "nope", [("a2", 0)], "Skipped")
        self.refused(404, self.ed.set_series, "nope", {"paused": True})
        for body in ({"year": "19"}, {"year": 2200}, {"name": "  "}, {"name": "x" * 201}, {"publisher": "p" * 101},
                     {"have": 3}, {}, {"paused": "yes"}, {"paused": True, "name": "X"}):
            self.refused(400, self.ed.set_series, "A", body)
        self.assertEqual(self.journal.batches(), [])
        self.ed.set_series("A", {"year": ""})
        self.assertIsNone(self.cat.series_detail("A")["year"])


class TestAtomicAndBatched(EditorCase):
    def test_edit_and_its_history_are_one_write(self):
        self.sql("drop table journal")  # the history can't be written: the edit mustn't land either
        with self.assertRaises(Exception):
            self.ed.set_issues("A", [("a2", 0)], "Skipped")
        self.assertEqual(self.status("a2"), "Wanted")
        self.assertFalse(self.cat.settings_get("catalogue_edited", False))
        self.assertEqual(self.sql("select count(*) from journal_batches")[0][0], 0)

    def test_undoing_a_big_bulk_edit_is_one_transaction(self):
        from unittest import mock
        c = store.open_db(self.cat.path)
        with c:
            c.executemany("insert into issues (issue_id, comic_id, series_name, number, int_number, status, annual, "
                          "deleted, source) values (?, 'A', 'Series A', ?, ?, 'Wanted', 0, 0, 'mylar')",
                          [("x%d" % n, str(100 + n), (100 + n) * 1000) for n in range(300)])
        c.close()
        b = self.ed.set_issues("A", [("x%d" % n, 0) for n in range(300)], "Skipped")["batch"]
        with mock.patch.object(store, "open_db", wraps=store.open_db) as opened:
            self.assertEqual(self.journal.undo(b), [])
        self.assertLessEqual(opened.call_count, 6)
        self.assertEqual(self.sql("select count(*) from issues where issue_id like 'x%' and status = 'Wanted'")[0][0],
                         300)


class TestFormatAndTrades(EditorCase):
    def fmt(self):
        return tuple(self.sql("select format, format_source, trades from series where comic_id = 'A'")[0])

    def test_format_edit_and_undo(self):
        before = self.fmt()
        got = self.ed.set_series("A", {"format": "trade"})
        self.assertEqual(self.fmt()[:2], ("trade", "you"))
        self.assertEqual(got["series"]["format"], "trade")
        [b] = self.journal.batches()
        self.assertEqual(b["title"], "Edited Series A (2020): format")
        self.assertEqual(self.journal.undo(got["batch"]), [])
        self.assertEqual(self.fmt(), before)

    def test_trades_setting_and_undo(self):
        got = self.ed.set_series("A", {"trades": "collect"})
        self.assertEqual(self.journal.batches()[0]["title"], "Trades collected for Series A (2020)")
        self.ed.set_series("A", {"trades": "off"})
        self.assertEqual(self.journal.batches()[0]["title"], "Trades off for Series A (2020)")
        self.ed.set_series("A", {"trades": "show"})
        self.assertEqual(self.journal.batches()[0]["title"], "Trades shown for Series A (2020)")
        self.journal.undo(self.journal.batches()[0]["id"])
        self.assertEqual(self.fmt()[2], "off")
        self.assertEqual(got["series"]["trades"], "collect")

    def test_bad_values(self):
        self.assertIn("Format must be one of", self.refused(400, self.ed.set_series, "A", {"format": "comic"}))
        self.refused(400, self.ed.set_series, "A", {"trades": "maybe"})
        self.refused(400, self.ed.set_series, "A", {"trades": True})


class TestFranchises(EditorCase):
    def setUp(self):
        super().setUp()
        self.cat.set_series_fields("A", {"name": "Star Trek", "publisher": "IDW Publishing"})
        self.cat.sync_franchises(load())
        self.label = self.cat.series_label("A")

    def ids(self, cid):
        row = next(r for r in self.cat.shelf("2026-12-27", True) if r["comic_id"] == cid)
        return {f["id"] for f in row["franchises"]}

    def how(self, cid, fid):
        r = self.sql("select how from franchise_series where comic_id = ? and franchise_id = ?", cid, fid)
        return r[0][0] if r else None

    def edit(self, cid="A", **body):
        return self.ed.set_franchises(cid, body)

    def test_franchise_add_remove_undo(self):
        r = self.edit(remove=["star-trek"], add=["batman"])
        self.assertEqual((self.ids("A"), r["changed"]), ({"batman"}, 2))
        b = self.journal.batches()[0]
        self.assertEqual((b["id"], b["title"]),
                         (r["batch"], "Edited franchises of %s: added Batman, removed Star Trek" % self.label))
        self.assertEqual(self.journal.undo(r["batch"]), [])
        self.assertEqual((self.ids("A"), self.how("A", "star-trek"), self.how("A", "batman")), ({"star-trek"}, "auto", None))

    def test_nothing_to_change(self):
        self.assertEqual(self.edit(add=["star-trek"], remove=["batman"]), {"changed": 0, "batch": None})
        self.assertEqual((self.how("A", "star-trek"), self.how("A", "batman")), ("auto", None))

    def test_readding_a_removed_one(self):
        self.edit(remove=["star-trek"])
        self.edit(add=["star-trek"])
        self.assertEqual(self.how("A", "star-trek"), "added")

    def test_new_franchise(self):
        r = self.edit(create={"name": "  Moomin ", "kind": "franchise"})
        own = self.sql("select id, name, kind, source from franchises where source = 'own'")
        self.assertEqual([o[1:] for o in own], [("Moomin", "franchise", "own")])
        self.assertTrue(own[0][0].startswith("own-"))
        self.assertEqual(self.ids("A"), {"star-trek", own[0][0]})
        listed = {f["id"]: f for f in self.cat.franchise_list()}
        self.assertEqual((len(listed), listed[own[0][0]]["count"], listed["batman"]["count"]), (232, 1, 0))
        self.assertEqual(self.journal.undo(r["batch"]), [])
        self.assertEqual(self.ids("A"), {"star-trek"})
        self.assertEqual(self.sql("select 1 from franchises where source = 'own'"), [])

    def test_new_name_that_exists(self):
        self.edit("B", create={"name": "star trek", "kind": "hero"})
        self.edit("B", create={"name": "Dracula", "kind": "franchise"})  # it ships switched off
        self.assertEqual(self.ids("B"), {"star-trek", "dracula"})
        for name, fid in (("Spiderman", "spider-man"), ("xmen", "x-men"), ("Starwars", "star-wars"), ("Flash", "the-flash"),
                          ("Walking Dead", "the-walking-dead"), ("The Batman", "batman"), ("G.I.Joe", "gi-joe")):
            self.edit("B", create={"name": name, "kind": "hero"})
            self.assertIn(fid, self.ids("B"))
        self.assertEqual(self.sql("select 1 from franchises where source = 'own'"), [])

    def test_new_names_in_another_script_stay_apart(self):
        self.edit(create={"name": "ドラゴンボール", "kind": "franchise"})
        self.edit(create={"name": "ワンピース", "kind": "franchise"})
        self.edit(create={"name": "ドラゴン Z", "kind": "franchise"})
        self.edit(create={"name": "ワンピース Z", "kind": "franchise"})
        self.assertEqual(len(self.ids("A")), 5)

    def test_undo_new_still_used(self):
        r = self.edit(create={"name": "Moomin", "kind": "franchise"})
        own = self.sql("select id from franchises where source = 'own'")[0][0]
        self.edit("B", add=[own])
        self.assertEqual(self.journal.undo(r["batch"]), ["Moomin is used by another series now; kept"])
        self.assertEqual((self.ids("A"), self.ids("B")), ({"star-trek"}, {own}))

    def test_undo_after_a_later_change(self):
        first = self.edit(remove=["star-trek"])
        self.edit(add=["star-trek"])
        self.assertEqual(self.journal.undo(first["batch"]),
                         ["Star Trek on %s has changed since; left as it is" % self.label])
        self.assertEqual(self.ids("A"), {"star-trek"})

    def test_undo_after_going_back_to_the_same_choice(self):
        first, second, third = (self.edit(**{k: ["star-trek"]}) for k in ("remove", "add", "remove"))
        self.assertEqual(len(self.journal.undo(first["batch"])), 1)
        self.assertEqual(self.how("A", "star-trek"), "removed")
        self.assertEqual(self.journal.undo(third["batch"]), [])
        self.assertEqual(self.journal.undo(second["batch"]), [])
        self.assertEqual(self.how("A", "star-trek"), "removed")

    def test_undo_sorts_a_renamed_series_again(self):
        r = self.edit(remove=["star-trek"])
        self.cat.set_series_fields("A", {"name": "Saga"})
        self.assertEqual(self.journal.undo(r["batch"]), [])
        self.assertEqual(self.ids("A"), set())
        r = self.edit(add=["star-trek"])
        self.cat.set_series_fields("A", {"name": "Star Trek"})
        self.assertEqual(self.journal.undo(r["batch"]), [])
        self.assertEqual((self.ids("A"), self.how("A", "star-trek")), ({"star-trek"}, "auto"))

    def test_undo_new_after_taking_the_series_out(self):
        r = self.edit(create={"name": "Moomin", "kind": "franchise"})
        own = self.sql("select id from franchises where source = 'own'")[0][0]
        self.edit(remove=[own])
        self.assertEqual(self.journal.undo(r["batch"]),
                         ["Moomin on %s has changed since; left as it is" % self.label])
        self.assertEqual(self.sql("select 1 from franchises where source = 'own'"), [])

    def test_undo_when_the_list_dropped_it(self):
        r = self.edit(remove=["star-trek"])
        self.sql("delete from franchises where id = 'star-trek'")
        self.assertEqual(len(self.journal.undo(r["batch"])), 1)

    def test_refusals(self):
        new = lambda name, kind="franchise": {"create": {"name": name, "kind": kind}}
        for body in ({}, [], {"odd": []}, {"add": ["nope"]}, {"remove": ["nope"]}, {"add": "batman"}, {"add": [3]},
                     {"add": ["batman"], "remove": ["batman"]}, new("  "), new("x" * 61), new("X", "brand"), new(3),
                     {"create": {"name": "X"}}, {"create": "X"},
                     dict(new("Star Trek"), remove=["star-trek"])):
            with self.subTest(body=body), self.assertRaises(EditError) as e:
                self.ed.set_franchises("A", body)
            self.assertEqual(e.exception.status, 400)
        with self.assertRaises(EditError) as e:
            self.edit("nope", add=["batman"])
        self.assertEqual(e.exception.status, 404)
        self.assertEqual((self.ids("A"), self.journal.batches()), ({"star-trek"}, []))

    def last_title(self):
        return self.journal.batches()[0]["title"]

    def test_edit_a_franchise(self):
        r = self.ed.edit_franchise("star-trek", {"name": "  Trek "})
        self.assertEqual((r["changed"], self.last_title()), (1, "Renamed Star Trek to Trek"))
        self.ed.edit_franchise("star-trek", {"name": "Star Trek"})
        self.assertEqual(self.last_title(), "Renamed Trek to Star Trek")
        r = self.ed.edit_franchise("star-trek", {"on": False})
        self.assertEqual(self.last_title(), "Switched off Star Trek")
        self.assertEqual(self.ids("A"), set())
        self.assertEqual(self.journal.undo(r["batch"]), [])
        self.assertEqual(self.ids("A"), {"star-trek"})
        self.assertEqual(self.ed.edit_franchise("star-trek", {"on": True}), {"changed": 0, "batch": None})

    def test_control_characters_are_dropped_from_a_name(self):
        self.ed.edit_franchise("star-trek", {"name": "Tr\x08e\x00k"})  # they would break the reading apps' feeds
        self.assertEqual(self.sql("select given_name from franchises where id = 'star-trek'"), [("Trek",)])

    def test_edit_several_things_at_once(self):
        self.edit(create={"name": "Moomin", "kind": "franchise"})
        own = self.sql("select id from franchises where source = 'own'")[0][0]
        r = self.ed.edit_franchise(own, {"name": "Moomins", "on": False, "words": [" Moomin ", "Moomin", "Snufkin"]})
        self.assertEqual((r["changed"], self.last_title()),
                         (3, "Renamed Moomin to Moomins; Switched off Moomins; Changed the title words of Moomins"))
        self.assertEqual(self.sql("select words from franchises where id = ?", own), [('["Moomin", "Snufkin"]',)])
        self.assertEqual(self.journal.undo(r["batch"]), [])
        self.assertEqual(self.sql("select given_name, switched, words, edits from franchises where id = ?", own),
                         [(None, None, "[]", "{}")])

    def test_edit_a_franchise_errors(self):
        for body in (None, {}, [], {"kind": "hero"}, {"name": 3}, {"name": " "}, {"name": "x" * 61}, {"on": 1}, {"on": None},
                     {"words": "x"}, {"words": [3]}, {"words": [""]}, {"words": ["x" * 61]},
                     {"words": ["w%d" % n for n in range(21)]}, {"words": ["x"]}, {"name": "Star Wars"}):
            with self.subTest(body=body), self.assertRaises(EditError) as e:
                self.ed.edit_franchise("star-trek", body)
            self.assertEqual(e.exception.status, 400)
        with self.assertRaises(EditError) as e:
            self.ed.edit_franchise("nope", {"on": False})
        self.assertEqual(e.exception.status, 404)


class TestLanguage(EditorCase):
    def test_set_carried_to_searches_and_undone(self):
        got = self.ed.set_series("A", {"language": "French"})
        self.assertEqual(got["series"]["language"], "French")
        self.assertEqual({i.get("language") for i in self.cat.missing_issues("A", "all", True, "2026-01-01")}, {"French"})
        self.assertEqual(self.cat.filing_info("A", "a2", 0)["language"], "French")
        self.assertIn("language", self.journal.batches()[0]["title"])
        self.assertEqual({r[0]: r[4] for r in self.cat.index_inputs()[0]}["A"], "French")
        self.journal.undo(got["batch"])
        self.assertIsNone(self.cat.series_detail("A")["language"])

    def test_back_to_the_settings_and_refused(self):
        self.ed.set_series("A", {"language": "French"})
        self.assertIsNone(self.ed.set_series("A", {"language": ""})["series"]["language"])
        for bad in ("Klingon", 3, ["French"]):
            self.refused(400, self.ed.set_series, "A", {"language": bad})


class TestOtherNames(EditorCase):
    def names(self):
        return self.cat.series_detail("A")["alt_names"]

    def test_set_carried_to_searches_and_undone(self):
        got = self.ed.set_series("A", {"alt_names": [" Series  Alpha ", "series alpha", "S\u00e9rie A"]})
        self.assertEqual(self.names(), ["Series Alpha", "S\u00e9rie A"])
        by = {i["issue_id"]: i.get("aliases") for i in self.cat.missing_issues("A", "all", True, "2026-01-01")}
        self.assertEqual(by["a2"], ["Series Alpha", "S\u00e9rie A"])
        self.assertEqual(by["aa1"], ["Series Alpha Annual", "S\u00e9rie A Annual"])
        self.assertEqual(self.cat.filing_info("A", "a2", 0)["aliases"], ["Series Alpha", "S\u00e9rie A"])
        self.assertIn("other names", self.journal.batches()[0]["title"])
        self.journal.undo(got["batch"])
        self.assertEqual(self.names(), [])

    def test_refused(self):
        for bad in ("x", [""], [1], ["n%d" % i for i in range(11)], ["x" * 201]):
            self.refused(400, self.ed.set_series, "A", {"alt_names": bad})
