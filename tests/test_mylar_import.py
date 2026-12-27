import os
import sqlite3
import tempfile
import unittest

import catalogue
import mylar_import
import source_set
from activity import Activity
from journal import Journal

CV = "0123456789abcdef0123456789abcdef01234567"  # a made-up key in the ComicVine shape
SAB = "fakesabkey0000"
NZB = "fakeindexerkey1111"


def make_mylar(folder, config=None, db=True):
    """A small Mylar data folder: mylar.db with two series (one paused, one a TPB) and their issues, and config.ini."""
    os.makedirs(folder, exist_ok=True)
    if db:
        c = sqlite3.connect(os.path.join(folder, "mylar.db"))
        c.executescript("""
        create table comics (ComicID text, ComicName text, ComicYear text, ComicPublisher text, Have int, Total int,
                             ComicLocation text, Status text, ComicImageURL text, Type text, ComicVersion text);
        create table issues (IssueID text, ComicID text, ComicName text, Issue_Number text, Int_IssueNumber int,
                             Status text, Location text, IssueDate text, ReleaseDate text, ImageURL text);
        create table annuals (IssueID text, ComicID text, ComicName text, Issue_Number text, Int_IssueNumber int,
                              Status text, Location text, IssueDate text, ReleaseDate text, Deleted int,
                              ReleaseComicName text, ImageURL text);
        insert into comics values
          ('100','Saga','2012','Image',1,2,'Q:\\Comics\\Image\\Saga','Active','https://comicvine.gamespot.com/a/s.jpg',
           '', 'v1'),
          ('200','Old Thing','1990','DC',0,1,'Q:\\Comics\\DC\\Old Thing','Paused',null,'TPB',null);
        insert into issues values
          ('s1','100','Saga','1',1000,'Downloaded','Saga 001.cbz','2012-03-01','2012-03-14',null),
          ('s2','100','Saga','2',2000,'Wanted',null,'2012-04-01','2012-04-11',null),
          ('o1','200','Old Thing','1',1000,'Skipped',null,'1990-01-01','',null);
        insert into annuals values
          ('sa1','100','Saga','1',1000,'Wanted',null,'2013-06-01','',0,'Saga Annual',null);
        """)
        c.commit()
        c.close()
    if config is None:
        config = ("[General]\ndestination_dir = %s\n\n[CV]\ncomicvine_api = %s\n\n[SABnzbd]\nsab_host = localhost:8085\n"
                  "sab_apikey = %s\nsab_category = comics\n\n[Newznab]\nnewznab = True\n"
                  "extra_newznabs = nzb.life, https://api.nzb.life, 1, %s, 7030, 1, 1, "
                  "Old One, https://old.example, 1, oldkey, , 0, 2\n" % (folder, CV, SAB, NZB))
    if config is not False:
        with open(os.path.join(folder, "config.ini"), "w", encoding="utf-8") as f:
            f.write(config)
    return folder


class FakeSources:
    def __init__(self, cat):
        self.cat, self.reloaded = cat, 0

    def settings(self):  # the hubs on by their login in config.ini, as SourceSet answers
        out = source_set.merged(self.cat.settings_get("sources", {}))
        out["dc"]["enabled"] = True
        return out

    def reload(self):
        self.reloaded += 1


class FakeLibrary:
    def __init__(self):
        self.woken = 0

    def wake(self):
        self.woken += 1


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cat = catalogue.Catalogue(os.path.join(self.tmp.name, "app.db"))
        self.journal = Journal(self.cat.path)
        self.sources, self.library, self.feed = FakeSources(self.cat), FakeLibrary(), Activity()
        self.mi = mylar_import.MylarImport(self.cat, self.journal, sources=self.sources, library=self.library,
                                           feed=self.feed)
        self.mylar = make_mylar(os.path.join(self.tmp.name, "Mylar3"))

    def series(self):
        c = sqlite3.connect(self.cat.path)
        try:
            return {r[0]: r[1:] for r in c.execute(
                "select comic_id, name, status, format, format_source, location from series")}
        finally:
            c.close()

    def issues(self):
        c = sqlite3.connect(self.cat.path)
        try:
            return {(r[0], r[1]): r[2:] for r in c.execute(
                "select issue_id, annual, status, series_name, source from issues")}
        finally:
            c.close()


