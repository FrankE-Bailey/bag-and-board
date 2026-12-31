import json
import os
import tempfile
import unittest
import urllib.parse

import packs
import torrents
from activity import Activity
import filetypes
from newznab import Indexer
from sources import Hit, SourceError, folder_key
from tests.test_newznab import FakeHttp
from tests.test_search_job import Clock
from torrents import TAG, Qbit, TorrentSource, TorznabSearch

KEY, PASSWORD = "prowlarrkey123456", "hunter2hunter2"
H1, H2 = "a" * 40, "b" * 40


def feed_xml(*items):
    return ('<?xml version="1.0"?><rss version="2.0" xmlns:torznab="http://torznab.com/schemas/2015/feed"><channel>%s'
            '</channel></rss>' % "".join(items)).encode()


def item(title, guid="g", link="http://localhost:9696/1/download?apikey=%s&amp;link=x" % KEY, size=31000000, seeders=5, **attrs):
    return "<item><title>%s</title><guid>%s</guid><size>%d</size><link>%s</link>%s</item>" % (title, guid, size, link, "".join(
        '<torznab:attr name="%s" value="%s"/>' % kv for kv in dict(attrs, seeders=seeders).items()))


def searcher(*items, url="http://localhost:9696/1/api"):
    http = FakeHttp({"localhost": (200, {}, feed_xml(*items))})
    clock, said = Clock(), Activity()
    return TorznabSearch([Indexer("Prowlarr", url, KEY)], http=http, sleep=clock.sleep, clock=clock.now, feed=said), http, said


class TestTorznab(unittest.TestCase):
    def test_address_with_or_without_api(self):
        for url in ("http://localhost:9696/1", "http://localhost:9696/1/api", "http://localhost:9696/1/api/"):
            s, http, _ = searcher(url=url)
            s.search("Saga 1", 50, lambda: False)
            self.assertEqual(urllib.parse.urlsplit(http.calls[0]).path, "/1/api")

    def test_results(self):
        filetypes.use(lambda: {"pdf": False})
        self.addCleanup(filetypes.use, None)
        s, _, _ = searcher(item("Saga 001 (2012) (digital).cbz", infohash=H1.upper()), item("Saga 002", guid="dead", seeders=0),
                           item("Saga 003", guid="m", link="", magneturl="magnet:?xt=urn:btih:%s&amp;dn=x" % H2),
                           item("Saga 001-006 (2012)", guid="p" + KEY), item("Saga 001-006 (2012).cbz", guid="b"),
                           item("Saga 004 (2012).pdf", guid="pdf"), item("No link", guid="n", link="ftp://x"))
        hits = s.search("Saga", 50, lambda: False)
        self.assertEqual([(h.name, h.sources, h.pack) for h in hits], [
            ("Saga 001 (2012) (digital).cbz", 5, None), ("Saga 003", 5, None),
            ("Saga 001-006 (2012)", 5, (1, 6)), ("Saga 001-006 (2012).cbz", 5, None)])  # the last is one book
        self.assertEqual([h.key for h in hits[:2]], [H1, H2])
        self.assertTrue(hits[1].link.startswith("magnet:"))
        self.assertEqual({(h.source, h.size) for h in hits}, {("torrents", 31000000)})
        self.assertNotIn(KEY, "".join(h.id + h.key + h.name for h in hits))


class FakeQbit:
    """qBittorrent's Web API over a dict of torrents."""

    def __init__(self, login=True, new=True):
        self.torrents, self.calls, self.login, self.new = {}, [], login, new
        self.session, self.down = "none yet", False

    def __call__(self, method, url, headers, data):
        u = urllib.parse.urlsplit(url)
        path = u.path.replace("/api/v2/", "")
        q = dict(urllib.parse.parse_qsl((data or b"").decode() if method == "POST" else u.query, keep_blank_values=True))
        self.calls.append((method, path, q))
        if self.down:
            raise OSError("no answer for " + url)
        if path == "auth/login":
            if q["password"] != PASSWORD:
                return (401, {}, b"") if self.new else (200, {}, b"Fails.")
            self.session = "SID=s%d" % len(self.calls)
            return 204 if self.new else 200, {"Set-Cookie": self.session + "; HttpOnly; path=/"}, b"" if self.new else b"Ok."
        if self.login and headers.get("Cookie") != self.session:
            return 403, {}, b"Forbidden"
        if path == "app/version":
            return 200, {}, b"v5.1.0"
        if path == "torrents/add":
            self.torrents[H1] = {"hash": H1, "tags": q["tags"], "category": q.get("category"), "state": "metaDL", "progress": 0}
            return 200, {}, b"Ok."
        if path == "torrents/info":
            out = list(self.torrents.values())
            if "hashes" in q:
                out = [t for t in out if t["hash"] in q["hashes"].split("|")]
            if "tag" in q:
                out = [t for t in out if q["tag"] in t["tags"].split(", ")]
            return 200, {}, json.dumps(out).encode()
        if path == "torrents/files":
            return 200, {}, json.dumps(self.torrents[q["hash"]]["files"]).encode()
        if path in ("torrents/addTags", "torrents/removeTags"):
            t = self.torrents[q["hashes"]]
            tags = [x for x in t["tags"].split(", ") if x and x != q["tags"]] + ([q["tags"]] if path.endswith("addTags") else [])
            t["tags"] = ", ".join(tags)
            return 200, {}, b""
        return 404, {}, b""


class QbitCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.staging, self.data = os.path.join(self.tmp.name, "staging"), os.path.join(self.tmp.name, "torrents")
        os.makedirs(os.path.join(self.staging, "101"))
        os.makedirs(self.data)
        self.http, self.clock, self.said = FakeQbit(), Clock(), Activity()
        torrents.FOLLOWED.clear()
        self.src = self.make()
        self.folder = os.path.join(self.staging, "101")

    def tearDown(self):
        torrents.FOLLOWED.clear()
        self.tmp.cleanup()

    def make(self, password=PASSWORD, staging=None):
        s, _, _ = searcher()
        return TorrentSource(s, Qbit("http://localhost:8080", "frank", password, "bagandboard", http=self.http), feed=self.said,
                             staging=staging, clock=self.clock.now, threaded=False)

    def complete(self, *names, h=H1, state="stalledUP"):
        """The torrent is whole, with these files."""
        for n in names:
            p = os.path.join(self.data, n)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "wb") as f:
                f.write(n.encode())
        self.http.torrents[h].update(state=state, progress=1, save_path=self.data,
                                     files=[{"name": n, "progress": 1, "priority": 1} for n in names])

    def get(self, name="Saga 001", key="", folder=None):
        self.src.download(Hit("torrents", "P|g", name, 1, key=key, link="http://localhost:9696/1/download?apikey=" + KEY),
                          (folder or self.folder) + os.sep)

    def now(self, folder=None):
        p = self.src.progress()[folder_key(folder or self.folder)]
        return p.state, p.progress, p.error


class TestQbit(QbitCase):
    def test_login_old_and_new(self):
        for new in (True, False):
            self.http = FakeQbit(new=new)
            src = self.make()
            self.assertEqual(src.qbit.version(), "v5.1.0")
            self.http.session = "SID=other"  # the session ended
            self.assertEqual(src.qbit.version(), "v5.1.0")

    def test_a_refused_login_is_tried_once(self):
        for new in (True, False):
            self.http = FakeQbit(new=new)
            src = self.make(password="wrongwrong")
            for _ in range(3):
                with self.assertRaises(SourceError) as e:
                    src.qbit.version()
                self.assertEqual(e.exception.kind, "auth")
                self.assertNotIn("wrongwrong", str(e.exception))
            self.assertEqual([c[1] for c in self.http.calls], ["auth/login"])
            self.assertEqual(src.status(), "auth failed")

    def test_no_login_needed_or_asked_for(self):
        self.http.login = False
        self.assertEqual(Qbit("http://localhost:8080", http=self.http).version(), "v5.1.0")
        self.http.login = True
        with self.assertRaisesRegex(SourceError, "asks for a login"):
            Qbit("http://localhost:8080", http=self.http).version()

    def test_not_running_says_nothing_secret(self):
        self.http.down = True
        with self.assertRaises(SourceError) as e:
            self.get()
        self.assertEqual(str(e.exception), "qBittorrent didn't answer (OSError)")
        self.assertEqual(self.src.status(), "unreachable")


