import json
import os
import tempfile
import unittest
import urllib.parse

from activity import Activity
from newznab import Indexer, NewznabSearch, UsenetSource
from sabnzbd import SAB
from sources import Hit, SourceError, folder_key

SAB_KEY = "sabkey0123456789abcdef"
NZB = "https://api.althub.example/getnzb/g1.nzb&r=idxkey99887766"


class FakeHttp:
    def __init__(self, answers=None):
        self.answers, self.calls = answers or {}, []

    def __call__(self, url, headers):
        self.calls.append(url)
        mode = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query)).get("mode")
        a = self.answers.get(mode, (200, {}, b"{}"))
        if isinstance(a, Exception):
            raise a
        if callable(a):
            a = a()
        if isinstance(a, dict):
            a = (200, {}, json.dumps(a).encode())
        return a


def sab(answers=None):
    http = FakeHttp(answers)
    return SAB("http://localhost:8085/", SAB_KEY, "comics", http=http), http


class TestSAB(unittest.TestCase):
    def test_add_url_params(self):
        s, http = sab({"addurl": {"status": True, "nzo_ids": ["SABnzbd_nzo_1"]}})
        self.assertEqual(s.add_url(NZB, "i42"), "SABnzbd_nzo_1")
        u = urllib.parse.urlsplit(http.calls[0])
        self.assertEqual((u.hostname, u.port, u.path), ("localhost", 8085, "/api"))
        q = dict(urllib.parse.parse_qsl(u.query))
        self.assertEqual(q, {"mode": "addurl", "name": NZB, "nzbname": "i42", "cat": "comics", "output": "json",
                             "apikey": SAB_KEY})

    def test_remove_drops_queue_and_history_with_files(self):
        s, http = sab()
        s.remove("SABnzbd_nzo_1")
        got = [dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(c).query)) for c in http.calls]
        self.assertEqual([(q["mode"], q["name"], q["value"], q["del_files"]) for q in got],
                         [("queue", "delete", "SABnzbd_nzo_1", "1"), ("history", "delete", "SABnzbd_nzo_1", "1")])

    def test_queue_history_version(self):
        s, _ = sab({"queue": {"queue": {"slots": [{"nzo_id": "n1", "percentage": "42", "status": "Downloading"}]}},
                    "history": {"history": {"slots": [{"nzo_id": "n2", "status": "Completed", "storage": "x",
                                                       "fail_message": ""}]}},
                    "version": {"version": "5.1.3"}})
        self.assertEqual(s.queue(), {"n1": {"percentage": "42", "status": "Downloading", "name": None}})
        self.assertEqual(s.history()["n2"]["status"], "Completed")
        self.assertEqual(s.version(), "5.1.3")

    def test_sab_key_never_logged(self):
        s, _ = sab({"addurl": {"status": False, "error": "API Key Incorrect " + SAB_KEY + " " + NZB}})
        with self.assertRaises(SourceError) as e:
            s.add_url(NZB, "i1")
        self.assertEqual(e.exception.kind, "auth")
        self.assertNotIn(SAB_KEY, str(e.exception))
        self.assertNotIn("idxkey99887766", str(e.exception))
        s, _ = sab({"addurl": OSError("http://localhost:8085/api?apikey=%s&name=%s" % (SAB_KEY, NZB))})
        with self.assertRaises(SourceError) as e:
            s.add_url(NZB, "i1")
        self.assertNotIn(SAB_KEY, str(e.exception))
        self.assertNotIn("idxkey99887766", str(e.exception))

    def test_sab_down_is_unreachable(self):
        s, _ = sab({"version": OSError("refused")})
        with self.assertRaises(SourceError) as e:
            s.version()
        self.assertEqual(e.exception.kind, "unreachable")
        src = UsenetSource(NewznabSearch([Indexer("AltHub", "https://x", "k")]), s, recycle=lambda p: None)
        self.assertEqual(src.status(), "unreachable")
        s, _ = sab({"version": (200, {}, b"<html>login</html>")})
        with self.assertRaises(SourceError) as e:
            s.version()
        self.assertEqual(e.exception.kind, "unreachable")