class TestReadConfig(unittest.TestCase):
    def test_reads_folders_keys_and_indexers(self):
        with tempfile.TemporaryDirectory() as d:
            make_mylar(d, db=False)
            cfg = mylar_import.read_config(os.path.join(d, "config.ini"))
        self.assertEqual(cfg["library"], [d])
        self.assertEqual(cfg["comicvine_key"], CV)
        self.assertEqual(cfg["sab"], {"url": "http://localhost:8085", "key": SAB, "category": "comics"})
        self.assertEqual(cfg["indexers"], [
            {"name": "nzb.life", "url": "https://api.nzb.life", "key": NZB, "enabled": True},
            {"name": "Old One", "url": "https://old.example", "key": "oldkey", "enabled": False}])

    def test_six_field_indexers_from_old_configs(self):
        with tempfile.TemporaryDirectory() as d:
            make_mylar(d, db=False, config="[Newznab]\nextra_newznabs = A, https://a.example, 1, ka, 7030, 1, "
                                           "B, https://b.example, 0, kb, , 0\n")
            cfg = mylar_import.read_config(os.path.join(d, "config.ini"))
        self.assertEqual([(i["name"], i["key"], i["enabled"]) for i in cfg["indexers"]],
                         [("A", "ka", True), ("B", "kb", False)])

    def test_empty_config(self):
        with tempfile.TemporaryDirectory() as d:
            make_mylar(d, db=False, config="[General]\n")
            cfg = mylar_import.read_config(os.path.join(d, "config.ini"))
        self.assertEqual(cfg, {"library": [], "comicvine_key": "", "sab": None, "indexers": []})

    def test_no_sab_without_a_key(self):
        with tempfile.TemporaryDirectory() as d:
            make_mylar(d, db=False, config="[SABnzbd]\nsab_host = http://localhost:8080\nsab_apikey =\n")
            self.assertIsNone(mylar_import.read_config(os.path.join(d, "config.ini"))["sab"])


class TestFind(unittest.TestCase):
    def test_first_folder_holding_mylar_db(self):
        with tempfile.TemporaryDirectory() as d:
            a, b = os.path.join(d, "a"), make_mylar(os.path.join(d, "b"), config=False)
            self.assertEqual(mylar_import.find((a, b)), b)
            self.assertIsNone(mylar_import.find((a,)))


