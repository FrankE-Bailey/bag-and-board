import os
import tempfile
import unittest
import xml.etree.ElementTree as ET

import catalogue
import opds
import store

A = "{http://www.w3.org/2005/Atom}"
PSE = "{http://vaemendis.net/opds-pse/ns}"


class OpdsCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "app.db")
        catalogue.Catalogue(self.path)
        self.counted = []
        c = store.open_db(self.path)
        with c:
            c.executemany("insert into series (comic_id, name, year, publisher) values (?, ?, ?, ?)",
                          [("10", "Saga", "2012", "Image"), ("20", "Paper Girls", "2015", "Image"),
                           ("30", "Batman", "1940", "DC Comics"), ("40", "Empty", "2000", "Image")])
            c.executemany(
                "insert into issues (issue_id, comic_id, series_name, number, int_number, status, annual, deleted, "
                "source, issue_date) values (?, ?, ?, ?, ?, 'Downloaded', ?, 0, 'app', ?)",
                [("101", "10", "Saga", "1", 1, 0, "2012-03-01"), ("102", "10", "Saga", "2", 2, 0, "2012-04-01"),
                 ("110", "10", "Saga", "10", 10, 0, "2013-01-01"), ("199", "10", "Saga", "1", 1, 1, "2014-01-01"),
                 ("201", "20", "Paper Girls", "1", 1, 0, "2015-10-01"), ("301", "30", "Batman", "1", 1, 0, None)])
            rows = [("k101", "S/Saga 001.cbz", 100, 1, 3000, "10", "101", 0, "digital", None, 5.0),
                    ("k101s", "S/Saga 001 scan.cbr", 300, 1, 1900, "10", "101", 0, "scan", None, 6.0),
                    ("k101v", "S/Saga 001 variant.cbz", 100, 1, 3000, "10", "101", 0, "digital", "B", 7.0),
                    ("k102", "S/Saga 002.cbz", 100, 1, 3000, "10", "102", 0, "digital", None, 8.0),
                    ("k110", "S/Saga 010.cbz", 100, 1, 3000, "10", "110", 0, "digital", None, 9.0),
                    ("k199", "S/Saga Annual 001.cbz", 100, 1, 3000, "10", "199", 1, "digital", None, 4.0),
                    ("k201", "P/Paper Girls 001.cbz", 100, 1, 3000, "20", "201", 0, "digital", None, 10.0),
                    ("k301", "B/Batman 001 & co.cbr", 100, 1, 1500, "30", "301", 0, "scan", None, 3.0),
                    ("kx", "loose.cbz", 100, 1, 3000, None, None, None, None, None, 11.0)]
            c.executemany("insert into files (key, path, size, mtime, height, comic_id, issue_id, annual, kind, variant, "
                          "seen_at) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", rows)
        c.close()
        self.shelf = opds.Shelf(self.path, count_pages=self.count)

    def tearDown(self):
        self.tmp.cleanup()

    def test_a_lists_issues_know_their_file_and_where_reading_got_to(self):
        c = store.open_db(self.path)
        with c:
            c.execute("insert into issues (issue_id, comic_id, series_name, number, int_number, status, annual, deleted, source) "
                      "values ('302', '30', 'Batman', '2', 2, 'Skipped', 0, 0, 'app')")
            c.execute("insert into bundles (key, comic_id, issue_id, annual) values ('k301', '30', '302', 0)")
            c.execute("insert into reading (comic_id, issue_id, annual, page, pages, finished, updated) values ('10', '101', 0, 4, 20, 0, 5)")
        c.close()
        items = [dict(comic_id=cid, issue_id=iid, annual=a, group=g) for cid, iid, a, g in (
            ("10", "101", False, "have"), ("10", "199", True, "have"), ("30", "302", False, "have"),
            ("40", "400", False, "wanted"), (None, "9", False, "missing"))]
        got = self.shelf.to_read(items)
        self.assertEqual([i.get("key") for i in got], ["k101", "k199", "k301", None, None])  # the best copy; an annual; one in a bundle
        self.assertEqual(got[0]["reading"], {"page": 4, "pages": 20, "finished": False})
        self.assertIsNone(got[1]["reading"])
        self.assertEqual(self.shelf.to_read([]), [])

    def count(self, path):
        self.counted.append(path)
        return 20

    def feed(self, xml):
        root = ET.fromstring(xml)
        self.assertEqual(root.tag, A + "feed")
        for need in ("id", "title", "updated"):
            self.assertIsNotNone(root.find(A + need), need)
        return root

    def entries(self, root):
        return [e.find(A + "title").text for e in root.findall(A + "entry")]


