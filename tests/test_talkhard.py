import io
import json
import unittest
import urllib.error

import talkhard


def row(**k):
    r = {"publisher": "Image Comics", "series": "Saga", "issue": "73", "comicid": "46568", "issueid": None,
         "seriesyear": "2012", "shipdate": "2026-12-30", "price": "3.99", "covers": [{"url": "https://x/y.jpg"}]}
    r.update(k)
    return r


class Reply(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class TestTalkHard(unittest.TestCase):
    def setUp(self):
        self.asked, self.body = [], b"[]"

    def opener(self, req, timeout=None):
        self.asked.append(req)
        if isinstance(self.body, Exception):
            raise self.body
        return Reply(self.body)

    def week(self, mon="2026-12-28"):
        return talkhard.TalkHard(self.opener).week(mon)

    def test_reads_a_week_and_says_only_who_is_asking(self):
        self.body = json.dumps([row()]).encode()
        self.assertEqual(self.week(), [{"issue_id": None, "number": "73", "store_date": "2026-12-30",
                                        "volume_id": "46568", "volume_name": "Saga", "start_year": "2012",
                                        "publisher": "Image Comics"}])
        req = self.asked[0]
        self.assertEqual(req.full_url, "https://talkhard.notaninja.party/newcomics.php?week=52&year=2026")
        self.assertEqual(req.get_header("User-agent"), "BagAndBoard/1.0")

    def test_week_numbers_count_from_the_years_first_sunday(self):
        for mon, want in (("2026-12-21", "week=51&year=2026"), ("2027-01-04", "week=1&year=2027"),
                          ("2024-01-01", "week=53&year=2023")):
            self.week(mon)
            self.assertTrue(self.asked[-1].full_url.endswith(want), (mon, self.asked[-1].full_url))

    def test_leaves_out_other_weeks_and_rows_it_cant_read(self):
        self.body = json.dumps([row(shipdate="2026-12-23"), row(shipdate=None), row(series=""), row(issue=None), "x",
                                row(issue=4, comicid=176680, issueid="abc", seriesyear="soon", publisher=None)]).encode()
        self.assertEqual(self.week(), [{"issue_id": None, "number": "4", "store_date": "2026-12-30",
                                        "volume_id": "176680", "volume_name": "Saga", "start_year": None,
                                        "publisher": None}])

    def test_failures_are_plain(self):
        for body in (urllib.error.HTTPError("u", 521, "x", {}, None), urllib.error.URLError("no"), TimeoutError(),
                     b"<html>", b'{"code":400}', b"[" + b" " * (talkhard.MAX_BYTES + 1) + b"]"):
            self.body = body
            with self.assertRaises(talkhard.TalkHardError):
                self.week()


if __name__ == "__main__":
    unittest.main()
