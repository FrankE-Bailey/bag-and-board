"""A pretend Soulseek server and pretend users, on this computer only."""
import socket
import struct
import threading
import zlib

import slsk_wire as w


def recv(s, n):
    out = b""
    while len(out) < n:
        got = s.recv(n - len(out))
        if not got:
            raise ConnectionError
        out += got
    return out


def frame(s):
    body = recv(s, struct.unpack("<I", recv(s, 4))[0])
    return struct.unpack("<I", body[:4])[0], w.Reader(body[4:])


def search_reply(user, token, files, free=True, speed=100, queue=0):
    body = w.text(user) + w.u32(token) + w.u32(len(files)) + b"".join(w.file_entry(n, s) for n, s in files) + \
        w.flag(free) + w.u32(speed) + w.u32(queue)
    return w.msg(w.SEARCH_REPLY, zlib.compress(body))


class Listener:
    def __init__(self):
        self.sock = socket.create_server(("127.0.0.1", 0))
        self.port, self.open = self.sock.getsockname()[1], []
        threading.Thread(target=self._loop, daemon=True).start()

    def _loop(self):
        while True:
            try:
                s, _ = self.sock.accept()
            except OSError:
                return
            self.open.append(s)
            threading.Thread(target=self._safe, args=(s,), daemon=True).start()

    def _safe(self, s):
        try:
            self.handle(s)
        except (OSError, ConnectionError, w.Bad, struct.error):
            pass

    def close(self):
        self.sock.close()
        for s in self.open:
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            s.close()


class Server(Listener):
    """passwords: user -> password. hidden: users who can't be reached straight. answers: called with (user, token, query)."""

    def __init__(self, passwords):
        self.passwords, self.users, self.ports = passwords, {}, {}
        self.hidden, self.answers, self.logins, self.counts, self.searches = set(), None, [], {}, []
        self.acked = []
        super().__init__()

    def handle(self, s):
        code, r = frame(s)
        user, password = r.text(), r.text()
        assert code == w.LOGIN
        self.logins.append(user)
        if self.passwords.get(user) != password:
            s.sendall(w.msg(w.LOGIN, w.flag(False), w.text("INVALIDPASS")))
            s.close()
            return
        old = self.users.get(user)
        if old is not None:
            try:
                old.sendall(w.msg(w.RELOGGED))
            except OSError:
                pass
        s.sendall(w.msg(w.LOGIN, w.flag(True), w.text("hello"), w.u32(0)))
        self.users[user] = s
        try:
            while True:
                code, r = frame(s)
                if code == w.WAIT_PORT:
                    self.ports[user] = r.u32()
                elif code == w.PEER_ADDRESS:
                    who = r.text()
                    port = self.ports.get(who, 0)
                    if who in self.hidden and port:
                        port = 9  # nothing answers there
                    s.sendall(w.msg(w.PEER_ADDRESS, w.text(who), w.u32(0x7F000001), w.u32(port)))
                elif code == w.CONNECT_TO_PEER:
                    token, who, kind = r.u32(), r.text(), r.text()
                    if who in self.users:
                        self.users[who].sendall(w.msg(w.CONNECT_TO_PEER, w.text(user), w.text(kind), w.u32(0x7F000001),
                                                      w.u32(self.ports[user]), w.u32(token)))
                elif code == w.SHARED_COUNTS:
                    self.counts[user] = (r.u32(), r.u32())
                elif code == w.MESSAGE_ACKED:
                    self.acked.append(r.u32())
                elif code == w.FILE_SEARCH:
                    token, query = r.u32(), r.text()
                    self.searches.append(query)
                    if self.answers:
                        threading.Thread(target=self.answers, args=(user, token, query), daemon=True).start()
        finally:
            if self.users.get(user) is s:
                del self.users[user]

    def message(self, to, sender, said, mid=7):
        self.users[to].sendall(w.msg(w.MESSAGE_USER, w.u32(mid), w.u32(0), w.text(sender), w.text(said)))

    def hang_up(self, user):
        """Shut down first: on Linux, closing a socket another thread is reading from sends nothing."""
        self.users[user].shutdown(socket.SHUT_RDWR)

    def answer(self, to, token, user, files, **kw):
        """user's program sends its results to the one who searched."""
        with socket.create_connection(("127.0.0.1", self.ports[to]), 5) as s:
            s.sendall(w.init(1, w.text(user), w.text("P"), w.u32(0)) + search_reply(user, token, files, **kw))


class User(Listener):
    """One pretend user, sharing `data` under any path. how: send | deny | short | silent | other-size"""

    def __init__(self, server, name, data=b"", how="send", say="Banned", profile="hi", place=0):
        self.server, self.name, self.data, self.how, self.say, self.profile = server, name, data, how, say, profile
        self.place = place  # where in their queue they say a file is, or a function of its path
        self.asked, self.offsets, self.replies = [], [], []
        super().__init__()
        server.ports[name] = self.port

    def handle(self, s):
        r = w.Reader(recv(s, struct.unpack("<I", recv(s, 4))[0]))
        if r.u8() != 1:
            return
        who = r.text()
        while True:
            code, r = frame(s)
            if code == w.INFO_REQUEST:
                s.sendall(w.msg(w.INFO_REPLY, w.text(self.profile), w.flag(False), w.u32(1), w.u32(0), w.flag(True)))
            elif code == w.PLACE_REQUEST:
                path = r.text()
                n = self.place(path) if callable(self.place) else self.place
                if n:
                    s.sendall(w.msg(w.PLACE_REPLY, w.text(path), w.u32(n)))
            elif code == w.QUEUE_UPLOAD:
                path = r.text()
                self.asked.append(path)
                if self.how == "deny":
                    s.sendall(w.msg(w.UPLOAD_DENIED, w.text(path), w.text(self.say)))
                elif self.how != "silent":
                    self.offer(s, path)
            elif code == w.TRANSFER_RESPONSE:
                token, ok = r.u32(), r.u8()
                self.replies.append(bool(ok))
                if ok:
                    threading.Thread(target=self._send, args=(who, token), daemon=True).start()

    def offer(self, s, path):
        size = len(self.data) + (5 if self.how == "other-size" else 0)
        s.sendall(w.msg(w.TRANSFER_REQUEST, w.u32(1), w.u32(900 + len(self.asked)), w.text(path), w.u64(size)))

    def _send(self, who, token):
        with socket.create_connection(("127.0.0.1", self.server.ports[who]), 5) as s:
            s.sendall(w.init(1, w.text(self.name), w.text("F"), w.u32(0)) + w.u32(token))
            at = struct.unpack("<Q", recv(s, 8))[0]
            self.offsets.append(at)
            if self.how == "short":
                s.sendall(self.data[at:at + max(1, len(self.data) // 2)])
                return
            s.sendall(self.data[at:])
            s.settimeout(5)
            try:
                s.recv(1)
            except OSError:
                pass