class TestUsenetSource(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.target = os.path.join(self.tmp.name, "staging", "i42")
        os.makedirs(self.target)
        self.storage = os.path.join(self.tmp.name, "sab", "complete", "i42")
        self.recycled, self.feed = [], Activity()
        self.answers = {"addurl": {"status": True, "nzo_ids": ["n1"]},
                        "queue": {"queue": {"slots": []}}, "history": {"history": {"slots": []}},
                        "version": {"version": "5.1.3"}}
        self.s, self.http = sab(self.answers)
        self.src = UsenetSource(NewznabSearch([Indexer("AltHub", "https://x", "idxkey99887766")]), self.s,
                                recycle=self.recycled.append, feed=self.feed)
        self.src.download(Hit("usenet", "AltHub|g1", "Batman 402", 10, link=NZB), self.target + os.sep)

    def tearDown(self):
        self.tmp.cleanup()

    def history(self, status, fail=""):
        self.answers["history"] = {"history": {"slots": [{"nzo_id": "n1", "status": status, "storage": self.storage,
                                                          "fail_message": fail}]}}

    def put(self, rel, data=b"comic"):
        p = os.path.join(self.storage, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(data)

    def test_download_names_the_nzb_after_the_issue(self):
        q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(self.http.calls[0]).query))
        self.assertEqual((q["mode"], q["nzbname"]), ("addurl", "i42"))
        self.assertEqual(self.src.progress()[folder_key(self.target)].state, "queued")

    def test_progress_from_queue(self):
        self.answers["queue"] = {"queue": {"slots": [{"nzo_id": "n1", "percentage": "37", "status": "Downloading"}]}}
        p = self.src.progress()[folder_key(self.target)]
        self.assertEqual((p.state, p.progress), ("downloading", 0.37))

    def test_completed_moves_files_into_staging(self):
        self.put(os.path.join("sub", "deeper", "Batman 402 (1986).cbz"))
        self.put("Batman 402.nfo", b"nfo")
        self.assertTrue(self.src.busy())
        self.history("Completed")
        p = self.src.progress()[folder_key(self.target)]
        self.assertEqual((p.state, p.progress), ("finished", 1.0))
        self.assertFalse(self.src.busy())
        self.assertEqual(os.listdir(self.target), ["Batman 402 (1986).cbz"])
        self.assertEqual(self.recycled, [self.storage])
        self.src.progress()
        self.assertEqual(self.recycled, [self.storage])  # moved once

    def test_completed_name_clash_fails(self):
        self.put("Batman 402 (1986).cbz", b"new")
        with open(os.path.join(self.target, "Batman 402 (1986).cbz"), "wb") as f:
            f.write(b"old")
        self.history("Completed")
        p = self.src.progress()[folder_key(self.target)]
        self.assertEqual(p.state, "failed")
        self.assertIn("Batman 402 (1986).cbz", p.error)
        with open(os.path.join(self.target, "Batman 402 (1986).cbz"), "rb") as f:
            self.assertEqual(f.read(), b"old")
        self.assertTrue(os.path.exists(os.path.join(self.storage, "Batman 402 (1986).cbz")))
        self.assertEqual(self.recycled, [])

    def test_completed_with_no_comic_fails(self):
        self.put("readme.txt")
        self.history("Completed")
        p = self.src.progress()[folder_key(self.target)]
        self.assertEqual(p.state, "failed")
        self.assertEqual(self.recycled, [])

    def test_failed_reports_fail_message(self):
        self.history("Failed", "Out of retention")
        p = self.src.progress()[folder_key(self.target)]
        self.assertEqual((p.state, p.error), ("failed", "SABnzbd: Out of retention"))

    def test_sab_down_keeps_last_progress(self):
        self.answers["queue"] = OSError("refused")
        with self.assertRaises(SourceError):
            self.src.progress()
        self.assertFalse(any(SAB_KEY in json.dumps(e) for e in self.feed.since(0)))


if __name__ == "__main__":
    unittest.main()


class TestUsenetAfterRestart(unittest.TestCase):
    def test_sab_jobs_named_after_a_staging_folder_are_adopted(self):
        with tempfile.TemporaryDirectory() as tmp:
            staging = os.path.join(tmp, "staging")
            os.makedirs(os.path.join(staging, "i77"))
            storage = os.path.join(tmp, "sab", "i77")
            os.makedirs(storage)
            with open(os.path.join(storage, "X 001.cbz"), "wb") as f:
                f.write(b"c")
            s, _ = sab({"queue": {"queue": {"slots": [{"nzo_id": "q1", "filename": "unrelated", "percentage": "5",
                                                         "status": "Downloading"}]}},
                        "history": {"history": {"slots": [{"nzo_id": "n9", "name": "i77", "status": "Completed",
                                                           "storage": storage, "fail_message": ""}]}}})
            recycled = []
            src = UsenetSource(NewznabSearch([Indexer("A", "https://x", "k")]), s, recycle=recycled.append,
                               feed=Activity(), staging=staging)
            got = src.progress()
            self.assertEqual(got[folder_key(os.path.join(staging, "i77"))].state, "finished")
            self.assertEqual(os.listdir(os.path.join(staging, "i77")), ["X 001.cbz"])
            self.assertEqual(recycled, [storage])
            self.assertEqual(len(got), 1)  # a SAB job not named after a staging folder isn't ours