class TestShelf(OpdsCase):
    def test_series_issues_best_copy_in_order(self):
        got = self.shelf.series_issues("10")
        self.assertEqual([(i["key"], i["label"]) for i in got],
                         [("k101", "Saga #1"), ("k102", "Saga #2"), ("k110", "Saga #10"), ("k199", "Saga Annual #1")])

    def test_next_in_series(self):
        self.assertEqual(self.shelf.next_in_series("k101")["key"], "k102")
        self.assertEqual(self.shelf.next_in_series("k101s")["key"], "k102")  # from any copy of #1
        self.assertIsNone(self.shelf.next_in_series("k199"))
        self.assertIsNone(self.shelf.next_in_series("nope"))

    def test_book(self):
        b = self.shelf.book("k301")
        self.assertEqual((b["label"], b["comic_id"], b["issue_id"], b["annual"], b["path"]),
                         ("Batman #1", "30", "301", 0, "B/Batman 001 & co.cbr"))
        self.assertIsNone(self.shelf.book("kx"))  # not matched to an issue


class TestFeeds(OpdsCase):
    def test_root_is_navigation(self):
        root = self.feed(opds.root_feed())
        self.assertEqual(self.entries(root), ["Continue reading", "Read next", "Recently added", "Unread", "Series A–Z", "Publishers", "Franchises", "Hero families",
                                              "Reading lists"])
        start = [l for l in root.findall(A + "link") if l.get("rel") == "start"]
        self.assertEqual(start[0].get("href"), "/opds")

    def test_letters_and_series(self):
        root = self.feed(opds.series_feed(self.shelf, None))
        self.assertEqual(self.entries(root), ["B (1)", "P (1)", "S (1)"])  # only series with files
        root = self.feed(opds.series_feed(self.shelf, "S"))
        self.assertEqual(self.entries(root), ["Saga (2012)"])
        self.assertEqual(root.find(A + "entry").find(A + "link").get("href"), "/opds/series/10")

    def test_issue_entries_have_download_cover_and_page_streaming(self):
        root = self.feed(opds.issues_feed(self.shelf, "Saga (2012)", "/opds/series/10",
                                          self.shelf.series_issues("10"), page=1))
        self.assertEqual(self.entries(root), ["Saga #1", "Saga #2", "Saga #10", "Saga Annual #1"])
        e = root.find(A + "entry")
        links = {l.get("rel"): l for l in e.findall(A + "link")}
        self.assertEqual(links["http://opds-spec.org/acquisition"].get("href"), "/opds/file/10/101.cbz")
        self.assertEqual(links["http://opds-spec.org/acquisition"].get("type"), "application/vnd.comicbook+zip")
        self.assertEqual(links["http://opds-spec.org/image/thumbnail"].get("href"), "/opds/thumb/10/101.jpg")
        self.assertEqual(links["http://opds-spec.org/image"].get("href"), "/opds/cover/10/101.jpg")
        annual = root.findall(A + "entry")[3].findall(A + "link")
        self.assertRegex(annual[1].get("href"), r"^/opds/cover/10/\d+a\.jpg$")
        pse = links["http://vaemendis.net/opds-pse/stream"]
        self.assertEqual(pse.get("href"), "/opds/page?key=k101&n={pageNumber}")
        self.assertEqual(pse.get(PSE + "count"), "20")

    def test_page_counts_are_kept(self):
        opds.issues_feed(self.shelf, "S", "/opds/series/10", self.shelf.series_issues("10"), page=1)
        opds.issues_feed(self.shelf, "S", "/opds/series/10", self.shelf.series_issues("10"), page=1)
        self.assertEqual(len(self.counted), 4)  # once per file

    def test_pages_of_fifty(self):
        items = [dict(self.shelf.series_issues("10")[0], key="k%d" % n, label="Saga #%d" % n) for n in range(120)]
        root = self.feed(opds.issues_feed(self.shelf, "S", "/opds/series/10", items, page=2))
        self.assertEqual(len(root.findall(A + "entry")), 50)
        rels = {l.get("rel"): l.get("href") for l in root.findall(A + "link")}
        self.assertEqual((rels["next"], rels["previous"]), ("/opds/series/10?page=3", "/opds/series/10?page=1"))

    def test_recent_publishers_and_names_are_escaped(self):
        root = self.feed(opds.issues_feed(self.shelf, "Recently added", "/opds/recent", self.shelf.recent(), page=1))
        self.assertEqual(self.entries(root)[:3], ["Paper Girls #1", "Saga #10", "Saga #2"])
        root = self.feed(opds.publishers_feed(self.shelf))
        self.assertEqual(self.entries(root), ["DC Comics (1)", "Image (2)"])
        root = self.feed(opds.issues_feed(self.shelf, "Batman", "/opds/series/30", self.shelf.series_issues("30"), 1))
        acq = [l for l in root.find(A + "entry").findall(A + "link") if l.get("rel").endswith("acquisition")][0]
        self.assertEqual(acq.get("type"), "application/vnd.comicbook-rar")

    def franchises(self):
        c = store.open_db(self.path)
        with c:
            c.executemany("insert into franchises (id, name, given_name, kind, source, switched) values (?, ?, ?, ?, 'own', ?)",
                          [("saga", "Saga", "Saga & co", "franchise", None), ("girls", "Girls", None, "franchise", None),
                           ("batman", "Batman", None, "hero", None), ("off", "Off", None, "franchise", 0)])
            c.executemany("insert into franchise_series (franchise_id, comic_id, how) values (?, ?, ?)",
                          [("saga", "10", "auto"), ("saga", "40", "added"), ("saga", "20", "removed"), ("girls", "40", "auto"),
                           ("batman", "30", "auto"), ("off", "10", "added")])
        c.close()

    def test_franchise_folders(self):
        self.franchises()
        root = self.feed(opds.franchises_feed(self.shelf, "franchise"))
        self.assertEqual(self.entries(root), ["Saga & co (1)"])  # only ones with files, and not one switched off
        self.assertEqual(root.find(A + "entry").find(A + "link").get("href"), "/opds/franchise?id=saga")
        self.assertEqual(self.entries(self.feed(opds.franchises_feed(self.shelf, "hero"))), ["Batman (1)"])

    def test_a_franchise(self):
        self.franchises()
        root = self.feed(opds.franchise_feed(self.shelf, "saga"))
        self.assertEqual((root.find(A + "title").text, self.entries(root)), ("Saga & co", ["Saga (2012)"]))
        for i in ("girls", "off", "nope", ""):
            self.assertIsNone(opds.franchise_feed(self.shelf, i))



