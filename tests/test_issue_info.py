import unittest

import issue_info

RAW = {
    "id": 101, "name": "The Long Halloween, Part One", "cover_date": "1996-12-01", "store_date": "1996-10-01",
    "site_detail_url": "https://comicvine.gamespot.com/x/4000-101/",
    "description": "<p>Batman meets <b>Holiday</b>.</p><p>Gordon &amp; Dent make a pact.<br>At midnight.</p>"
                   "<h4>List of covers and their creators:</h4><table><tr><td>Reg</td><td>Tim Sale</td></tr></table>"
                   "<ul><li>One</li><li>Two</li></ul><script>alert(1)</script>",
    "person_credits": [{"id": 1, "name": "Jeph Loeb", "role": "writer"},
                       {"id": 2, "name": "Tim Sale", "role": "penciler, inker, cover"},
                       {"id": 3, "name": "Gregory Wright", "role": "colorist"},
                       {"id": 4, "name": "Richard Starkings", "role": "letterer"},
                       {"id": 5, "name": "Archie Goodwin", "role": "editor"},
                       {"id": 6, "name": "Nobody", "role": ""}],
    "character_credits": [{"id": 10, "name": "Batman"}, {"id": 11, "name": "Harvey Dent"}],
    "team_credits": [{"id": 20, "name": "GCPD"}],
    "location_credits": [{"id": 30, "name": "Gotham City"}],
    "story_arc_credits": [{"id": 40, "name": "The Long Halloween"}],
    "concept_credits": None,
    "first_appearance_characters": [{"id": 12, "name": "Holiday"}],
    "characters_died_in": [{"id": 13, "name": "Johnny Viti"}],
}


class TestPlainText(unittest.TestCase):
    def test_paragraphs_breaks_lists_and_entities(self):
        self.assertEqual(issue_info.plain_text(RAW["description"]),
                         ["Batman meets Holiday.", "Gordon & Dent make a pact.\nAt midnight.", "• One", "• Two"])

    def test_nothing(self):
        self.assertEqual(issue_info.plain_text(None), [])
        self.assertEqual(issue_info.plain_text("<p> </p>"), [])


class TestShape(unittest.TestCase):
    def test_shape(self):
        s = issue_info.shape(RAW)
        self.assertEqual((s["title"], s["cover_date"], s["store_date"], s["url"]),
                         ("The Long Halloween, Part One", "1996-12-01", "1996-10-01", RAW["site_detail_url"]))
        self.assertEqual([(r["role"], [p["name"] for p in r["people"]]) for r in s["credits"]],
                         [("Writer", ["Jeph Loeb"]), ("Penciler", ["Tim Sale"]), ("Inker", ["Tim Sale"]),
                          ("Colorist", ["Gregory Wright"]), ("Letterer", ["Richard Starkings"]),
                          ("Cover", ["Tim Sale"]), ("Editor", ["Archie Goodwin"]), ("Other", ["Nobody"])])
        self.assertEqual(s["credits"][0]["people"][0], {"id": "1", "name": "Jeph Loeb", "kind": "person"})
        self.assertEqual([(g["label"], [x["name"] for x in g["items"]], g["items"][0]["kind"]) for g in s["groups"]],
                         [("Characters", ["Batman", "Harvey Dent"], "character"), ("Teams", ["GCPD"], "team"),
                          ("Story arcs", ["The Long Halloween"], "arc"), ("Places", ["Gotham City"], None),
                          ("First appearances", ["Holiday"], "character"), ("Died", ["Johnny Viti"], "character")])
        self.assertEqual(s["summary"][0], "Batman meets Holiday.")

    def test_a_safe_url_only(self):
        self.assertIsNone(issue_info.shape(dict(RAW, site_detail_url="javascript:alert(1)"))["url"])

    def test_empty(self):
        s = issue_info.shape({})
        self.assertEqual((s["title"], s["credits"], s["groups"], s["summary"], s["url"]), (None, [], [], [], None))


if __name__ == "__main__":
    unittest.main()
