import unittest

import naming
from naming import DEFAULT_TEMPLATE, render, safe_component, series_folder, validate
from tests.paths import P


def r(values, ext=".cbz", template=DEFAULT_TEMPLATE):
    return render(template, values, ext)


class TestNaming(unittest.TestCase):
    def test_spec_example(self):
        self.assertEqual(r({"series": "Batman", "number": "402", "year": 1986, "tags": ["digital", "Empire"]}, ".CBZ"),
                         "Batman 402 (1986) (digital) (Empire).cbz")

    def test_matches_library_names(self):
        self.assertEqual(r({"series": "Flashpoint: Wonder Woman and the Furies", "number": "1", "year": 2011,
                            "tags": []}, ".cbr"), "Flashpoint Wonder Woman and the Furies 001 (2011).cbr")
        self.assertEqual(r({"series": "2000 AD", "number": "2039", "year": 2017}, ".cbr"), "2000 AD 2039 (2017).cbr")

    def test_number_padding(self):
        for n, want in (("1", "001"), ("1.5", "001.5"), ("0.5", "000.5"), ("-1", "-001"), ("AU", "AU")):
            self.assertEqual(r({"series": "X", "number": n}), "X %s.cbz" % want, n)

    def test_empty_fields_drop_with_their_brackets(self):
        self.assertEqual(r({"series": "Batman", "number": "402"}), "Batman 402.cbz")
        self.assertEqual(r({"series": "Batman", "number": "402"}, template="{series} {number} [{group}]"),
                         "Batman 402.cbz")

    def test_field_formats(self):
        t = "{series} {number} {height} {size} {cover_date} {source}"
        self.assertEqual(r({"series": "X", "number": "1", "height": 3056, "size": 28_940_000,
                            "cover_date": "2011-06-01", "source": "dc"}, template=t),
                         "X 001 3056px 27.6 MB 2011-06 DC.cbz")

    def test_safe_component(self):
        self.assertEqual(safe_component("What If?"), "What If")
        self.assertEqual(safe_component("AC/DC"), "AC-DC")
        self.assertEqual(safe_component("Batman."), "Batman")
        self.assertEqual(safe_component("CON"), "_CON")
        # Mylar's own rule (helpers.filesafe), so new names match the 24,000 files Mylar named
        self.assertEqual(safe_component("Batman: Legends of the Dark Knight"), "Batman Legends of the Dark Knight")
        self.assertEqual(safe_component("Terry Moore's Strangers in Paradise"), "Terry Moores Strangers in Paradise")
        self.assertEqual(safe_component("Hey, Kids! \"Comics\""), "Hey Kids Comics")
        self.assertEqual(safe_component("Spider-Man\u2014Noir"), "Spider-Man - Noir")
        self.assertEqual(safe_component("Pok\u00e9mon *Adventures*"), "Pokemon -Adventures-")
        self.assertEqual(safe_component("Spider\u2019s Web"), "Spiders Web")
        self.assertEqual(safe_component("A <b> | c"), "A b c")
        self.assertEqual(safe_component("\u9b3c\u6ec5"), "\u9b3c\u6ec5")  # nothing left in ASCII: keep it
        long = safe_component("word " * 40)
        self.assertLessEqual(len(long), 150)
        self.assertFalse(long.endswith(" "))

    def test_series_folder(self):
        self.assertEqual(series_folder(P("Q:\\C"), "DC Comics", "Batman: Year One", 1987),
                         P("Q:\\C\\DC Comics\\Batman Year One\\V1987"))
        self.assertEqual(series_folder(P("Q:\\C"), None, "X", "2001"), P("Q:\\C\\Unknown\\X\\V2001"))
        self.assertEqual(series_folder(P("Q:\\C"), "Image", "X", None), P("Q:\\C\\Image\\X"))

    def test_validate(self):
        self.assertEqual(validate("  {series} {number}  "), "{series} {number}")
        for bad in ("{series} {number} {title}", "{number} ({year})", "{series} ({year})", "{series}\\{number}",
                    "{series}: {number}", "", "{series} {number}" + "x" * 200):
            with self.assertRaises(ValueError, msg=bad):
                validate(bad)
        self.assertEqual(naming.FIELDS[0], "series")


class TestFit(unittest.TestCase):
    """A name too long for its folder drops its tags (all but the ones kept), then shortens the series."""
    FOLDER = P("Q:\\") + "f" * 100
    V = dict(series="True Lives of the Fabulous Killjoys National Anthem", number="6", year="2021",
             tags=["Cover C Chippendale Variant", "Digital", "MikeNY76-Empire"], group="MikeNY76-Empire")

    def test_a_name_that_fits_is_the_template_name(self):
        self.assertEqual(naming.fit(DEFAULT_TEMPLATE, self.V, ".cbz", self.FOLDER, 240),
                         render(DEFAULT_TEMPLATE, self.V, ".cbz"))

    def test_tags_go_first_but_the_kept_ones_stay(self):
        name = naming.fit(DEFAULT_TEMPLATE, self.V, ".cbz", self.FOLDER, 205, keep=["Cover C Chippendale Variant"])
        self.assertEqual(name, "True Lives of the Fabulous Killjoys National Anthem 006 (2021) "
                               "(Cover C Chippendale Variant).cbz")

    def test_then_the_series_is_shortened(self):
        name = naming.fit(DEFAULT_TEMPLATE, self.V, ".cbz", self.FOLDER, 175, keep=["Cover C Chippendale Variant"])
        self.assertLess(len(self.FOLDER) + 1 + len(name), 175)
        self.assertTrue(name.startswith("True Lives of the"))
        self.assertTrue(name.endswith(" 006 (2021) (Cover C Chippendale Variant).cbz"), name)
        self.assertNotIn("Digital", name)

    def test_a_suffix_is_made_room_for(self):
        name = naming.fit(DEFAULT_TEMPLATE, self.V, ".cbz", self.FOLDER, 175, keep=["Cover C Chippendale Variant"],
                          suffix=" (2)")
        self.assertLess(len(self.FOLDER) + 1 + len(name), 175)
        self.assertTrue(name.endswith(" (Cover C Chippendale Variant) (2).cbz"), name)

    def test_a_folder_too_long_for_any_name_gives_the_template_name(self):
        # the caller holds it: there's no name short enough to be worth filing
        self.assertEqual(naming.fit(DEFAULT_TEMPLATE, self.V, ".cbz", P("Q:\\") + "f" * 230, 240),
                         render(DEFAULT_TEMPLATE, self.V, ".cbz"))


if __name__ == "__main__":
    unittest.main()
