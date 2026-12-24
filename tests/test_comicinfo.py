import datetime as dt
import io
import os
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zipfile

import comicinfo
import comicvine
import filing
from catalogue import Catalogue

INFO = dict(series="Astro Hustle", number="1", year=2019, cover_date="2019-11-01", volume="V2019",
            publisher="Dark Horse Comics", series_name="Astro Hustle", start_year="2019", location=None, annual=0,
            trade_volume=None, format="issues", count=4)
CV = {"id": 702390, "name": "Part One", "issue_number": "1", "cover_date": "2019-11-01", "store_date": "2019-11-06",
      "description": "<p>Space &amp; <b>crime</b>.</p>\n<p>Second   para.</p>",
      "person_credits": [{"name": "Jai Nitz", "role": "writer"}, {"name": "Tom Reilly", "role": "penciler, inker"},
                         {"name": "Jordan Boyd", "role": "colorist"}, {"name": "Rob Steen", "role": "letterer"},
                         {"name": "Tom Reilly", "role": "cover"}, {"name": "Daniel Chabon", "role": "editor"},
                         {"name": "Jai Nitz", "role": "writer"}],
      "character_credits": [{"name": "Astro Hustle"}, {"name": "Bobo"}], "team_credits": [{"name": "Space Pirates"}],
      "location_credits": [{"name": "Mars"}], "story_arc_credits": [{"name": "Hustle Time"}],
      "site_detail_url": "https://comicvine.gamespot.com/astro-hustle-1/4000-702390/",
      "volume": {"id": 123, "name": "Astro Hustle"}}
TODAY = dt.date(2026, 12, 24)


def texts(xml):
    root = ET.fromstring(xml)
    return {e.tag: e.text for e in root}


class TestBuild(unittest.TestCase):
    def test_full_fields(self):
        t = texts(comicinfo.build(INFO, CV, 4, 24, "issues", TODAY, "702390"))
        self.assertEqual(t["Series"], "Astro Hustle")
        self.assertEqual(t["Number"], "1")
        self.assertEqual(t["Count"], "4")
        self.assertEqual(t["Volume"], "2019")
        self.assertEqual(t["Title"], "Part One")
        self.assertEqual((t["Year"], t["Month"], t["Day"]), ("2019", "11", "1"))
        self.assertEqual(t["Writer"], "Jai Nitz")
        self.assertEqual((t["Penciller"], t["Inker"], t["CoverArtist"]), ("Tom Reilly", "Tom Reilly", "Tom Reilly"))
        self.assertEqual((t["Colorist"], t["Letterer"], t["Editor"]), ("Jordan Boyd", "Rob Steen", "Daniel Chabon"))
        self.assertEqual(t["Publisher"], "Dark Horse Comics")
        self.assertEqual(t["Characters"], "Astro Hustle, Bobo")
        self.assertEqual((t["Teams"], t["Locations"], t["StoryArc"]), ("Space Pirates", "Mars", "Hustle Time"))
        self.assertEqual(t["Summary"], "Space & crime. Second para.")
        self.assertEqual(t["Web"], CV["site_detail_url"])
        self.assertEqual((t["PageCount"], t["LanguageISO"]), ("24", "en"))
        self.assertNotIn("Format", t)
        self.assertEqual(t["Notes"], "Tagged by Bag & Board on 2026-12-24 [CVDB702390]")
        self.assertTrue(comicinfo.ours(comicinfo.build(INFO, CV, 4, 24, "issues", TODAY, "702390")))

    def test_basics_without_cv(self):
        t = texts(comicinfo.build(INFO, None, 4, 24, "issues", TODAY, "702390"))
        self.assertEqual(set(t), {"Series", "Number", "Count", "Volume", "Year", "Month", "Day", "Publisher",
                                  "PageCount", "LanguageISO", "Notes"})

    def test_trade_format(self):
        for fmt, want in (("trade", "TPB"), ("hc", "Hardcover"), ("gn", "Graphic Novel"), ("oneshot", "One-Shot")):
            self.assertEqual(texts(comicinfo.build(INFO, None, None, 100, fmt, TODAY, "1"))["Format"], want)
        self.assertNotIn("Count", texts(comicinfo.build(INFO, None, None, 100, "trade", TODAY, "1")))

    def test_non_ascii_and_markup(self):
        info = dict(INFO, series="Élan & <Co>", publisher="講談社")
        cv = dict(CV, description="<p>ナルト &lt;3 &amp; ü</p>")
        xml = comicinfo.build(info, cv, 4, 24, "issues", TODAY, "1")
        self.assertTrue(xml.startswith(b"<?xml"))
        t = texts(xml)
        self.assertEqual((t["Series"], t["Publisher"], t["Summary"]), ("Élan & <Co>", "講談社", "ナルト <3 & ü"))
        self.assertEqual(filing._info(xml)["Series"], "Élan & <Co>")

    def test_not_ours(self):
        self.assertFalse(comicinfo.ours(b"<ComicInfo><Notes>Scraped by ComicTagger</Notes></ComicInfo>"))
        self.assertFalse(comicinfo.ours(None))