class TestImport(Base):
    def test_series_issues_formats_and_statuses(self):
        out = self.mi.run(self.mylar)
        self.assertEqual((out["series"], out["issues"], out["skipped"]), (2, 4, []))
        s = self.series()
        self.assertEqual(s["100"][:4], ("Saga", "Active", "issues", "mylar"))
        self.assertEqual(s["200"][:4], ("Old Thing", "Paused", "trade", "mylar"))
        i = self.issues()
        self.assertEqual(i[("s1", 0)][0], "Downloaded")
        self.assertEqual(i[("s2", 0)][0], "Wanted")
        self.assertEqual(i[("o1", 0)][0], "Skipped")
        self.assertEqual(i[("sa1", 1)][:2], ("Wanted", "Saga Annual"))

    def test_mylar_files_are_never_changed(self):
        db = os.path.join(self.mylar, "mylar.db")
        before = (os.path.getmtime(db), os.path.getsize(db))
        self.mi.run(self.mylar)
        self.assertEqual((os.path.getmtime(db), os.path.getsize(db)), before)
        self.assertFalse(os.path.exists(db + "-wal") or os.path.exists(db + "-journal"))

    def test_never_overwrites_a_series_already_here(self):
        self.cat.add_series("100", "Saga (mine)", 2012, "Image", "Q:\\Mine\\Saga", None)
        out = self.mi.run(self.mylar)
        self.assertEqual((out["series"], out["skipped"]), (1, ["Saga (mine)"]))
        self.assertEqual(self.series()["100"][0], "Saga (mine)")
        self.assertNotIn(("s1", 0), self.issues())

    def test_second_run_adds_nothing(self):
        self.mi.run(self.mylar)
        out = self.mi.run(self.mylar)
        self.assertEqual((out["series"], out["issues"]), (0, 0))
        self.assertEqual(len(out["skipped"]), 2)

    def test_keys_and_sources_when_the_app_has_none(self):
        out = self.mi.run(self.mylar)
        self.assertEqual(self.cat.settings_get("comicvine_key", ""), CV)
        us = self.cat.settings_get("sources", {})["usenet"]
        self.assertTrue(us["enabled"])
        self.assertTrue(self.cat.settings_get("sources", {})["dc"]["enabled"])  # the hubs stay as they were
        self.assertEqual(us["sab"], {"url": "http://localhost:8085", "key": SAB, "category": "comics"})
        self.assertEqual([(i["name"], i["enabled"]) for i in us["indexers"]], [("nzb.life", True), ("Old One", False)])
        self.assertEqual(self.sources.reloaded, 1)
        self.assertEqual((out["comicvine"], out["usenet"]), ("added", "added"))
        self.assertEqual((out["sab"], out["indexers"]), (True, 2))

    def test_settings_already_here_are_kept(self):
        self.cat.settings_set("comicvine_key", "f" * 40)
        self.cat.settings_set("sources", {"usenet": {"enabled": False, "indexers": [
            {"name": "Mine", "url": "https://mine.example", "key": "minekey", "enabled": True}]}})
        out = self.mi.run(self.mylar)
        self.assertEqual(self.cat.settings_get("comicvine_key", ""), "f" * 40)
        self.assertEqual([i["name"] for i in self.cat.settings_get("sources", {})["usenet"]["indexers"]], ["Mine"])
        self.assertEqual((out["comicvine"], out["usenet"]), ("kept", "kept"))
        self.assertEqual(self.sources.reloaded, 0)

    def test_library_folder_added_and_scan_started(self):
        out = self.mi.run(self.mylar)
        self.assertEqual(self.cat.settings_get("library_roots", []), [self.mylar])
        self.assertEqual(out["library"], [self.mylar])
        self.assertEqual(self.library.woken, 1)
        self.mi.run(self.mylar)
        self.assertEqual(self.cat.settings_get("library_roots", []), [self.mylar])  # not twice

    def test_secrets_never_in_the_answer_or_feed(self):
        out = self.mi.run(self.mylar)
        said = repr(out) + repr(self.feed.since(0))
        for secret in (CV, SAB, NZB, "oldkey"):
            self.assertNotIn(secret, said)

    def test_undo_takes_the_series_out(self):
        out = self.mi.run(self.mylar)
        removed = []
        self.journal.unimport = lambda d: removed.append(d["comic_id"]) or []
        self.assertEqual(self.journal.kind_of(out["batch"]), "import")
        self.assertEqual(self.journal.undo(out["batch"]), [])
        self.assertEqual(sorted(removed), ["100", "200"])

    def test_feed_says_what_came_in(self):
        self.mi.run(self.mylar)
        self.assertTrue(any("Imported 2 series from Mylar" in e["msg"] for e in self.feed.since(0)))


class TestImportProblems(Base):
    def test_not_a_folder(self):
        with self.assertRaises(mylar_import.MylarImportError) as e:
            self.mi.run(os.path.join(self.tmp.name, "nowhere"))
        self.assertIn("isn't a folder", str(e.exception))

    def test_no_database(self):
        d = make_mylar(os.path.join(self.tmp.name, "nodb"), db=False)
        with self.assertRaises(mylar_import.MylarImportError) as e:
            self.mi.run(d)
        self.assertIn("mylar.db", str(e.exception))

    def test_broken_database_changes_nothing(self):
        d = make_mylar(os.path.join(self.tmp.name, "broken"), db=False)
        with open(os.path.join(d, "mylar.db"), "wb") as f:
            f.write(b"not a database at all" * 100)
        with self.assertRaises(mylar_import.MylarImportError):
            self.mi.run(d)
        self.assertEqual(self.series(), {})
        self.assertEqual(self.cat.settings_get("comicvine_key", ""), "")

    def test_no_config_still_imports_series(self):
        d = make_mylar(os.path.join(self.tmp.name, "noconf"), config=False)
        out = self.mi.run(d)
        self.assertEqual(out["series"], 2)
        self.assertEqual((out["comicvine"], out["usenet"], out["library"]), ("none", "none", []))
        self.assertIn("config.ini", " ".join(out["notes"]))

    def test_a_bad_key_in_config_is_left_out(self):
        d = make_mylar(os.path.join(self.tmp.name, "badkey"), config="[CV]\ncomicvine_api = nope\n")
        out = self.mi.run(d)
        self.assertEqual(out["comicvine"], "none")
        self.assertEqual(self.cat.settings_get("comicvine_key", ""), "")


if __name__ == "__main__":
    unittest.main()