class TestDownload(QbitCase):
    def test_followed_and_copied_never_moved(self):
        self.get()
        add = next(c[2] for c in self.http.calls if c[1] == "torrents/add")
        self.assertEqual((add["category"], add["tags"]), ("bagandboard", TAG + "101"))
        self.assertEqual(self.now()[0], "downloading")
        self.http.torrents[H1].update(state="downloading", progress=0.5)
        self.assertEqual(self.now()[:2], ("downloading", 0.5))
        self.http.torrents[H1].update(state="moving", progress=1)
        self.assertEqual(self.now()[0], "downloading")
        self.assertTrue(self.src.busy())
        self.complete("Saga 001/Saga 001.cbz", "Saga 001/read me.txt")
        self.assertEqual(self.now(), ("finished", 1.0, None))
        self.assertEqual(os.listdir(self.folder), ["Saga 001.cbz"])
        self.assertTrue(os.path.isfile(os.path.join(self.data, "Saga 001", "Saga 001.cbz")))
        self.assertEqual(self.http.torrents[H1]["tags"], "")
        self.assertFalse(self.src.busy())
        self.assertEqual(self.now()[0], "finished")
        self.assertNotIn("torrents/delete", [c[1] for c in self.http.calls])
        self.assertNotIn(KEY, " ".join(e["msg"] for e in self.said.since(0)))

    def test_one_it_already_has_is_followed(self):
        self.http.torrents[H1] = {"hash": H1, "tags": "mine"}
        self.complete("Saga 001.cbz")
        self.get(key=H1)
        self.assertNotIn("torrents/add", [c[1] for c in self.http.calls])
        self.assertEqual(self.now()[0], "finished")
        self.assertEqual(self.http.torrents[H1]["tags"], "mine")

    def test_what_goes_wrong(self):
        cases = [(dict(state="error"), "stopped with an error"), (dict(state="missingFiles"), "files are missing")]
        for change, why in cases:
            self.get()
            self.http.torrents[H1].update(change)
            state, _, error = self.now()
            self.assertEqual(state, "failed")
            self.assertIn(why, error)
        for names, why in ((["a.txt"], "no comic file"), (["a/Saga 001.cbz", "a/Saga 002.cbz"], "2 comic files")):
            self.get()
            self.complete(*names)
            self.assertIn(why, self.now()[2])
            self.assertEqual(os.listdir(self.folder), [])
        self.get()
        self.now()
        self.http.torrents.clear()
        self.assertIn("removed from qBittorrent", self.now()[2])

    def test_a_dead_link(self):
        self.get()
        self.http.torrents.clear()
        self.assertEqual(self.now()[0], "queued")
        self.clock.sleep(torrents.APPEAR + 1)
        self.assertIn("couldn't fetch", self.now()[2])

    def test_a_file_outside_the_download_folder_is_never_taken(self):
        with open(os.path.join(self.tmp.name, "Saga 001.cbz"), "wb") as f:
            f.write(b"x")
        self.get()
        self.complete()
        self.http.torrents[H1]["files"] = [{"name": "../Saga 001.cbz", "progress": 1, "priority": 1}]
        self.assertIn("no comic file", self.now()[2])

    def test_no_answer_while_copying_is_tried_again(self):
        self.get()
        self.now()
        self.complete("Saga 001.cbz")
        real = self.src.qbit.files

        def files(h):
            raise SourceError("unreachable", "no answer")
        self.src.qbit.files = files
        self.assertEqual(self.now()[0], "downloading")
        self.src.qbit.files = real
        self.assertEqual(self.now()[0], "finished")

    def test_a_pack_copies_only_the_issues_wanted(self):
        folder = os.path.join(self.staging, "pack.12ab34cd")
        os.makedirs(folder)
        packs.write_manifest(folder, {"issues": [dict(issue_id="i2", comic_id="A", series="Saga", number="2", annual=False, year=2012)]})
        self.get(folder=folder)
        self.complete(*("Saga/Saga %03d (2012).cbz" % n for n in (1, 2, 3)))
        self.assertEqual(self.now(folder)[0], "finished")
        self.assertEqual(sorted(os.listdir(folder)), [packs.PACK_MARK, "Saga 002 (2012).cbz"])

    def test_followed_again_after_a_restart_but_never_twice(self):
        self.get()
        other = self.make(staging=self.staging)
        self.assertEqual(other.progress(), {})  # the first still follows it (Settings changed)
        torrents.FOLLOWED.clear()  # a restart
        self.http.torrents[H2] = {"hash": H2, "tags": TAG + "gone, x", "state": "stalledUP", "progress": 1}
        self.src = self.make(staging=self.staging)
        self.assertEqual(self.now()[0], "downloading")
        self.assertEqual(len(self.src.jobs), 1)

    def test_forget_leaves_the_torrent_in_place(self):
        self.get()
        self.now()
        self.src.forget(self.folder)
        self.assertEqual((self.src.progress(), list(self.http.torrents), self.http.torrents[H1]["tags"]), ({}, [H1], ""))


if __name__ == "__main__":
    unittest.main()
