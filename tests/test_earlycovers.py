import io
import unittest

import earlycovers
import metron

MON, NEXT = "2026-12-28", "2027-01-04"
CDN = "https://cdn.imagecomics.com/assets/i/releases/"
PRH = "https://images.penguinrandomhouse.com/cover/"


def image_page(*items):
    return "".join('<div\nclass="cell"><a\nhref="https://imagecomics.com/comics/releases/x"><img\nsrc="%s" alt="%s cover" '
                   'class="block"></a><span\nclass="u-mb0_5">%s</span></div>' % (src, t, t) for src, t in items)


def prh_page(*items):
    return "".join('<li><div class="carousel-book">\n<a href="https://prhcomics.com/book/?isbn=%s" class="x">'
                   '<img src="%s%s?width=180" alt="%s " loading="lazy"/></a></div><div class="carousel-meta">'
                   '<div class="carousel-meta-onsale 9">\n On sale \t\t%s\t</div><div>FOC\n Nov 23, 2026</div></div></li>'
                   % (code, PRH, code, t, day) for code, t, day in items)


class Reply(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class TestPages(unittest.TestCase):
    def test_images_page(self):
        got = earlycovers.read_image(image_page(
            (CDN + "1/final-boss-12_aa.jpg", "FINAL BOSS #12"), (CDN + "2/last.jpg", "THE LAST DRIVER #5 (OF 5)"),
            (CDN + "3/tp.jpg", "VIKING MOON TP"), ("https://evil.example/a.jpg", "SAGA #1")))
        self.assertEqual([(r["name"], r["number"], r["image"]) for r in got],
                         [("FINAL BOSS", "12", CDN + "1/final-boss-12_aa.jpg"), ("THE LAST DRIVER", "5", CDN + "2/last.jpg")])

    def test_penguins_page_by_week(self):
        got = earlycovers.read_prh(prh_page(
            ("75960621614700211", "JEAN GREY #2 COVER A", "Dec 30, 2026"), ("111", "Venom #4", "Jan 06, 2027"),
            ("222", "Archie #1 4th Printing", "Dec 30, 2026"), ("9798898634773", "Some Book", "Dec 29, 2026"),
            ("333", "Bad &amp; Day #1", "Someday")))
        self.assertEqual(sorted(got), [MON, NEXT])
        self.assertEqual([(r["name"], r["number"], r["image"]) for r in got[MON]],
                         [("JEAN GREY", "2", PRH + "75960621614700211")])

    def test_the_plain_cover_before_a_variant(self):
        rows = earlycovers.read_prh(prh_page(
            ("1", "Mighty Morphin Power Rangers (2026) #7 E Foil Variant (Full Art)", "Dec 30, 2026"),
            ("2", "Mighty Morphin Power Rangers (2026) #7 Cover A Someone", "Dec 30, 2026")))[MON]
        find = earlycovers.finder({"prh": rows})
        self.assertEqual(find("Mighty Morphin Power Rangers", "7"), {"image": PRH + "2", "from": "Penguin Random House"})
        self.assertEqual(earlycovers.finder({"prh": rows[:1]})("Mighty Morphin Power Rangers", "7")["image"], PRH + "1")

    def test_name_and_number_must_both_match(self):
        find = earlycovers.finder({"image": earlycovers.read_image(image_page((CDN + "1/a.jpg", "THE LAST DRIVER #5 (OF 5)")))})
        self.assertEqual(find("The Last Driver", "005")["from"], "Image Comics")
        self.assertEqual(find("Last Driver", "5")["image"], CDN + "1/a.jpg")
        for name, number in (("The Last Driver", "4"), ("The Last Driver Returns", "5"), (None, "5"), ("The Last Driver", None)):
            self.assertIsNone(find(name, number))

    def test_metron_before_another_shops_variant(self):
        m = {"name": "Venom", "number": "3", "image": "https://static.metron.cloud/media/issue/a.jpg", "rank": 0}
        v = {"name": "VENOM", "number": "3", "image": PRH + "9", "rank": 2}
        self.assertEqual(earlycovers.finder({"prh": [v], "metron": [m]})("Venom", "3")["from"], "Metron")
        self.assertEqual(earlycovers.finder({"prh": [dict(v, rank=0)], "metron": [m]})("Venom", "3")["from"], "Penguin Random House")


class Cat:
    def __init__(self):
        self.kept = {}

    def save_early_covers(self, source, week, rows, now):
        self.kept[source, week] = (rows, now)

    def early_covers(self, week):
        return {s: {"covers": r, "fetched_at": t} for (s, w), (r, t) in self.kept.items() if w == week}


class FakeMetron:
    def __init__(self, token="t"):
        self.token_fn, self.asked, self.fail = (lambda: token), [], None

    def week(self, first, last):
        self.asked.append((first, last))
        if self.fail:
            raise self.fail
        return [{"name": "Batman", "number": "9", "image": "https://static.metron.cloud/media/issue/b.jpg"}]


class TestFetching(unittest.TestCase):
    def setUp(self):
        self.now, self.asked, self.slept, self.fail = [1e6], [], [], set()
        self.cat, self.metron = Cat(), FakeMetron()
        self.c = earlycovers.EarlyCovers(self.cat, self.metron, self.opener, lambda: self.now[0], self.slept.append)

    def opener(self, req, timeout=None):
        self.asked.append(req)
        if any(f in req.full_url for f in self.fail):
            raise OSError("no")
        if "imagecomics" in req.full_url:
            return Reply(image_page((CDN + "1/a.jpg", "SAGA #73")).encode())
        return Reply(prh_page(("5", "Venom #3", "Dec 30, 2026"), ("6", "Venom #4", "Jan 06, 2027")).encode())

    def urls(self):
        return [r.full_url for r in self.asked]

    def test_each_source_once_a_day(self):
        self.assertTrue(self.c.due(MON))
        self.c.fetch(MON, (MON, NEXT))
        self.assertIn("https://imagecomics.com/comics/releases/2026-12-30", self.urls())  # its weeks go by their Wednesday
        self.assertEqual(self.metron.asked, [("2026-12-28", "2027-01-03")])
        find = self.c.find(MON)
        self.assertEqual([find("Saga", "73")["from"], find("Venom", "3")["from"], find("Batman", "9")["from"]],
                         ["Image Comics", "Penguin Random House", "Metron"])
        self.assertFalse(self.c.due(MON))
        n = len(self.asked)
        self.c.fetch(MON, (MON, NEXT))
        self.assertEqual(len(self.asked), n)
        self.c.fetch(NEXT, (MON, NEXT))  # Penguin's pages held both weeks: only Image's is asked again
        self.assertEqual(len(self.asked), n + 1)
        self.assertEqual(self.c.find(NEXT)("Venom", "4")["image"], PRH + "6")
        self.now[0] += 86400
        self.assertTrue(self.c.due(MON))
        self.assertTrue(all(r.get_header("User-agent") == "BagAndBoard/1.0" for r in self.asked))

    def test_a_pause_between_pages(self):
        self.c.fetch(MON, (MON, NEXT))
        self.assertGreaterEqual(len(self.slept), len(earlycovers.PRH_PAGES) - 1)

    def test_one_failing_leaves_the_others_and_its_last_list(self):
        self.c.fetch(MON, (MON, NEXT))
        self.now[0] += 86400
        self.fail.add("imagecomics")
        self.metron.fail = metron.MetronError("no")
        with self.assertLogs("earlycovers", "INFO"):
            self.c.fetch(MON, (MON, NEXT))
        self.assertEqual(self.c.find(MON)("Saga", "73")["from"], "Image Comics")
        self.assertFalse(self.c.due(MON))  # left alone an hour
        self.now[0] += 3600
        self.assertTrue(self.c.due(MON))

    def test_a_changed_page_keeps_the_last_list(self):
        self.c.fetch(MON, (MON, NEXT))
        self.now[0] += 86400
        self.c.opener = lambda req, timeout=None: Reply(b"<html>all new</html>")
        with self.assertLogs("earlycovers", "INFO"):
            self.c.fetch(MON, (MON, NEXT))
        self.assertEqual(self.c.find(MON)("Venom", "3")["image"], PRH + "5")

    def test_no_metron_account(self):
        self.metron.token_fn = lambda: ""
        self.c.fetch(MON, (MON, NEXT))
        self.assertEqual(self.metron.asked, [])
        self.assertFalse(self.c.due(MON))


class TestPictures(unittest.TestCase):
    def test_only_these_addresses(self):
        for ok in (CDN + "1/a-b_c.jpg", PRH + "75960621614700211", "https://static.metron.cloud/media/issue/a.jpg"):
            self.assertTrue(earlycovers.is_picture(ok), ok)
        for bad in (None, "", 5, "http" + CDN[5:] + "1/a.jpg", "https://cdn.imagecomics.com.evil.example/assets/i/releases/1/a.jpg",
                    CDN + "../../x", PRH + "../x", PRH + "12?u=http://x", PRH + "12\n"):
            self.assertFalse(earlycovers.is_picture(bad), bad)


if __name__ == "__main__":
    unittest.main()
