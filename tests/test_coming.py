import datetime
import unittest

import coming
import releases
from tests.test_releases import FakeCV, ReleasesCase, vol, wi  # noqa: F401

TODAY = "2026-12-29"  # a Tuesday; its week starts on the 28th


def D(s):
    return datetime.date.fromisoformat(s)


def series(*issues, name="Saga", about="", cid="1"):
    return dict(comic_id=cid, series=name, publisher="Image", about=about,
                issues=[dict(issue_id="i%s" % n, number=n, date=d) for n, d in issues])


MONTHLY = (("1", "2026-08-26"), ("2", "2026-09-23"), ("3", "2026-10-28"), ("4", "2026-11-25"), ("5", "2026-12-23"))


class TestGuess(unittest.TestCase):
    def at(self, *days):
        d, trust, gap = coming.guess([D(x) for x in days])
        return d.isoformat(), trust

    def test_monthly_keeps_its_week_of_the_month(self):
        self.assertEqual(self.at(*[d for _, d in MONTHLY]), ("2027-01-27", "steady"))  # the 4th Wednesday: 5 weeks on

    def test_weekly(self):
        self.assertEqual(self.at("2026-12-02", "2026-12-09", "2026-12-16", "2026-12-23"), ("2026-12-30", "steady"))

    def test_one_late_issue_doesnt_throw_it(self):
        d, trust = self.at("2026-06-24", "2026-07-22", "2026-08-26", "2026-10-21", "2026-11-25", "2026-12-23")
        self.assertEqual((d, trust), ("2027-01-27", "loose"))

    def test_an_erratic_one_says_so(self):
        self.assertEqual(self.at("2026-01-07", "2026-02-04", "2026-07-01", "2026-08-05")[1], "rough")

    def test_a_new_series_is_taken_for_monthly(self):
        self.assertEqual(self.at("2026-12-09"), ("2027-01-06", "new"))
        self.assertEqual(self.at("2026-10-07", "2026-12-09"), ("2027-01-06", "new"))

    def test_only_the_last_six_count(self):
        old = ["2020-01-01", "2021-01-06", "2022-01-05"]
        self.assertEqual(self.at(*old, "2026-07-22", *[d for _, d in MONTHLY])[1], "steady")


class TestRunLength(unittest.TestCase):
    def test_said_in_the_description(self):
        for text, n in (("<p>Five-issue series.</p>", 5), ("A 12 issue maxi-series by X.", 12), ("Six issue limited series", 6),
                        ("4-part mini-series", 4), ("<p>Ongoing series.</p>", None), ("Collects issues 1-5", None), ("", None),
                        (None, None), ("Ongoing series. Follows the five-issue series Y", None)):
            self.assertEqual(coming.run_length(text), n, text)


