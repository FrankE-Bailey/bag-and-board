import io
import json
import os
import tempfile
import unittest
import urllib.error

import catalogue
import metron

IMG = "https://static.metron.cloud/media/variants/2018/12/06/%s.jpg"


class Reply(io.BytesIO):
    def __init__(self, body, headers=None):
        super().__init__(json.dumps(body).encode())
        self.headers = headers or {}

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class Site:
    """Metron as the client sees it: {path: answer}, an exception raised instead of given."""

    def __init__(self):
        self.asked, self.headers = [], {}
        self.pages = {"issue/?cv_id=55": {"results": [{"id": 9}]},
                      "issue/9/": {"variants": [{"name": "Cover B", "image": IMG % "b"}, {"name": "Variant Cover", "image": IMG % "x"},
                                                {"name": "No picture", "image": None}, {"name": "Elsewhere", "image": "https://evil.example/a.jpg"}]}}

    def __call__(self, req, timeout=None):
        self.asked.append(req)
        got = self.pages.get(req.full_url.replace(metron.API, ""), {"results": []})
        if isinstance(got, Exception):
            raise got
        return Reply(got, self.headers)


def refused(code, **h):
    return urllib.error.HTTPError("u", code, "x", h, None)


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cat = catalogue.Catalogue(os.path.join(self.tmp.name, "app.db"))
        self.cat.settings_set(metron.SETTING, "SEKRIT99")
        self.site, self.now, self.slept = Site(), 1000000.0, []
        self.client = metron.Metron(lambda: self.cat.settings_get(metron.SETTING, ""), self.site, lambda: self.now, self.sleep)
        self.pics = metron.CoverPictures(self.cat.path, self.client, lambda: self.now)

    def sleep(self, s):
        self.slept.append(s)
        self.now += s


class TestClient(Case):
    def test_asks_for_the_issue_then_its_covers(self):
        self.assertEqual(self.client.issue("55"), (9, [{"name": "Cover B", "image": IMG % "b"}, {"name": "Variant Cover", "image": IMG % "x"}]))
        self.assertEqual([r.get_header("Authorization") for r in self.site.asked], ["Bearer SEKRIT99"] * 2)
        self.assertEqual(self.site.asked[0].get_header("User-agent"), "BagAndBoard/1.0")

    def test_an_issue_it_doesnt_know(self):
        self.assertEqual(self.client.issue("56"), (None, []))
        self.assertEqual(self.client.issue("not a number"), (None, []))
        self.assertEqual(len(self.site.asked), 1)

    def test_failures_are_plain_and_never_name_the_token(self):
        for bad, says in ((refused(401), "refused"), (refused(500), "500"), (urllib.error.URLError("SEKRIT99"), "didn't answer"), (TimeoutError(), "didn't answer")):
            self.site.pages["issue/?cv_id=55"] = bad
            with self.assertRaises(metron.MetronError) as e:
                self.client.issue("55")
            self.assertIn(says, str(e.exception))
            self.assertNotIn("SEKRIT99", str(e.exception))
        for odd in ([], {"results": 5}, {"results": ["x"]}, {"results": [{"id": "../x"}]}):
            self.site.pages["issue/?cv_id=55"] = odd
            with self.assertRaises(metron.MetronError):
                self.client.issue("55")

    def test_asked_to_wait_it_waits(self):
        self.site.pages["issue/?cv_id=55"] = refused(429, **{"Retry-After": "90"})
        with self.assertRaises(metron.MetronError):
            self.client.issue("55")
        n = len(self.site.asked)
        with self.assertRaises(metron.MetronError):  # not asked again until then
            self.client.issue("55")
        self.assertEqual(len(self.site.asked), n)
        self.now += 91
        self.site.pages["issue/?cv_id=55"] = {"results": []}
        self.assertEqual(self.client.issue("55"), (None, []))

    def test_none_left_this_minute_stops_it_until_the_next(self):
        self.site.headers = {"X-RateLimit-Burst-Remaining": "0", "X-RateLimit-Burst-Reset": str(self.now + 40)}
        with self.assertRaises(metron.MetronError):
            self.client.issue("55")
        self.assertEqual(len(self.site.asked), 1)

    def test_a_redirect_isnt_followed_with_the_token(self):
        self.assertIsNone(metron.NoRedirect().redirect_request(None, None, 302, "", {}, "https://evil.example/"))


