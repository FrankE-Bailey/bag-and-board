import unittest

import metron
import orders
from reading_lists import ListError
from tests.test_metron import Case, refused
from tests.test_reading_lists import ListsCase

CBL = """<?xml version="1.0" encoding="utf-8"?>
<ReadingList xmlns:xsd="http://www.w3.org/2001/XMLSchema"><Name>Best of &amp; more</Name><NumIssues>4</NumIssues><Books>
<Book Series="Saga" Number="2" Volume="2012" Year="2012"><Database Name="cv" Series="10" Issue="102" /></Book>
<Book Series="Paper Girls" Number="001" Volume="2015" Year="2015"><Id>x</Id></Book>
<Book Series="Unheard Of" Number="7" Volume="1999" Year="2000"><Database Name="cv" Series="77" Issue="7707"/></Book>
<Book Series="Nobody Knows" Number="1/2" Volume="1980" Year="1980"/>
<Book Series="Saga" Number="2" Volume="2012" Year="2012"><Database Name="cv" Series="10" Issue="102" /></Book>
<Book Number="3"/>
</Books><Matchers /></ReadingList>"""


class TestCbl(unittest.TestCase):
    def test_reads_a_list(self):
        got = orders.parse_cbl(CBL)
        self.assertEqual(got["name"], "Best of & more")
        self.assertEqual(got["items"][0], dict(issue_id="102", series="Saga", number="2", year=2012, volume_id="10", role=None, date=None))
        self.assertEqual([i["issue_id"] for i in got["items"]], ["102", None, "7707", None, "102"])  # one with no series is no use

    def test_what_isnt_one(self):
        for bad in ("", "hello", "<a/>", "<ReadingList><Name>x</Name><Books/></ReadingList>",
                    '<!DOCTYPE a [<!ENTITY b "c">]><ReadingList><Books><Book Series="&b;" Number="1"/></Books></ReadingList>', "x" * (orders.MAX_CBL + 1)):
            with self.assertRaises(ListError, msg=bad[:40]):
                orders.parse_cbl(bad)


class TestImport(ListsCase):
    def items(self, lid):
        return [(i["group"], i["series"], i["number"], i.get("role")) for i in self.rl.view(lid)["items"]]

    def test_in_order_with_what_isnt_here(self):
        got = self.rl.bring_in(orders.parse_cbl(CBL))
        self.assertEqual((got["count"], got["here"], got["repeats"]), (4, 2, 1))
        self.assertEqual(self.items(got["list_id"]), [("wanted", "Saga", "2", None), ("have", "Paper Girls", "1", None), ("missing", "Unheard Of", "7", None),
                                                      ("missing", "Nobody Knows", "1/2", None)])
        v = self.rl.view(got["list_id"])
        self.assertEqual(v["items"][2]["volume_id"], "77")
        self.assertEqual((v["list"]["name"], v["list"]["source"]), ("Best of & more", None))

    def test_one_thats_added_to_the_library_later_is_found(self):
        lid = self.rl.bring_in(orders.parse_cbl(CBL))["list_id"]
        self.q("insert into series (comic_id, name, year) values ('88', 'Nobody Knows', '1980')")
        self.q("insert into issues (issue_id, comic_id, series_name, number, int_number, status, annual, deleted, source) values ('881', '88', 'Nobody Knows', '½', 0, 'Wanted', 0, 0, 'app')")
        self.assertEqual(self.items(lid)[3], ("wanted", "Nobody Knows", "½", None))
        self.assertEqual(self.rl.view(lid)["items"][3]["issue_id"], "881")

    def test_two_series_of_that_name_are_told_apart_by_year(self):
        self.q("insert into series (comic_id, name, year) values ('21', 'Paper Girls', '2025')")
        self.q("insert into issues (issue_id, comic_id, series_name, number, int_number, status, annual, deleted, source) values ('211', '21', 'Paper Girls', '1', 1, 'Wanted', 0, 0, 'app')")
        lid = self.rl.bring_in(orders.parse_cbl(CBL))["list_id"]
        self.assertEqual(self.rl.view(lid)["items"][1]["issue_id"], "201")

    def test_a_metron_list_keeps_its_roles_and_where_its_from(self):
        src = {"by": "Metron", "url": "https://metron.cloud/reading-list/x/", "from": "Comic Book Herald", "from_url": None}
        got = self.rl.bring_in(dict(name="An Event", source=src, items=[
            dict(issue_id="101", series="Saga", number="1", year=2012, volume_id=None, role="tie-in", date="2012-03-01"),
            dict(issue_id="999", series="Else", number="4", year=2013, volume_id=None, role="core", date="2013-01-01")]))
        v = self.rl.view(got["list_id"])
        self.assertEqual(v["list"]["source"], src)
        self.assertEqual([(i["role"], i["cover_date"]) for i in v["items"]], [("tie-in", "2012-03-01"), ("core", "2013-01-01")])

    def test_moving_keeps_the_roles(self):
        got = self.rl.bring_in(dict(name="E", items=[dict(issue_id=str(i), series="S", number=str(i), year=None, volume_id=None, role=r, date=None) for i, r in ((1, "core"), (2, "tie-in"))]))
        self.rl.move(got["list_id"], "2", 0)
        self.assertEqual([i["role"] for i in self.rl.view(got["list_id"])["items"]], ["tie-in", "core"])

    def q(self, sql):
        import store
        c = store.open_db(self.path)
        with c:
            c.execute(sql)
        c.close()