class TestRows(unittest.TestCase):
    def rows(self, *s, **k):
        return coming.rows(list(s), TODAY, **k)

    def test_the_next_number_and_what_it_rests_on(self):
        r, = self.rows(series(*MONTHLY))
        self.assertEqual({k: r[k] for k in ("comic_id", "series", "number", "date", "kind", "trust", "every", "of", "late")},
                         dict(comic_id="1", series="Saga", number="6", date="2027-01-27", kind="guess", trust="steady",
                              every="monthly", of=None, late=False))
        self.assertEqual(r["last"], dict(issue_id="i5", number="5", date="2026-12-23"))

    def test_a_listed_date_beats_a_guess(self):
        r, = self.rows(series(*MONTHLY, ("6", "2027-01-20")))
        self.assertEqual((r["number"], r["date"], r["kind"], r["last"]["number"]), ("6", "2027-01-20", "listed", "5"))

    def test_an_announced_one_beats_a_guess(self):
        r, = self.rows(series(*MONTHLY), announced=[dict(comic_id="1", series="Saga", publisher="Image", number="6", date="2027-01-06")])
        self.assertEqual((r["number"], r["date"], r["kind"], r["last"]["number"]), ("6", "2027-01-06", "listed", "5"))

    def test_a_finished_run_has_nothing_coming(self):
        self.assertEqual(self.rows(series(*MONTHLY, about="Five-issue series.")), [])
        r, = self.rows(series(*MONTHLY, about="Six-issue series."))
        self.assertEqual((r["number"], r["of"]), ("6", 6))
        r, = self.rows(series(*MONTHLY, about="After the three-issue series X."))  # it's past that: another series' count
        self.assertEqual((r["number"], r["of"]), ("6", None))

    def test_late_for_a_while_then_taken_for_finished(self):
        def back(weeks):
            return series(*[(n, (D(d) - datetime.timedelta(weeks=weeks)).isoformat()) for n, d in MONTHLY])
        self.assertEqual([r["late"] for r in self.rows(back(4))], [False])  # due this week or next
        self.assertEqual([r["late"] for r in self.rows(back(8))], [True])
        self.assertEqual(self.rows(back(20)), [])

    def test_too_far_off_to_say(self):
        yearly = series(("1", "2023-12-06"), ("2", "2024-12-04"), ("3", "2025-12-03"), ("4", "2026-12-02"))
        self.assertEqual(self.rows(yearly), [])

    def test_no_guess_without_dates_or_a_plain_number(self):
        self.assertEqual(self.rows(series()), [])
        self.assertEqual(self.rows(series(("1", None))), [])
        self.assertEqual(self.rows(series(("1/2", "2026-12-23"))), [])

    def test_a_newer_issue_without_a_date_stops_the_guess(self):
        self.assertEqual(self.rows(series(*MONTHLY, ("6", None), ("7", None))), [])
        self.assertEqual(len(self.rows(series(*MONTHLY, ("1000000", None)))), 1)  # an old stunt number isn't newer

    def test_an_old_series_with_hardly_any_dates_isnt_new(self):
        self.assertEqual(self.rows(series(("20", None), ("21", "2026-12-09"))), [])

    def test_sorted_by_day_then_name(self):
        got = self.rows(series(*MONTHLY, name="Zed", cid="1"), series(*MONTHLY, name="abc", cid="2"),
                        series(("1", "2026-12-09"), name="New", cid="3"))
        self.assertEqual([r["series"] for r in got], ["New", "abc", "Zed"])


class TestView(ReleasesCase):
    def test_from_the_catalogue(self):
        self.sql("update series set status = 'Active', format = 'issues'")
        self.sql("delete from issues where comic_id = 'A'")
        for n, d in MONTHLY:
            self.sql("insert into issues (issue_id, comic_id, number, int_number, status, issue_date, release_date, annual, source) "
                     "values (?, 'A', ?, ?, 'Wanted', '2027-02-01', ?, 0, 'comicvine')", "z" + n, n, int(n), d)
        self.r.today = lambda: TODAY
        v = self.r.coming()
        self.assertEqual((v["this_week"], v["today"]), ("2026-12-28", TODAY))
        self.assertEqual([(r["comic_id"], r["number"], r["date"]) for r in v["items"]], [("A", "6", "2027-01-27")])
        self.sql("insert or replace into cv_volume_about values ('A', null, '<p>Five-issue series.</p>', 1)")
        self.assertEqual(self.r.coming()["items"], [])
        self.sql("delete from cv_volume_about")
        self.sql("update series set status = 'Paused' where comic_id = 'A'")
        self.assertEqual(self.r.coming()["items"], [])

    def test_talkhards_next_week_is_listed(self):
        self.r.today = lambda: TODAY
        self.r._early_only = lambda mon, listed, mine: ([dict(comic_id="A", series="Series A", publisher="Pub A", number="50",
                                                              date="2027-01-06", issue_id=None)] if mon == "2027-01-04" else [], [])
        self.assertEqual([(r["number"], r["kind"]) for r in self.r.coming()["items"]], [("50", "listed")])


if __name__ == "__main__":
    unittest.main()
