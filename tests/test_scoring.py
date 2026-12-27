import unittest

import scoring
from scoring import DEFAULT_RULES, evaluate, validate

MB = 1 << 20


class TestEvaluate(unittest.TestCase):
    def test_defaults_for_an_empire_digital_on_dc(self):
        self.assertEqual(evaluate(DEFAULT_RULES, "Batman 402 (1986) (digital) (Son of Ultron-Empire).cbz", 30 * MB, "dc"),
                         (17, ["+10 digital", "+5 Empire", "+2 DC"]))

    def test_hybrid_cancels_digital(self):
        self.assertEqual(evaluate(DEFAULT_RULES, "X 001 (2001) (digital-hybrid).cbr", MB, "easynews"),
                         (0, ["+10 digital", "-10 hybrid"]))

    def test_size_range(self):
        def hit(value, size):
            return evaluate([{"label": "big", "type": "size", "value": value, "score": 3}], "x", size, "dc")[0]
        self.assertEqual(hit("20-", 20 * MB), 3)
        self.assertEqual(hit("20-", int(19.9 * MB)), 0)
        self.assertEqual(hit("-5", 5 * MB), 3)
        self.assertEqual(hit("-5", 5 * MB + 1), 0)
        self.assertEqual(hit("10-20", 10 * MB), 3)
        self.assertEqual(hit("10-20", 20 * MB), 3)
        self.assertEqual(hit("10-20", 21 * MB), 0)

    def test_regex_is_case_blind_and_word_bound(self):
        r = [{"label": "Empire", "type": "regex", "value": r"\bempire\b", "score": 5}]
        self.assertEqual(evaluate(r, "A 001 (EMPIRE).cbz", 1, "dc")[0], 5)
        self.assertEqual(evaluate(r, "A 001 (Empires).cbz", 1, "dc")[0], 0)

    def test_source_label_and_own_label(self):
        r = [{"label": "usenet", "type": "source", "value": "usenet", "score": 1},
             {"label": "prefer EN", "type": "source", "value": "easynews", "score": 4}]
        self.assertEqual(evaluate(r, "x", 1, "usenet"), (1, ["+1 Usenet"]))
        self.assertEqual(evaluate(r, "x", 1, "easynews"), (4, ["+4 prefer EN"]))

    def test_zero_score_shows_plus(self):
        r = [{"label": "noted", "type": "contains", "value": "c2c", "score": 0}]
        self.assertEqual(evaluate(r, "A 001 (c2c).cbr", 1, "dc"), (0, ["+0 noted"]))


class TestValidate(unittest.TestCase):
    def bad(self, rule, word=None):
        with self.assertRaises(ValueError) as e:
            validate([rule])
        self.assertIn(word or rule.get("label") or "rule 1", str(e.exception))

    def test_validate_rejects(self):
        ok = {"label": "L", "type": "contains", "value": "x", "score": 1}
        self.bad(dict(ok, type="nope"))
        self.bad(dict(ok, type="regex", value="("))
        self.bad(dict(ok, type="size", value="abc"))
        self.bad(dict(ok, type="size", value="9-3"))
        self.bad(dict(ok, type="source", value="ftp"))
        self.bad(dict(ok, score="5"))
        self.bad(dict(ok, score=True))
        self.bad(dict(ok, score=101))
        self.bad(dict(ok, score=-101))
        self.bad(dict(ok, label="  "), "rule 1")
        self.bad(dict(ok, type="contains", value=""))
        self.bad("not a dict", "rule 1")
        with self.assertRaises(ValueError) as e:
            validate([ok] * 51)
        self.assertIn("50", str(e.exception))
        with self.assertRaises(ValueError):
            validate("nope")

    def test_validate_trims_and_keeps_order(self):
        got = validate([{"label": " b ", "type": "contains", "value": " digital ", "score": 2},
                        {"label": "a", "type": "SOURCE", "value": "DC", "score": -3, "extra": 1}])
        self.assertEqual(got, [{"label": "b", "type": "contains", "value": "digital", "score": 2},
                               {"label": "a", "type": "source", "value": "dc", "score": -3}])

    def test_defaults_are_valid(self):
        self.assertEqual(validate(DEFAULT_RULES), DEFAULT_RULES)
        self.assertEqual(scoring.TYPES, ("contains", "words", "regex", "size", "outside", "source"))


class TestExclude(unittest.TestCase):
    def rule(self, kind, value, score="exclude", label="no"):
        return validate([{"label": label, "type": kind, "value": value, "score": score}])

    def test_words_stand_by_themselves(self):
        r = self.rule("words", " c2c , webrip,, fan  edit ")
        self.assertEqual(r[0]["value"], "c2c, webrip, fan edit")
        for name in ("A 001 (C2C).cbr", "A 001 (webrip) (x).cbz", "A.001.Fan.Edit.cbz", "A_001_fan_edit.cbz"):
            self.assertEqual(scoring.excluded(r, name, 1, "dc"), "no", name)
        for name in ("A 001 (noc2c).cbr", "Webripper 001.cbz", "Fan Editor 001.cbz"):
            self.assertIsNone(scoring.excluded(r, name, 1, "dc"), name)

    def test_size_outside_a_range(self):
        r = self.rule("outside", "5-500")
        self.assertEqual(scoring.excluded(r, "x", 4 * MB, "dc"), "no")
        self.assertEqual(scoring.excluded(r, "x", 501 * MB, "dc"), "no")
        self.assertIsNone(scoring.excluded(r, "x", 5 * MB, "dc"))
        self.assertIsNone(scoring.excluded(r, "x", 0, "dc"))  # size unknown
        self.assertIsNone(scoring.excluded(r, "x", 900 * MB, "dc", whole=False))  # a pack or a cover

    def test_exclude_gives_no_points_and_words_can_give_some(self):
        self.assertEqual(evaluate(self.rule("words", "c2c"), "A (c2c)", 1, "dc"), (0, []))
        r = self.rule("words", "c2c", -5)
        self.assertEqual(evaluate(r, "A (c2c)", 1, "dc"), (-5, ["-5 no"]))
        self.assertIsNone(scoring.excluded(r, "A (c2c)", 1, "dc"))

    def test_refused(self):
        for kind, value, score in (("words", " , ", "exclude"), ("outside", "abc", "exclude"), ("words", "a", "drop")):
            with self.assertRaises(ValueError):
                self.rule(kind, value, score)

    def test_nothing_is_excluded_until_asked(self):
        self.assertIsNone(scoring.excluded(DEFAULT_RULES, "A 001 (c2c).cbr", 1, "dc"))


if __name__ == "__main__":
    unittest.main()