class TestMetronLists(Case):
    def setUp(self):
        super().setUp()
        item = lambda n, cv, role: {"id": n, "order": n, "issue_type": role, "issue": {"id": n, "cv_id": cv, "number": str(n), "cover_date": "2015-05-01",
                                                                                      "series": {"name": "Secret Wars", "volume": 1, "year_began": 2015}}}
        self.site.pages.update({
            "reading_list/?name=secret%20wars": {"next": None, "results": [
                {"id": 5, "name": "Secret Wars", "list_type": "Event", "attribution_source": "CBRO", "average_rating": 4.5}, {"id": "x", "name": "bad"}]},
            "reading_list/5/": {"id": 5, "name": "Secret Wars", "attribution_source": "Comic Book Reading Orders", "attribution_url": "https://cbro.example/sw",
                                "resource_url": "https://metron.cloud/reading-list/secret-wars/"},
            "reading_list/5/items/": {"next": "https://metron.cloud/api/reading_list/5/items/?page=2", "results": [item(1, 700, "Prologue"), item(2, 701, "Core Issue")]},
            "reading_list/5/items/?page=2": {"next": None, "results": [item(3, None, "Tie-In"), item(4, 703, "")]}})

    def test_finding_one(self):
        self.assertEqual(self.client.lists("secret wars"), [{"id": 5, "name": "Secret Wars", "kind": "Event", "from": "Comic Book Reading Orders", "rating": 4.5}])

    def test_all_of_its_issues(self):
        got = self.client.reading_list(5)
        self.assertEqual((got["name"], got["source"]), ("Secret Wars", {"by": "Metron", "url": "https://metron.cloud/reading-list/secret-wars/",
                                                                        "from": "Comic Book Reading Orders", "from_url": "https://cbro.example/sw"}))
        self.assertEqual([(i["issue_id"], i["number"], i["role"]) for i in got["items"]], [("700", "1", "prologue"), ("701", "2", "core"), (None, "3", "tie-in"), ("703", "4", None)])
        self.assertEqual((got["items"][0]["series"], got["items"][0]["year"], got["items"][0]["date"]), ("Secret Wars", 2015, "2015-05-01"))

    def test_waits_when_asked_to_pause(self):
        page, n = self.site.pages["reading_list/5/items/?page=2"], [0]
        call = self.site.__call__

        def site(req, timeout=None):
            if "page=2" in req.full_url and not n[0]:
                n[0] = 1
                raise refused(429, **{"Retry-After": "40"})
            return call(req, timeout)
        self.client.opener = site
        self.assertEqual(len(self.client.reading_list(5)["items"]), 4)
        self.assertGreaterEqual(sum(self.slept), 40)
        n[0] = 0
        self.site.pages["reading_list/5/items/?page=2"] = page
        self.client.opener = lambda req, timeout=None: (_ for _ in ()).throw(refused(429, **{"Retry-After": "5000"}))
        with self.assertRaises(metron.MetronError):  # not that long
            self.client.reading_list(5)


if __name__ == "__main__":
    unittest.main()
