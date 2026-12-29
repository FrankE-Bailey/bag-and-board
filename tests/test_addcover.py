import io
import os
import unittest
import zipfile

import addcover
from tests.test_filing import FilerCase, png


class Reply(io.BytesIO):
    def __init__(self, body, url="https://pics.example/a.png"):
        super().__init__(body)
        self.url = url

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class TestAddCover(FilerCase):
    def setUp(self):
        super().setUp()
        self.asked, self.reply = [], png(1800)
        self.x = addcover.AddCover(self.filer, self.open, lambda host: ["93.184.216.34"], lambda folder: 1e12)

    def open(self, req, timeout=None):
        self.asked.append(req)
        if isinstance(self.reply, Exception):
            raise self.reply
        return Reply(self.reply)

    def save(self, name="Cover B Hack", data=None, **kw):
        return self.x.save(kw.get("cid", "X"), kw.get("iid", "i1"), False, name, png(1800) if data is None else data)

    def test_saved_as_a_one_page_comic_named_like_the_others(self):
        got = self.save()
        want = os.path.join(self.folder, "Variants", "X 001 (2011) (Cover B Hack Variant) (cover only) (digital).cbz")
        self.assertEqual((got["saved"], got["name"]), (1, os.path.basename(want)))
        with zipfile.ZipFile(want) as z:
            self.assertEqual((z.namelist(), z.read("0001.png")), (["0001.png"], png(1800)))
        self.assertEqual(self.lib.noted, [("i1", want, 1800, "X", False)])
        self.assertIn("added", " ".join(self.said()))

    def test_only_isnt_said_twice(self):
        for typed in ("Cover B Hack variant cover only", "Cover B Hack (Cover Only)", "Cover B Hack Variant Only"):
            self.assertEqual(addcover.cover_label(typed), "Cover B Hack Variant", typed)
        self.assertEqual(addcover.cover_label("Members Only"), "Members Only Variant")

    def test_undone_like_any_other(self):
        got = self.save()
        self.assertEqual(self.journal.undo(got["batch"]), [])
        self.assertEqual(self.binned, [got["name"]])

    def test_the_same_picture_twice(self):
        self.save()
        got = self.save("Cover C")
        self.assertEqual((got["saved"], got["batch"]), (0, None))
        self.assertIn("already there", got["skipped"][0])

    def test_refused(self):
        for kw in (dict(name=""), dict(name="Variant Cover"), dict(name=5), dict(data=b"<html>"), dict(data=b""),
                   dict(data=png(300)), dict(data=b"GIF89a" + b"0" * 99), dict(iid="nope")):
            with self.assertRaises(ValueError, msg=str(kw)[:60]):
                self.save(**kw)
        self.x.free = lambda folder: 1000
        with self.assertRaises(ValueError):
            self.save()
        self.assertFalse(os.path.exists(os.path.join(self.folder, "Variants")))

    def test_fetches_a_picture(self):
        self.assertEqual(self.x.fetch(" https://pics.example/a.png "), (png(1800), "png"))
        self.assertEqual(self.asked[0].get_header("User-agent"), "BagAndBoard/1.0")

    def test_only_pictures_on_the_open_web(self):
        for url in ("file:///c:/x.png", "ftp://a/b.png", "nonsense", "", None, "https://user:pw@pics.example/a.png", "https://pics.example:8080/a.png"):
            with self.assertRaises(ValueError, msg=url):
                self.x.fetch(url)
        for ip in ("127.0.0.1", "192.168.1.1", "10.0.0.1", "169.254.169.254", "::1", "::ffff:192.168.1.1"):
            self.x.resolve = lambda host, ip=ip: ["93.184.216.34", ip]
            with self.assertRaises(ValueError, msg=ip):
                self.x.fetch("https://pics.example/a.png")
        self.assertEqual(self.asked, [])

    def test_a_redirect_is_checked_too(self):
        r = addcover.Redirects(lambda url: (_ for _ in ()).throw(ValueError("no")))
        with self.assertRaises(ValueError):
            r.redirect_request(None, None, 302, "", {}, "http://127.0.0.1/")

    def test_what_isnt_a_picture_or_doesnt_come(self):
        for bad in (b"<html>page</html>", b"", OSError("down"), b"\x89PNG" + b"0" * (addcover.MAX_BYTES + 1)):
            self.reply = bad
            with self.assertRaises(ValueError):
                self.x.fetch("https://pics.example/a.png")


if __name__ == "__main__":
    unittest.main()
