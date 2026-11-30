"""Test doubles and fixtures."""
import sqlite3


def make_fixture_db(path: str) -> None:
    c = sqlite3.connect(path)
    c.executescript("""
    create table comics (ComicID text, ComicName text, ComicYear text, ComicPublisher text, Have int, Total int,
                         ComicLocation text);
    create table issues (IssueID text, ComicID text, ComicName text, Issue_Number text, Int_IssueNumber int,
                         Status text, Location text, IssueDate text, ReleaseDate text);
    create table annuals (IssueID text, ComicID text, ComicName text, Issue_Number text, Int_IssueNumber int,
                          Status text, Location text, IssueDate text, ReleaseDate text, Deleted int,
                          ReleaseComicName text);
    insert into comics values ('A','Series A','2020','Pub A',1,6,null), ('B','Series B','2019','Pub B',2,2,'q:\B');
    insert into issues values
      ('a1','A','Series A','1',1000,'Downloaded','Series A 001.cbz','2019-12-01','2019-12-01'),
      ('a2','A','Series A','2',2000,'Wanted',null,'2020-01-01','2020-01-01'),
      ('a3','A','Series A','3',3000,'Skipped','','2020-02-01',''),
      ('a4','A','Series A','4',4000,'Wanted',null,'2999-01-01','2999-01-01'),
      ('a5','A','Series A','5',5000,'Archived',null,'',''),
      ('a6','A','Series A','6',6000,'Skipped',null,'0000-00-00','0000-00-00'),
      ('b1','B','Series B','1',1000,'Downloaded','b1.cbz','2019-01-01',''),
      ('b2','B','Series B','2',2000,'Downloaded','b2.cbz','2019-02-01','');
    insert into annuals values
      ('aa1','A','Series A','1',1000,'Wanted',null,'2020-06-01','',0,'Series A Annual'),
      ('aa2','A','Series A','2',2000,'Wanted',null,'2020-07-01','',1,'Series A Annual');
    """)
    c.commit()
    c.close()


import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit, parse_qs


class FakeHttp:
    """Records requests; answers with handler(method, path, query, body) -> (status, body_str_or_obj)."""

    def __init__(self, handler):
        self.requests = []
        outer = self

        class H(BaseHTTPRequestHandler):
            def _do(self):
                n = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(n) if n else b""
                u = urlsplit(self.path)
                q = {k: v[0] for k, v in parse_qs(u.query).items()}
                body = json.loads(raw) if raw else None
                outer.requests.append(dict(method=self.command, path=u.path, query=q, body=body,
                                           headers=dict(self.headers)))
                status, out = handler(self.command, u.path, q, body)
                data = out if isinstance(out, (bytes, str)) else json.dumps(out)
                data = data.encode() if isinstance(data, str) else data
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST = do_DELETE = _do

            def log_message(self, *a):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = "http://127.0.0.1:%d" % self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def unused_port_url():
    import socket
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return "http://127.0.0.1:%d" % port
