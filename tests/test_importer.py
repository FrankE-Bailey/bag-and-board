import unittest

import importer


def files(*names, folder="Q:\\Comics\\Image\\Saga"):
    return [{"path": folder + "\\" + n, "size": 1000 + i} for i, n in enumerate(names)]


def vol(vid, name, year, issues=60, publisher="Image", deck=None):
    return {"volume_id": vid, "name": name, "start_year": year, "issues": issues, "publisher": publisher,
            "deck": deck, "cover_url": None}


def cvi(iid, num, date="2012-03-01"):
    return {"issue_id": iid, "number": num, "cover_date": date, "store_date": None, "cover_url": None}


class TestGuess(unittest.TestCase):
    def test_clean_folder_name(self):
        self.assertEqual(importer.clean_name("Saga (2012) (Digital) [Empire]"), "Saga")
        self.assertEqual(importer.clean_name("Hellblazer Vol 2"), "Hellblazer")
        self.assertEqual(importer.clean_name("Batman V2016"), "Batman")
        self.assertEqual(importer.clean_name("  "), "")

    def test_name_from_files_when_most_agree(self):
        fs = files("Saga 001 (2012).cbz", "Saga 002 (2012).cbz", "Saga 003 (2013).cbz", folder="Q:\\Comics\\Image\\stuff")
        g = importer.guess("Q:\\Comics\\Image\\stuff", fs)
        self.assertEqual((g["name"], g["year"], g["highest"], g["count"]), ("Saga", "2012", 3, 3))
        self.assertIn("image", g["above"])

    def test_name_from_folder_when_files_disagree(self):
        fs = files("Alpha 001.cbz", "Beta 002.cbz", "Gamma 003.cbz", folder="Q:\\Comics\\Image\\Saga (2012)")
        g = importer.guess("Q:\\Comics\\Image\\Saga (2012)", fs)
        self.assertEqual((g["name"], g["year"]), ("Saga", "2012"))

    def test_volume_folder_uses_parent(self):
        g = importer.guess("Q:\\Comics\\DC\\Batman\\V2016", files("001.cbz", folder="Q:\\Comics\\DC\\Batman\\V2016"))
        self.assertEqual((g["name"], g["year"]), ("Batman", "2016"))

    def test_fingerprint_changes_with_files(self):
        a = files("Saga 001.cbz", "Saga 002.cbz")
        self.assertEqual(importer.fingerprint(a), importer.fingerprint(list(reversed(a))))
        self.assertNotEqual(importer.fingerprint(a), importer.fingerprint(a[:1]))


class TestScore(unittest.TestCase):
    G = {"name": "Saga", "year": "2012", "highest": 54, "collected": False, "above": {"image", "comics"}}

    def test_full_marks(self):
        self.assertEqual(importer.score(vol("1", "Saga", "2012", 60), self.G), 40 + 35 + 15 + 10 + 5)

    def test_parts(self):
        self.assertEqual(importer.score(vol("1", "Saga", "2013", 60), self.G), 40 + 30 + 15 + 10 + 5)
        self.assertEqual(importer.score(vol("1", "Saga", "2009", 10), self.G), 40 + 10 + 5)
        self.assertEqual(importer.score(vol("1", "Saga Deluxe", "2012", 60, publisher="Other"), self.G), 35 + 15 + 5)
        trade = vol("1", "Saga", "2012", 60, deck="Collects issues 1-6")
        self.assertEqual(importer.score(trade, dict(self.G, collected=True)), 105)

    def test_preview_counts_files_matching_the_volume(self):
        fs = files("Saga 001 (2012).cbz", "Saga 002 (2012).cbz", "Saga 099 (2012).cbz", "notes.cbz")
        self.assertEqual(importer.preview(vol("1", "Saga", "2012"), [cvi("a", "1"), cvi("b", "2"), cvi("c", "3")], fs), 2)

    def test_confidence(self):
        c = importer.confidence
        self.assertEqual(c([(105, 38), (40, 0)], 40), "sure")
        self.assertEqual(c([(105, 30), (40, 0)], 40), "likely")  # under 80 % of files
        self.assertEqual(c([(85, 40), (75, 40)], 40), "likely")  # not 15 ahead
        self.assertEqual(c([(85, 40)], 40), "sure")
        self.assertEqual(c([(55, 40)], 40), "unsure")
        self.assertEqual(c([], 40), "unsure")


if __name__ == "__main__":
    unittest.main()
