"""Start the real app in a scratch folder with made-up comics and use its main features, on any system:
python tools/smoke.py. Nothing outside the scratch folder is touched, except that one made-up comic goes to the
Recycle Bin or Trash. Exit 1 when something didn't work."""
import json
import os
import shutil
import socket
import sqlite3
import struct
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def png(height, width=1988):
    return b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR" + struct.pack(">II", width, height) + b"\x08\x02\0\0\0"


def comic(path, height=3056, pages=8):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with zipfile.ZipFile(path, "w") as z:
        for n in range(pages):
            z.writestr("p%02d.png" % n, png(height + n))
    os.utime(path, (1e9, 1e9))


class App:
    def __init__(self, folder):
        self.folder, self.bad = folder, 0
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        self.proc = None

    def start(self):
        with open(os.path.join(self.folder, "out.txt"), "ab") as out:
            self.proc = subprocess.Popen([sys.executable, "server.py"], cwd=self.folder, stdout=out, stderr=out,
                                         stdin=subprocess.DEVNULL)
        for _ in range(120):
            try:
                return self.call("/api/health")
            except OSError:
                if self.proc.poll() is not None:
                    break
                time.sleep(0.5)
        with open(os.path.join(self.folder, "out.txt"), encoding="utf-8", errors="replace") as f:
            raise SystemExit("The app didn't start:\n" + f.read()[-3000:])

    def stop(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            self.proc.wait(30)

    def call(self, path, body=None, raw=False):
        req = urllib.request.Request("http://127.0.0.1:%d%s" % (self.port, path), headers={"Content-Type": "application/json"},
                                     data=None if body is None else json.dumps(body).encode())
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                data = r.read()
                return r.status, data if raw else json.loads(data)
        except urllib.error.HTTPError as e:
            return e.code, e.read()[:300].decode("utf-8", "replace")

    def check(self, what, ok, got=""):
        print("%-5s %s%s" % ("ok" if ok else "FAIL", what, "" if ok else "  <- %s" % (got,)), flush=True)
        self.bad += not ok


def main():
    scratch = os.path.realpath(tempfile.mkdtemp(prefix="bagandboard-"))
    app_dir, lib, drop = (os.path.join(scratch, n) for n in ("app", "Comics", "drop"))
    shutil.copytree(ROOT, app_dir, ignore=shutil.ignore_patterns(".git", ".superpowers", "data", "logs", "promo", "config.ini",
                                                                 "__pycache__", "tests"))
    os.makedirs(lib)
    os.makedirs(drop)
    app = App(app_dir)
    with open(os.path.join(app_dir, "config.ini"), "w", encoding="utf-8") as f:
        f.write("[app]\nport = %d\nstaging_dir = %s\n[airdcpp]\nurl = http://127.0.0.1:9\n[library]\nroots = %s\n"
                % (app.port, os.path.join(scratch, "staging"), lib))
    try:
        st, health = app.start()
        app.check("starts", st == 200)
        app.check("searches GetComics alone until more is set up",
                  health.get("sources") == {"dc": "off", "easynews": "off", "usenet": "off", "getcomics": "ok", "torrents": "off",
                                             "soulseek": "off"}, health)
        app.stop()
        batman = os.path.join(lib, "DC Comics", "Batman", "V2016")
        c = sqlite3.connect(os.path.join(app_dir, "data", "app.db"))
        with c:
            c.execute("insert into series (comic_id, name, year, publisher, location) values ('1', 'Batman', '2016', 'DC Comics', ?)",
                      (batman,))
            c.executemany("insert into issues (issue_id, comic_id, series_name, number, int_number, status, issue_date, annual, "
                          "deleted, source) values (?, '1', 'Batman', ?, ?, 'Wanted', '2016-08-01', 0, 0, 'app')",
                          [("i%d" % n, str(n), n) for n in range(1, 6)])
        c.close()
        comic(os.path.join(batman, "Batman 001 (2016) (3 covers) (digital).cbz"))
        comic(os.path.join(batman, "Batman 002 (2016) (digital).cbz"))
        app.start()
        for _ in range(60):
            lib_now = app.call("/api/library")[1]
            if lib_now.get("state") == "done" and lib_now.get("matched") == 2:
                break
            time.sleep(0.5)
        app.check("scans the library and matches its files", lib_now.get("matched") == 2, lib_now)
        app.check("shows its pages", all(app.call(p, raw=True)[0] == 200 for p in ("/", "/static/js/main.js", "/static/app.css")))
        st, feed = app.call("/opds/series/1", raw=True)
        app.check("serves OPDS", st == 200 and b"Batman #1" in feed, feed)
        files = app.call("/api/extra-covers")[1]["files"]
        app.check("finds the comic with extra covers", len(files) == 1, files)
        key = files[0]["key"]
        st, page = app.call("/api/read/page?key=%s&n=0" % urllib.parse.quote(key, safe=""), raw=True)
        app.check("reads a page", st == 200 and page[:4] == b"\x89PNG", page)
        app.check("answers for connecting covers", app.call("/api/connecting")[0] == 200)
        st, saved = app.call("/api/extra-covers/save", {"key": key, "picks": [{"n": 2, "name": "Smoke Test"}]})
        app.check("saves an extra cover", st == 200 and saved["saved"] == 1, saved)
        folder = os.path.join(batman, "Variants")
        st, undone = app.call("/api/journal/%s/undo" % saved["batch"], {})
        left = os.listdir(folder) if os.path.isdir(folder) else []
        app.check("sends it to the Recycle Bin or Trash on undo", st == 200 and not undone["problems"] and not left, (undone, left))
        st, got = app.call("/api/settings", {"drop_folder": drop})
        app.check("takes a drop folder", st == 200, got)
        comic(os.path.join(drop, "Batman 003 (2016) (digital).cbz"))
        comic(os.path.join(drop, "Batman 004 (2016) (digital).cbr"))  # a ZIP under the wrong name
        comic(os.path.join(drop, "Nothing Here 001 (2016).cbz"))
        app.call("/api/drop/scan", {})
        time.sleep(62)  # a file must sit unchanged for a minute
        app.call("/api/drop/scan", {})
        have = sorted(os.listdir(batman))
        app.check("files comics from it", any(" 003 " in n for n in have) and any(" 004 " in n and n.endswith(".cbz") for n in have), have)
        waiting = app.call("/api/drop")[1]["waiting"]
        app.check("flags the one it can't match", [w["name"] for w in waiting] == ["Nothing Here 001 (2016).cbz"], waiting)
        st, aside = app.call("/api/drop/aside", {"paths": [w["path"] for w in waiting]})
        app.check("sets it aside", st == 200 and os.path.isfile(os.path.join(drop, "_Unmatchable", "Nothing Here 001 (2016).cbz")), aside)
        app.call("/api/journal/%s/undo" % app.call("/api/journal")[1]["batches"][0]["id"], {})
        app.check("and undoes that", os.path.isfile(os.path.join(drop, "Nothing Here 001 (2016).cbz")), os.listdir(drop))
        app.check("previews renames", app.call("/api/rename")[0] == 200)
        app.check("backs up", app.call("/api/backups", {})[0] == 200)
        with open(os.path.join(app_dir, "logs", "mylar-airdcpp.log"), encoding="utf-8", errors="replace") as f:
            log = f.read()
        at = log.find("Traceback")
        app.check("logs no errors", at < 0, log[at:at + 1500])
    finally:
        app.stop()
        shutil.rmtree(scratch, ignore_errors=True)
    print("\n%s on %s" % ("Everything worked" if not app.bad else "%d didn't work" % app.bad, sys.platform))
    return 1 if app.bad else 0


if __name__ == "__main__":
    sys.exit(main())
