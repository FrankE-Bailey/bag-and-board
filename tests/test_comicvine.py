import io
import unittest
import urllib.error

import comicvine


def page(results, total, offset=0):
    return {"status_code": 1, "error": "OK", "number_of_total_results": total, "offset": offset, "results": results}


def cv_issue(i, num, date="2020-01-01", img=True):
    return {"id": i, "issue_number": num, "cover_date": date, "store_date": None, "name": None,
            "image": {"original_url": "https://cv/%d.jpg" % i} if img else None}


class TestComicVine(unittest.TestCase):
    def make(self, pages, **kw):
        self.urls, self.now, self.slept = [], 0.0, []
        it = iter(pages)

        def fetch(url):
            self.urls.append(url)
            return next(it)

        def sleep(s):
            self.slept.append(s)
            self.now += s

        return comicvine.ComicVine("KEY123", fetch=fetch, clock=lambda: self.now, sleep=sleep, **kw)

    def test_pages_through_results(self):
        cv = self.make([page([cv_issue(1, "1"), cv_issue(2, "2")], 3), page([cv_issue(3, "3", img=False)], 3, 2)])
        got = cv.volume_issues("796")
        self.assertEqual([g["issue_id"] for g in got], ["1", "2", "3"])
        self.assertEqual(got[0], {"issue_id": "1", "number": "1", "cover_date": "2020-01-01", "store_date": None,
                                  "cover_url": "https://cv/1.jpg", "name": None})
        self.assertIsNone(got[2]["cover_url"])
        self.assertIn("filter=volume:796", self.urls[0])
        self.assertIn("offset=2", self.urls[1])

    def test_requests_are_spaced(self):
        cv = self.make([page([cv_issue(1, "1")], 2), page([cv_issue(2, "2")], 2, 1)])
        cv.volume_issues("796")
        self.assertAlmostEqual(sum(self.slept), 1.1)

    def test_hourly_budget(self):
        cv = self.make([page([], 0)] * 3, per_hour=2, gap=0)
        cv.volume_issues("1")
        cv.volume_issues("2")
        with self.assertRaises(comicvine.ComicVineBusy):
            cv.volume_issues("3")
        self.now += 3601
        cv.volume_issues("3")

    def test_api_error(self):
        cv = self.make([{"status_code": 100, "error": "Invalid API Key"}])
        with self.assertRaisesRegex(comicvine.ComicVineError, "Invalid API Key"):
            cv.volume_issues("796")

    def test_errors_never_contain_key(self):
        def fetch(url):
            raise OSError("HTTP 500 for %s" % url)
        cv = comicvine.ComicVine("KEY123", fetch=fetch, sleep=lambda s: None)
        with self.assertRaises(comicvine.ComicVineError) as e:
            cv.volume_issues("796")
        self.assertNotIn("KEY123", str(e.exception))

    def test_rate_limits_are_busy(self):
        def fetch(url):
            raise urllib.error.HTTPError(url, 420, "Enhance Your Calm", {}, io.BytesIO(b""))
        cv = comicvine.ComicVine("KEY123", fetch=fetch, sleep=lambda s: None)
        with self.assertRaises(comicvine.ComicVineBusy):
            cv.volume_issues("796")
        cv = self.make([{"status_code": 107, "error": "Rate limit exceeded"}])
        with self.assertRaises(comicvine.ComicVineBusy):
            cv.volume_issues("796")

    def test_malformed_reply_is_an_error(self):
        cv = self.make([page([{"issue_number": "1", "image": "not a dict"}], 1)])
        with self.assertRaises(comicvine.ComicVineError):
            cv.volume_issues("796")

    def test_int_number_huge_values(self):
        self.assertEqual([comicvine.int_number(x) for x in ("9" * 20, "9" * 400)], [10**9, 10**9])

    def test_int_number_odd_values(self):
        self.assertEqual([comicvine.int_number(x) for x in ("1", "12.5", "-1", "0", "1/2", "AU", None, "5AU")],
                         [1000, 12500, -1000, 0, 500, 10**9, 10**9, 5000])


if __name__ == "__main__":
    unittest.main()