class TestReading(OpdsCase):
    def setUp(self):
        super().setUp()
        import reader
        self.state = reader.ReadState(self.path, clock=lambda: 1.7e9)

    def test_where_you_are_is_told_to_the_app(self):
        self.state.save("10", "101", False, 4, 20)
        self.state.mark("10", "102", False, True)
        root = self.feed(opds.issues_feed(self.shelf, "Saga", "/opds/series/10", self.shelf.series_issues("10")))
        links = [next(l for l in e.findall(A + "link") if "pse" in l.get("rel")) for e in root.findall(A + "entry")]
        self.assertEqual([l.get(PSE + "lastRead") for l in links], ["5", None, None, None])
        self.assertEqual(links[0].get(PSE + "lastReadDate"), "2023-11-14T22:13:20Z")

    def test_unread(self):
        self.state.mark("10", "101", False, True)
        self.state.mark("20", "201", False, True)
        self.state.save("30", "301", False, 4, 20)  # begun: still to read
        self.assertEqual(self.entries(self.feed(opds.unread_feed(self.shelf, None))), ["B (1)", "S (1)"])
        root = self.feed(opds.unread_feed(self.shelf, "S"))
        self.assertEqual([(e.find(A + "content").text, e.find(A + "link").get("href")) for e in root.findall(A + "entry")], [("3 unread", "/opds/unread/10")])
        self.assertEqual([i["key"] for i in self.shelf.unread_issues("10")], ["k102", "k110", "k199"])

    def test_search(self):
        def found(words):
            root = self.feed(opds.search_feed(self.shelf, words))
            return self.entries(root)
        self.assertEqual(found("image"), [])
        self.assertEqual(found("SAG"), ["Saga (2012)"])
        self.assertEqual(found("girls paper"), ["Paper Girls (2015)"])
        self.assertEqual(found("saga 10"), ["Saga (2012) #10"])
        self.assertEqual(found("saga #1"), ["Saga (2012) #1", "Saga (2012) Annual #1"])
        self.assertEqual(found("saga 2012"), ["Saga (2012)"])
        self.assertEqual(found("  "), [])

    def test_the_app_can_find_the_search(self):
        root = self.feed(opds.root_feed())
        self.assertEqual([l.get("href") for l in root.findall(A + "link") if l.get("rel") == "search"], ["/opds/search.xml"])
        d = ET.fromstring(opds.search_description())
        self.assertEqual(d.find("{http://a9.com/-/spec/opensearch/1.1/}Url").get("template"), "/opds/search?q={searchTerms}")


if __name__ == "__main__":
    unittest.main()
