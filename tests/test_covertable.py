import unittest

import covertable


def page(*rows, head=("Cover", "Name", "Creator(s)", "Sidebar Location")):
    cells = lambda tag, r: "<tr>%s</tr>" % "".join("<%s>%s</%s>" % (tag, x, tag) for x in r)
    return ("<p>Story.</p><h4>List of covers and their creators:</h4><table><thead>%s</thead><tbody>%s</tbody></table><p>Notes</p>"
            % (cells('th', head), "".join(cells("td", r) for r in rows)))


BLOOD = page(("A", "Cover A", "Audrey Mok", "1"), ("B", "Cover B", "Laura Braga", "3"), ("C", "Cover C", "Rebekah Isaacs", "4"),
             ("&nbsp;", "Stadium Comics", "Julius Ohta", "2"))
HARLEY = page(("Reg", "Regular Cover", "Amanda Conner", "1"), ("Var", "1:25 Variant Cover", "Chad Hardin &amp; Alex Sinclair", "2"),
              ("Var", "Looney Tunes Variant Cover", "Spike Brandt", "3"))


class TestRead(unittest.TestCase):
    def test_the_variants_in_the_order_of_their_pictures(self):
        self.assertEqual(covertable.read(BLOOD), (["Stadium Comics Julius Ohta", "Cover B Laura Braga", "Cover C Rebekah Isaacs"], True))
        self.assertEqual(covertable.read(HARLEY)[0], ["1:25 Chad Hardin & Alex Sinclair", "Looney Tunes Spike Brandt"])

    def test_three_columns(self):
        t = page(("A", "Marc Ellerby (a), X Y (c)", "1"), ("B", "James Lloyd", "2"), head=("Cover Name", "Creator(s)", "Sidebar Location"))
        self.assertEqual(covertable.read(t), (["Cover B James Lloyd"], True))

    def test_a_place_that_is_missing_or_said_twice_gives_no_order(self):
        for last in ("Missing", "1", "9"):
            t = page(("A", "Cover A", "Audrey Mok", "1"), ("B", "Cover B", "Laura Braga", last))
            names, ordered = covertable.read(t)
            self.assertFalse(ordered, last)
            self.assertIn("Cover B Laura Braga", names)

    def test_nothing_to_read(self):
        for d in (None, "", "<p>x</p>", "<h4>List of covers</h4>", "<h4>List of covers</h4><table></table>",
                  page(("A", "Cover A")), "<table><tr><td>1</td></tr></table>"):
            self.assertEqual(covertable.read(d), ([], False), d)


class TestTie(unittest.TestCase):
    def test_by_order_when_nothing_is_named(self):
        self.assertEqual(covertable.tie(["Variant Cover"] * 3, *covertable.read(BLOOD)), {0: (0, False), 1: (1, False), 2: (2, False)})

    def test_a_name_that_breaks_the_order_ends_it(self):
        # Harley Quinn #22: Metron has them the other way round
        self.assertEqual(covertable.tie(["Looney Tunes Variant Cover", "Variant Cover"], *covertable.read(HARLEY)), {0: (1, True), 1: (0, False)})
        rows = ["Jen Bartel", "Mark Brooks", "Adi Granov"]
        self.assertEqual(covertable.tie(["Mark Brooks Variant", "Variant", "Variant"], rows, True), {0: (1, True)})

    def test_a_name_that_keeps_the_order_lets_it_stand(self):
        self.assertEqual(covertable.tie(["Jen Bartel Variant", "Variant", "Variant"], ["Jen Bartel", "Mark Brooks", "Adi Granov"], True),
                         {0: (0, True), 1: (1, False), 2: (2, False)})

    def test_no_guess_when_the_numbers_differ_or_there_is_no_order(self):
        self.assertEqual(covertable.tie(["Variant Cover"] * 2, *covertable.read(BLOOD)), {})
        self.assertEqual(covertable.tie(["Variant"] * 2, ["Jen Bartel", "Mark Brooks"], False), {})

    def test_no_guess_against_what_a_picture_is_called(self):
        self.assertEqual(covertable.tie(["Skottie Young Variant", "Variant"], ["Jen Bartel", "Mark Brooks"], True), {})


if __name__ == "__main__":
    unittest.main()