class TestZip(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cbz = os.path.join(self.tmp.name, "X 001.cbz")
        with zipfile.ZipFile(self.cbz, "w") as z:
            z.writestr("01.jpg", b"one")
            z.writestr("ComicInfo.xml", b"<ComicInfo><Series>Old</Series></ComicInfo>")
            z.writestr("02.jpg", b"two")

    def tearDown(self):
        self.tmp.cleanup()

    def test_write_replaces_existing_and_keeps_pages(self):
        self.assertEqual(comicinfo.read(self.cbz), b"<ComicInfo><Series>Old</Series></ComicInfo>")
        comicinfo.write(self.cbz, b"<ComicInfo><Series>New</Series></ComicInfo>")
        with zipfile.ZipFile(self.cbz) as z:
            self.assertEqual(sorted(z.namelist()), ["01.jpg", "02.jpg", "ComicInfo.xml"])
            self.assertEqual(z.read("02.jpg"), b"two")
        self.assertEqual(comicinfo.read(self.cbz), b"<ComicInfo><Series>New</Series></ComicInfo>")
        self.assertEqual(os.listdir(self.tmp.name), ["X 001.cbz"])

    def test_restore_none_removes(self):
        comicinfo.restore(self.cbz, None)
        self.assertIsNone(comicinfo.read(self.cbz))
        with zipfile.ZipFile(self.cbz) as z:
            self.assertEqual(sorted(z.namelist()), ["01.jpg", "02.jpg"])
        comicinfo.restore(self.cbz, b"<ComicInfo/>")
        self.assertEqual(comicinfo.read(self.cbz), b"<ComicInfo/>")

    def test_not_a_zip(self):
        bad = os.path.join(self.tmp.name, "bad.cbz")
        open(bad, "wb").write(b"Rar!\x1a\x07")
        with self.assertRaises(comicinfo.TagError):
            comicinfo.write(bad, b"<ComicInfo/>")


class TestIssueDetails(unittest.TestCase):
    def test_issue_fields_requested(self):
        urls = []

        def fetch(url):
            urls.append(url)
            return {"status_code": 1, "error": "OK", "results": CV}
        cv = comicvine.ComicVine("KEY", fetch=fetch, clock=lambda: 0.0, sleep=lambda s: None)
        self.assertEqual(cv.issue("702390")["name"], "Part One")
        self.assertIn("issue/4000-702390", urls[0])
        self.assertIn("field_list=" + comicvine.ComicVine.ISSUE_FIELDS + "&", urls[0])

    def test_cache_and_tag_later(self):
        with tempfile.TemporaryDirectory() as t:
            cat = Catalogue(os.path.join(t, "app.db"))
            self.assertIsNone(cat.cv_issue_cached("702390"))
            cat.cache_cv_issue("702390", CV, 100.0)
            self.assertEqual(cat.cv_issue_cached("702390")["name"], "Part One")
            cat.tag_later_add("1", "702390", 0, r"Q:\X\X 001.cbz", 5.0)
            cat.tag_later_add("1", "702390", 0, r"Q:\X\X 001 (2).cbz", 6.0)  # same issue: the newest path wins
            cat.tag_later_add("1", "702391", 0, r"Q:\X\X 002.cbz", 7.0)
            self.assertEqual([r["path"] for r in cat.tag_later_take(10)], [r"Q:\X\X 001 (2).cbz", r"Q:\X\X 002.cbz"])
            cat.tag_later_done("1", "702390", 0)
            self.assertEqual([r["issue_id"] for r in cat.tag_later_take(10)], ["702391"])


class FakeCV:
    def __init__(self, fail=None):
        self.calls, self.fail = [], fail
        self.api_key = "K"

    def issue(self, issue_id, priority="filing"):
        self.calls.append((issue_id, priority))
        if self.fail:
            raise self.fail
        return dict(CV, id=int(issue_id))


class TestTagger(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cat = Catalogue(os.path.join(self.tmp.name, "app.db"))

    def tearDown(self):
        self.tmp.cleanup()

    def make(self, cv):
        return comicinfo.Tagger(self.cat, cv, clock=lambda: 50.0, today=lambda: TODAY, inline=True)

    def test_prefetch_caches_once(self):
        cv = FakeCV()
        t = self.make(cv)
        t.prefetch("702390")
        t.prefetch("702390")
        self.assertEqual(cv.calls, [("702390", "filing")])
        self.assertEqual(self.cat.cv_issue_cached("702390")["name"], "Part One")

    def test_prefetch_failure_is_quiet(self):
        t = self.make(FakeCV(fail=comicvine.ComicVineBusy("budget")))
        t.prefetch("702390")
        self.assertIsNone(self.cat.cv_issue_cached("702390"))

    def test_xml_full_from_cache_basics_without(self):
        t = self.make(FakeCV())
        xml, full = t.xml(INFO, "1", "702390", 0, 24, "issues")
        self.assertFalse(full)
        self.assertNotIn("Writer", texts(xml))
        t.prefetch("702390")
        xml, full = t.xml(INFO, "1", "702390", 0, 24, "issues")
        self.assertTrue(full)
        self.assertEqual(texts(xml)["Writer"], "Jai Nitz")

    def test_no_comicvine(self):
        t = self.make(None)
        t.prefetch("702390")
        self.assertFalse(t.xml(INFO, "1", "702390", 0, 24, "issues")[1])


class TestControlCharacters(unittest.TestCase):  # review I5
    def test_control_characters_dropped(self):
        cv = dict(CV, person_credits=[{"name": "Bad\x1fName", "role": "writer"}], description="a\x00b\x01c")
        xml = comicinfo.build(dict(INFO, series="X\x08Y"), cv, 4, 24, "issues", TODAY, "1")
        t = texts(xml)
        self.assertEqual((t["Writer"], t["Series"], t["Summary"]), ("BadName", "XY", "abc"))
