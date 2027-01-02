"""Comics holding more than one cover that their file names don't mention: found by pages named as another cover
("Nemesis 001 cover-b.jpg"), for a person to look at on the Extra covers page.

Every comic's page names are read once, slowly, on a thread, the way possible bundles are found."""
import logging

import extracovers
import reader
from bundle_finder import BundleFinder

log = logging.getLogger("bundle_finder")


class CoverFinder(BundleFinder):
    # a collected edition's cover gallery isn't an issue's extra covers
    _FILES = ("from files f join series s on s.comic_id = f.comic_id left join cover_guesses g on g.key = f.key "
              "where f.issue_id is not null and f.variant is null and s.format in ('issues', 'oneshot') ")

    def check(self, key, path, size, mtime):
        """Read one file's page names and remember how many are named as another cover."""
        n = len(extracovers.named_covers(reader.page_names(self.names(path))))
        self._q("insert or replace into cover_guesses (key, size, mtime, covers) values (?, ?, ?, ?)", (key, size, mtime, n), write=True)
        return n

    def found(self) -> dict:
        """{file key: how many of its pages are named as another cover}, for those with any."""
        return dict(self._kept("select g.key, g.covers " + self._FILES + "and g.covers > 0"))

    def _said(self, n):
        log.info("extra covers: looked inside %d comics, %d hold more covers", n, len(self.found()))