class TestFacts(Case):
    def setUp(self):
        super().setUp()
        self.site.pages["issue/9/"].update(price="3.99", price_currency="USD", foc_date="2026-12-07", resource_url="https://metron.cloud/issue/saga-2012-1/",
                                           reprints=[{"id": 5, "issue": "Saga (2012) #1"}, {"id": 6}, "x"])
        self.want = {"price": "3.99", "currency": "USD", "cutoff": "2026-12-07", "reprints": ["Saga (2012) #1"], "url": "https://metron.cloud/issue/saga-2012-1/"}

    def test_price_cutoff_and_reprints_asked_once(self):
        self.assertEqual(self.pics.facts("7", "55"), {"on": True, "facts": self.want, "error": None})
        self.assertEqual(self.pics.facts("7", "55")["facts"], self.want)
        self.assertEqual(len(self.site.asked), 2)

    def test_the_covers_come_with_the_same_answer(self):
        self.pics.facts("7", "55")
        self.assertEqual(len(self.pics.issue("7", "55", [], [], [])["pictures"]), 2)
        self.assertEqual(len(self.site.asked), 2)

    def test_an_answer_kept_before_facts_were_is_asked_again(self):
        self.pics._q("insert into metron_covers (issue_id, comic_id, json, at) values ('55', '7', '[]', ?)", (self.now,))
        self.assertEqual(self.pics.facts("7", "55")["facts"], self.want)

    def test_nothing_known_and_nonsense(self):
        self.assertEqual(self.pics.facts("7", "56"), {"on": True, "facts": None, "error": None})
        self.assertEqual(self.pics.facts("7", "56")["facts"], None)
        self.assertEqual(len(self.site.asked), 1)
        self.site.pages["issue/9/"].update(price="<b>", price_currency=5, foc_date="soon", resource_url="javascript:x", reprints=5)
        self.assertEqual(self.pics.facts("7", "55")["facts"], None)

    def test_no_token_and_no_answer(self):
        self.site.pages["issue/?cv_id=55"] = refused(500)
        self.assertIn("500", self.pics.facts("7", "55")["error"])
        self.cat.settings_set(metron.SETTING, "")
        self.assertEqual(self.pics.facts("7", "55"), {"on": False, "facts": None, "error": None})


