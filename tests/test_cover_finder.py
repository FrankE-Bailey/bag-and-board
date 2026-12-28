from cover_finder import CoverFinder
from tests.test_bundles import CatalogueCase


class TestCoverFinder(CatalogueCase):
    PATH = "q:\\x\\Series A 001.cbz"

    def setUp(self):
        super().setUp()
        self.file = dict(key="k1", path=self.PATH, comic_id="A", issue_id="a1", annual=0, how="number", kind="digital")
        self.variant = dict(self.file, key="k2", path="q:\\x\\Variants\\b.cbz", variant="variant")
        self.cat.replace_files([self.file, self.variant], 1000.0)
        self.pages, self.looked = ["ComicInfo.xml", "x cover-a.jpg", "x cover-b.jpg", "x p01.jpg", "x r-cover.jpg"], []

        def names(path):
            self.looked.append(path)
            return self.pages
        self.f = CoverFinder(self.cat.path, names, sleep=lambda s: None, exists=lambda p: True)

    def test_looked_at_once_until_it_changes(self):
        self.assertEqual((self.f.progress(), self.f.found()), ({"checked": 0, "total": 1}, {}))
        self.assertEqual((self.f.run_once(), self.f.run_once(), self.looked), (1, 0, [self.PATH]))
        self.assertEqual((self.f.progress(), self.f.found()), ({"checked": 1, "total": 1}, {"k1": 1}))
        self.pages = ["x cover-a.jpg", "x p01.jpg"]
        self.cat.replace_files([dict(self.file, size=99, mtime=5)], 2000.0)
        self.assertEqual((self.f.run_once(), self.f.found()), (1, {}))

    def test_a_file_that_cant_be_read_is_nothing(self):
        self.pages = []
        self.f.run_once()
        self.assertEqual(self.f.found(), {})