class TestCoverPictures(Case):
    def get(self, known=(), missing=None, held=()):
        return self.pics.issue("7", "55", list(known), list(known if missing is None else missing), list(held))

    def test_named_where_it_can_be_told(self):
        got = self.get(["Cover B Francesco Francavilla", "Jen Bartel", "Mark Brooks"])
        self.assertEqual(got["pictures"][0]["image"], IMG % "b")
        self.assertEqual([(p["n"], p["name"], p["called"]) for p in got["pictures"]],
                         [(0, "Cover B", "Cover B Francesco Francavilla"), (1, "Variant Cover", None)])

    def test_the_only_one_left_of_each_is_the_same_cover(self):
        self.site.pages["issue/9/"] = {"variants": [{"name": "Variant Cover", "image": IMG % "x"}]}
        self.assertEqual(self.get(["Casey Jones Cover"])["pictures"][0]["called"], "Casey Jones Cover")
        self.assertIsNone(self.get(["Casey Jones Cover", "Blank"])["pictures"][0]["called"])
        self.site.pages["issue/9/"] = {"variants": [{"name": "Jen Bartel Variant", "image": IMG % "x"}]}
        self.now += 400 * 86400
        self.assertIsNone(self.get(["Casey Jones Cover"])["pictures"][0]["called"])  # named as another

    def test_covers_in_the_library_are_left_out(self):
        got = self.get(["Cover B Francesco Francavilla", "Jen Bartel", "Mark Brooks"], missing=["Jen Bartel", "Mark Brooks"])
        self.assertEqual([p["n"] for p in got["pictures"]], [1])
        self.assertEqual([p["n"] for p in self.get(held=["Cover B"])["pictures"]], [1])  # nothing listed: by the file's own name

    def test_told_by_comicvines_list_of_covers(self):
        self.site.pages["issue/9/"] = {"variants": [{"name": "Variant Cover", "image": IMG % c} for c in "abc"]}
        table = (["Stadium Comics Julius Ohta", "Cover B Laura Braga", "Cover C Rebekah Isaacs"], True)
        ask = lambda known, missing, held: [(p["called"], p["guess"], p["both"], p["have"]) for p in
                                            self.pics.issue("7", "55", known, missing, held, table)["pictures"]]
        # by the order alone it is only a guess; both: the other database lists that cover too
        known = ["Cover C Rebekah Isaacs", "Cover B Laura Braga", "Stadium Comics - Julius Ohta Virgin", "Stadium Comics - Julius Ohta"]
        self.assertEqual(ask(known, known, []), [(None, "Stadium Comics - Julius Ohta", True, False), (None, "Cover B Laura Braga", True, False),
                                                 (None, "Cover C Rebekah Isaacs", True, False)])
        self.assertEqual([h for *_, h in ask(known, [k for k in known if "Braga" not in k], ["Cover B Laura Braga Variant"])], [False, True, False])
        # without the other database, by the files' own names
        self.assertEqual(ask([], [], ["Cover B Laura Braga Variant"]), [(None, "Stadium Comics Julius Ohta", False, False),
                                                                        (None, "Cover B Laura Braga", False, True), (None, "Cover C Rebekah Isaacs", False, False)])

    def test_a_name_comicvine_lists_is_sure(self):
        self.site.pages["issue/9/"] = {"variants": [{"name": "Quinones Variant", "image": IMG % "a"}, {"name": "Variant", "image": IMG % "b"}]}
        table = (["Joe Quinones", "Jen Bartel"], True)
        got = self.pics.issue("7", "55", [], [], [], table)["pictures"]
        self.assertEqual([(p["called"], p["guess"]) for p in got], [("Joe Quinones", None), (None, "Jen Bartel")])
        self.assertEqual([p["n"] for p in self.pics.issue("7", "55", [], [], ["Joe Quinones Variant"], table)["pictures"]], [1])

    def test_a_guess_never_takes_a_cover_another_picture_is_named_for(self):
        self.site.pages["issue/9/"] = {"variants": [{"name": "Cover B", "image": IMG % "a"}, {"name": "Variant", "image": IMG % "b"}]}
        got = self.pics.issue("7", "55", ["Cover B Jen Bartel"], ["Cover B Jen Bartel"], [], (["Mark Brooks", "Jen Bartel"], True))["pictures"]
        self.assertEqual([(p["called"], p["guess"]) for p in got], [("Cover B Jen Bartel", None), (None, None)])

    def test_asked_once_and_kept(self):
        self.get()
        self.get()
        self.assertEqual(len(self.site.asked), 2)
        self.assertEqual(self.pics.url("55", 1), IMG % "x")
        self.assertIsNone(self.pics.url("55", 9))
        self.assertIsNone(self.pics.url("99", 0))
        self.now += metron.KEEP + 1
        self.site.pages["issue/?cv_id=55"] = refused(500)
        self.assertEqual(len(self.get()["pictures"]), 2)  # what was kept, when Metron is down

    def test_without_pictures_asked_again_sooner(self):
        self.site.pages["issue/?cv_id=55"] = {"results": []}
        self.assertEqual(self.get(), {"on": True, "pictures": [], "error": None})
        self.now += metron.KEEP_NONE + 1
        self.get()
        self.assertEqual(len(self.site.asked), 2)

    def test_off_without_a_token_and_says_why_it_failed(self):
        self.site.pages["issue/?cv_id=55"] = refused(401)
        self.assertIn("refused", self.get()["error"])
        self.cat.settings_set(metron.SETTING, "")
        self.assertEqual(self.get(), {"on": False, "pictures": [], "error": None})

    def test_a_removed_series_takes_its_answers_along(self):
        import store
        self.get()
        c = store.open_db(self.cat.path)
        with c:
            c.execute("insert into series (comic_id, name) values ('7', 'S')")
        c.close()
        self.cat.remove_series("7")
        self.assertIsNone(self.pics.url("55", 0))


class TestWeek(Case):
    PATH = "issue/?store_date_range_after=2026-12-28&store_date_range_before=2027-01-03"

    def test_a_weeks_covers_over_its_pages(self):
        row = {"series": {"name": "Venom", "year_began": 2026}, "number": "3", "image": "https://static.metron.cloud/media/issue/a.jpg"}
        self.site.pages[self.PATH] = {"next": "https://elsewhere.example/?page=2", "results": [row, dict(row, image=None), "x", {}]}
        self.site.pages[self.PATH + "&page=2"] = {"next": None, "results": [dict(row, number="4"), dict(row, image="https://evil.example/a.jpg")]}
        got = self.client.week("2026-12-28", "2027-01-03")
        self.assertEqual(got, [{"name": "Venom", "number": n, "image": row["image"]} for n in ("3", "4")])
        self.assertEqual(len(self.site.asked), 2)

    def test_never_page_after_page(self):
        for p in [""] + ["&page=%d" % n for n in range(2, 30)]:
            self.site.pages[self.PATH + p] = {"next": "x", "results": [{}]}
        self.client.week("2026-12-28", "2027-01-03")
        self.assertEqual(len(self.site.asked), metron.WEEK_PAGES)

    def test_something_unexpected(self):
        self.site.pages[self.PATH] = {"detail": "?"}
        with self.assertRaises(metron.MetronError):
            self.client.week("2026-12-28", "2027-01-03")


if __name__ == "__main__":
    unittest.main()
