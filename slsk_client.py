"""The app's own connection to Soulseek: one login, kept while the source is on, for searching, downloading and sharing.

The server only introduces people: answers to a search, and the files themselves, come straight from other users. A user
who can't be reached is asked, through the server, to connect to us instead; so everything works without an open port
except with users who can't be reached either. The way it goes about it follows MuzikBot's client.

Runs on an event loop of its own in one thread. What the rest of the app calls (configure, search, download, progress…)
is safe from any thread. The password goes to the server only, and is never said."""
import asyncio
import ipaddress
import json
import logging
import os
import struct
import threading
import time

import filetypes
import slsk_wire as w
from slsk_shares import Shares
from sources import Progress, SourceError, folder_key

log = logging.getLogger(__name__)

SERVER = ("server.slsknet.org", 2242)
MARK = ".soulseek"  # in a staging folder: what is being downloaded into it, so a restart carries on
CHUNK = 256 << 10


class Refused(Exception):
    """The server won't have this login: nothing more until it changes."""


class Elsewhere(Exception):
    """The same name logged in from another program, which ends this one's session."""


class Ask:
    """One user asked for a file."""

    def __init__(self, path):
        self.path, self.at, self.tries, self.dead, self.token = path, 0.0, 0, None, None
        self.ahead = 0  # other people's files in front of it in their queue
        self.place, self.placed, self.place_asked = 0, 0.0, 0.0  # its number there, when they said so, when last asked


class Job:
    def __init__(self, folder, name, size, peers, since):
        self.folder, self.name, self.size, self.peers, self.since = folder, name, size, peers, since
        self.asks = {}  # user -> Ask
        self.taking = None  # the user sending it now
        self.part_from = None  # whose bytes the .part holds: only they can carry on from it
        self.task, self.said_place, self.last = None, False, 0.0
        self.why = "nobody sharing it could send it"
        self.long = None  # (how many are ahead, whose queue): the shortest of the queues found too long
        self.adopted = False  # from before a restart: whoever it waited for then is asked again

    @property
    def final(self):
        return os.path.join(self.folder, self.name)

    @property
    def part(self):
        return self.final + ".part"


class Client:
    LOGIN_WAIT = 20  # seconds a search waits for the login
    CONNECT, INDIRECT, ADDRESS = 6, 20, 10  # seconds to reach a user: straight, through the server, to learn where they are
    WINDOW, PER_WINDOW, GAP = 220.0, 30, 2.0  # searches: the server shuts out those who search too fast
    LONGEST, SHORTEST, QUIET = 10.0, 4.0, 2.5  # seconds spent collecting answers: at most, at least, since the last new one
    TICK = 5.0
    STAGGER = 90.0  # seconds before another user is asked too
    AGAIN = 600.0  # and before the same one is asked again: a restarted program forgets its queue
    GIVE_UP = 12 * 3600.0  # nobody has started sending it
    STALL = 90.0
    PLACE_EVERY = 120.0  # seconds between asking where in someone's queue a file is
    PLACE_LASTS = 600.0  # an answer older than this isn't shown
    LONG_QUEUE = 20  # with this many files ahead of it, a download is cancelled and looked for elsewhere
    REST = 24 * 3600.0  # how long a user with such a queue is left out
    TRIES = 3
    RETRY, RETRY_MAX = 15.0, 1800.0  # seconds between tries to log in
    RESCAN = 24 * 3600.0
    MAX_PEERS = 400
    IDLE = 20.0  # seconds a user with nothing to do with us stays connected
    USER_QUEUE, WHOLE_QUEUE = 100, 1000

    def __init__(self, staging=None, feed=None, server=SERVER, blocked=None, save_blocked=None, clock=time.monotonic,
                 local_ok=False, resting=None, save_resting=None, wall=time.time):
        self.staging, self.feed, self.server, self.clock, self.local_ok = staging, feed, server, clock, local_ok
        self.blocked = dict(blocked or {})  # user -> why
        self.save_blocked = save_blocked or (lambda b: None)
        self.wall, self.save_resting = wall, save_resting or (lambda r: None)
        self.resting = {u: t for u, t in (resting or {}).items() if t > wall()}  # user with a long queue -> until when
        self.lock = threading.RLock()
        self.cfg = {"user": "", "password": "", "port": 0, "shares": [], "slots": 2}
        self.gen = 0
        self.wanted, self.demand = False, 0.0
        self.parked = None  # the settings generation whose login was refused or taken over
        self.state, self.failed_at = "off", 0.0
        self.jobs, self.done = {}, {}  # folder_key -> Job, Progress
        self.searches = {}  # token -> {(name, size): [name, size, {user: (path, free, queue, speed)}, at]}
        self.sent = []  # when each recent search went out
        self.shares, self.scanning = Shares(), False
        self.listening, self.reached = False, False  # reached: another user has connected to our port
        self.loop, self.kick = None, None
        self._token = int(time.time()) & 0x3FFFFFFF
        self.server_w = None
        self.peers, self.opening = {}, {}  # user -> writer, user -> task opening one
        self.addr_waiters, self.pierce_waiters = {}, {}
        self.tasks = set()
        self.upq, self.uploads = [], {}  # [(user, path)], token -> {user, path, started}
        self.scan_task, self.scanned = None, None
        self._adopt()

    # ---------- called from the rest of the app ----------
    def configure(self, user, password, port, shares, slots):
        new = {"user": user, "password": password, "port": port, "shares": list(shares), "slots": max(1, slots)}
        with self.lock:
            if new == self.cfg:
                return
            login = any(new[k] != self.cfg[k] for k in ("user", "password", "port"))
            rescan = new["shares"] != self.cfg["shares"]
            self.cfg = new
            if login:
                self.gen += 1
        if self.loop is not None:
            if rescan:
                self.loop.call_soon_threadsafe(self._rescan)
            self._wake()

    def want(self, on):
        """Stay logged in (the source is on), or only while a search or download needs it."""
        self.wanted = bool(on)
        if on or self.jobs:
            self._start()
        self._wake()

    def wake(self):
        """Try a refused or taken over login again: the Test button."""
        self.parked = None
        self.failed_at = float("-inf")
        self._wake()

    def close(self):
        if self.loop is None:
            return
        loop, self.loop = self.loop, None

        async def end():
            self._drop_all()
            for t in asyncio.all_tasks():
                if t is not asyncio.current_task():
                    t.cancel()
            await asyncio.sleep(0.05)
            loop.stop()
        asyncio.run_coroutine_threadsafe(end(), loop)
        self.thread.join(5)

    def _start(self):
        with self.lock:
            if self.loop is not None:
                return
            ready = threading.Event()
            self.loop = asyncio.new_event_loop()

            def run(loop):
                asyncio.set_event_loop(loop)
                self.kick = asyncio.Event()
                self.main = loop.create_task(self._main())
                self.pierces = asyncio.Semaphore(100)
                loop.call_soon(ready.set)
                loop.run_forever()
                loop.close()
            self.thread = threading.Thread(target=run, args=(self.loop,), daemon=True, name="soulseek")
            self.thread.start()
        ready.wait(5)

    def _wake(self):
        loop = self.loop
        if loop is not None and self.kick is not None:
            loop.call_soon_threadsafe(self.kick.set)

    def _online(self, cancelled):
        """Logged in, or SourceError saying why not."""
        if not (self.cfg["user"] and self.cfg["password"]):
            raise SourceError("auth", "Soulseek has no username or password: add them in Settings")
        if self.state == "unreachable" and self.clock() - self.failed_at < 60:
            raise SourceError("unreachable", "Soulseek's server didn't answer a moment ago")
        self.demand = self.clock() + 60
        self._start()
        if self.state != "ok":
            self._wake()
        end = self.clock() + self.LOGIN_WAIT
        while self.state != "ok" and not cancelled():
            if self.parked == self.gen or self.clock() >= end:
                break
            time.sleep(0.05)
        if self.state == "ok" or cancelled():
            return
        if self.state == "auth failed":
            raise SourceError("auth", "Soulseek refused the login: check the username and password in Settings")
        if self.state == "logged in elsewhere":
            raise SourceError("auth", "Soulseek is logged in with this name in another program: give the app a name of its own")
        raise SourceError("unreachable", "Soulseek's server didn't answer")

    def _pace(self, cancelled):
        while not cancelled():
            with self.lock:
                now = self.clock()
                self.sent = [t for t in self.sent if now - t < self.WINDOW]
                wait = self.sent[-1] + self.GAP - now if self.sent else 0
                if len(self.sent) >= self.PER_WINDOW:
                    wait = max(wait, self.sent[0] + self.WINDOW - now)
                if wait <= 0:
                    self.sent.append(now)
                    return
            time.sleep(min(wait, 0.5))

    def search(self, query, limit, cancelled):
        """[(name, size, [(user, path, free, queue, speed)] best first)], or None once cancelled."""
        self._online(cancelled)
        self._pace(cancelled)
        if cancelled():
            return None
        token = self._next()
        found = {}
        with self.lock:
            self.searches[token] = found
        try:
            self.loop.call_soon_threadsafe(self._send, w.msg(w.FILE_SEARCH, w.u32(token), w.text(query)))
            start = last = self.clock()
            n = 0
            while not cancelled():
                self.demand = self.clock() + 60
                time.sleep(0.1)
                now = self.clock()
                with self.lock:
                    if len(found) != n:
                        n, last = len(found), now
                if n >= limit or now - start >= self.LONGEST or \
                        (n and now - start >= self.SHORTEST and now - last >= self.QUIET):
                    break
                if self.state != "ok":
                    raise SourceError("unreachable", "Soulseek's server hung up during the search")
            if cancelled():
                return None
            with self.lock:
                return [(name, size, sorted(((u,) + p for u, p in users.items() if not self._out(u)),
                                            key=lambda p: (not p[2], p[3], -p[4])))
                        for name, size, users in found.values() if any(not self._out(u) for u in users)]
        finally:
            with self.lock:
                self.searches.pop(token, None)

    def download(self, folder, name, size, peers):
        """Start fetching one file into folder from the first of peers [(user, path)] able to send it."""
        if not (self.cfg["user"] and self.cfg["password"]):
            raise SourceError("auth", "Soulseek has no username or password: add them in Settings")
        peers = [(u, p) for u, p in peers if u not in self.blocked]
        if peers and all(self._out(u) for u, _ in peers):
            raise SourceError("other", "Everyone sharing it has a long queue: search again")
        peers = [(u, p) for u, p in peers if not self._out(u)]
        if not peers:
            raise SourceError("other", "Everyone sharing it is banned for asking to be paid or verified: search again")
        self.forget(folder)
        job = Job(folder, name, size, peers, self.clock())
        self._mark(job)
        with self.lock:
            self.jobs[folder_key(folder)] = job
            self.done.pop(folder_key(folder), None)
        self._start()
        self._wake()
        self.loop.call_soon_threadsafe(self._tend, job)

    def forget(self, folder):
        """Stop a download and let go of its files."""
        key = folder_key(folder)
        with self.lock:
            self.done.pop(key, None)
            job = self.jobs.pop(key, None)
        if job is None:
            return
        if self.loop is not None and job.task is not None:
            async def stop():
                if job.task is not None and not job.task.done():
                    job.task.cancel()
                    await asyncio.wait([job.task], timeout=5)
            try:
                asyncio.run_coroutine_threadsafe(stop(), self.loop).result(10)
            except Exception as e:  # noqa: BLE001 - it ends by itself soon after
                log.info("stopping a Soulseek download: %s", type(e).__name__)
        self._clean(job)

    def progress(self):
        with self.lock:
            out = dict(self.done)
            for key, j in self.jobs.items():
                out[key] = Progress("downloading" if j.taking and j.last else "queued", min(j.last, 0.99),
                                    place=self._place(j), name=j.name)
            return out

    def busy(self):
        return bool(self.jobs)

    def status(self):
        if not (self.cfg["user"] and self.cfg["password"]):
            return "not configured"
        return "connecting" if self.state == "off" else self.state

    def info(self):
        folders, files = self.shares.counts()
        return {"state": self.state, "listening": self.listening, "reached": self.reached, "scanning": self.scanning,
                "folders": folders, "files": files, "missing": list(self.shares.missing),
                "sending": sum(1 for u in list(self.uploads.values()) if u["started"]), "waiting": len(self.upq),
                "blocked": [{"user": w.shown(u), "id": n, "why": why} for n, (u, why) in enumerate(sorted(self.blocked.items()))],
                "resting": [{"user": w.shown(u), "until": t} for u, t in sorted(self.resting.items()) if t > self.wall()]}

    def unblock(self, name):
        with self.lock:
            hit = [u for u in self.blocked if w.shown(u) == name]
            for u in hit:
                del self.blocked[u]
            rested = [u for u in self.resting if w.shown(u) == name]
            for u in rested:
                del self.resting[u]
        if hit:
            self.save_blocked(self._saveable())
        if rested:
            self.save_resting({w.shown(u): t for u, t in self.resting.items()})
        return bool(hit or rested)

    # ---------- small things ----------
    def _saveable(self):
        return {w.shown(u): why for u, why in self.blocked.items()}

    def _say(self, what, level="info"):
        if self.feed is not None:
            self.feed.add("download", "Soulseek: " + what, level=level)

    def _next(self):
        with self.lock:
            self._token = (self._token + 1) & 0x7FFFFFFF
            return self._token

    def _spawn(self, coro):
        t = self.loop_now().create_task(coro)
        self.tasks.add(t)
        t.add_done_callback(self._ended)
        return t

    @staticmethod
    def loop_now():
        return asyncio.get_running_loop()

    def _ended(self, t):
        self.tasks.discard(t)
        if not t.cancelled() and t.exception() is not None:
            e = t.exception()
            if not isinstance(e, (OSError, asyncio.TimeoutError, asyncio.IncompleteReadError, w.Bad)):
                log.error("Soulseek: a connection went wrong", exc_info=e)

    def _send(self, data):
        if self.server_w is not None:
            self.server_w.write(data)

    def _block(self, user, said, what, asked=False):
        """Ban a user whose words ask for money: nothing is taken from them or sent to them, and their results aren't
        shown. asked: they're answering for a file, so asking for "verification" counts too. True when they do."""
        if not (w.demands(said) if asked else w.wants_paying(said)):
            return False
        with self.lock:
            new = user not in self.blocked
            self.blocked[user] = "%s: %s" % (what, w.shown(said)[:200])
        if new:
            self.save_blocked(self._saveable())
            self._say("%s is banned: they want to be paid or verified before sending files" % w.shown(user))
        for job in list(self.jobs.values()):
            a = job.asks.get(user)
            if a is not None and job.taking != user:
                self._no(job, user, "banned for asking to be paid or verified")
        self.upq = [(u, p) for u, p in self.upq if u != user]
        return True

    def _waiting_on(self, user):
        return any(user in job.asks for job in list(self.jobs.values()))

    # ---------- staying logged in ----------
    def _needed(self):
        return self.wanted or bool(self.jobs) or self.clock() < self.demand

    async def _nap(self, seconds=None):
        try:
            await asyncio.wait_for(self.kick.wait(), seconds)
        except asyncio.TimeoutError:
            pass
        self.kick.clear()

    async def _main(self):
        delay = self.RETRY
        said = None
        while True:
            cfg, gen = self.cfg, self.gen
            if not self._needed() or not (cfg["user"] and cfg["password"]):
                self.state = "off"
                await self._nap()
                continue
            if self.parked == gen:
                await self._nap()
                continue
            self.state = "connecting"
            began = self.clock()
            why = None
            try:
                await self._session(cfg, gen)
            except Refused as e:
                self.parked, self.state = gen, "auth failed"
                self._say("the login was refused (%s)" % (w.shown(str(e)) or "no reason given"), "error")
            except Elsewhere:
                self.parked, self.state = gen, "logged in elsewhere"
                self._say("logged out, because this name logged in from another program. Give the app a name of its own, "
                          "then press Test in Settings", "error")
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001 - whatever ends a session, it is tried again
                if not isinstance(e, (OSError, asyncio.TimeoutError, asyncio.IncompleteReadError, w.Bad)):
                    log.exception("Soulseek session failed")
                why = type(e).__name__
            finally:
                self.server_w = None
                self._drop_all()
            if why is None:
                said = None
                continue
            self.state, self.failed_at = "unreachable", self.clock()
            if self.clock() - began > 60:
                delay, said = self.RETRY, None
            if said != why:
                self._say("the connection to the server failed or ended (%s); trying again" % why)
                said = why
            self.kick.clear()
            await self._nap(delay)
            delay = min(delay * 2, self.RETRY_MAX)

    def _drop_all(self):
        """The session is over. A file already on its way carries on: it comes from its owner, not the server."""
        keep = {j.task for j in self.jobs.values() if j.taking}
        keep |= {u.get("task") for u in self.uploads.values() if u["started"]}
        for t in list(self.tasks):
            if t not in keep and t is not self.scan_task:
                t.cancel()
        for wr in self.peers.values():
            wr.close()
        self.peers.clear()
        self.opening.clear()
        self.addr_waiters.clear()
        self.pierce_waiters.clear()
        self.upq = []
        self.uploads = {t: u for t, u in self.uploads.items() if u["started"]}
        for job in list(self.jobs.values()):
            if job.taking and job.task is None:  # offered, but not on its way yet
                job.taking = job.asks[job.taking].token = None
            for a in job.asks.values():
                a.at = self.clock() - self.AGAIN - 1  # asked again once logged in

    async def _session(self, cfg, gen):
        rd, wr = await asyncio.wait_for(asyncio.open_connection(*self.server), 15)
        listener = None
        try:
            wr.write(w.login(cfg["user"], cfg["password"]))
            while True:
                code, body = await asyncio.wait_for(self._frame(rd, w.MAX_SERVER), 20)
                if code == w.LOGIN:
                    break
            r = w.Reader(body)
            if not r.u8():
                raise Refused(r.text() if r.left() else "")
            self.server_w = wr
            try:
                listener = await asyncio.start_server(self._inbound, "0.0.0.0", cfg["port"], limit=1 << 20)
                port = listener.sockets[0].getsockname()[1]
            except OSError:
                port = 0
                self._say("port %d is in use by another program, so other users can't connect to the app. Pick another port "
                          "in Settings" % cfg["port"], "error")
            self.listening = bool(port)
            if port:
                wr.write(w.msg(w.WAIT_PORT, w.u32(port)))
            wr.write(w.msg(w.SET_STATUS, w.u32(2)))
            self._counts()
            self.state = "ok"
            if self.scanned is None or self.clock() - self.scanned > self.RESCAN:
                self._rescan()
            reading = asyncio.ensure_future(self._read_server(rd))
            ticking = asyncio.ensure_future(self._ticks(gen))
            try:
                done, _ = await asyncio.wait([reading, ticking], return_when=asyncio.FIRST_COMPLETED)
                for t in done:
                    t.result()
            finally:
                for t in (reading, ticking):
                    t.cancel()
                await asyncio.gather(reading, ticking, return_exceptions=True)
        finally:
            self.listening = False
            if listener is not None:
                listener.close()
            wr.close()

    async def _ticks(self, gen):
        """Looks after the downloads, until the login is no longer needed or its settings change."""
        pinged = self.clock()
        while self._needed() and self.gen == gen and self.cfg["user"]:
            for job in list(self.jobs.values()):
                self._tend(job)
            self._ask_places()
            if self.clock() - pinged > 300:
                pinged = self.clock()
                self._send(w.msg(w.PING))
            if self.scanned is not None and self.clock() - self.scanned > self.RESCAN:
                self._rescan()
            await self._nap(self.TICK)

    @staticmethod
    async def _frame(rd, most):
        n = struct.unpack("<I", await rd.readexactly(4))[0]
        if not 4 <= n <= most:
            raise w.Bad("a message of %d bytes" % n)
        body = await rd.readexactly(n)
        return struct.unpack("<I", body[:4])[0], body[4:]

    async def _read_server(self, rd):
        while True:
            code, body = await self._frame(rd, w.MAX_SERVER)
            try:
                self._on_server(code, w.Reader(body))
            except w.Bad as e:
                log.info("Soulseek server message %d: %s", code, e)

    def _on_server(self, code, r):
        if code == w.RELOGGED:
            raise Elsewhere()
        if code == w.PEER_ADDRESS:
            user, ip, port = r.text(), r.ip(), r.u32()
            for f in self.addr_waiters.pop(user, []):
                if not f.done():
                    f.set_result((ip, port))
        elif code == w.CONNECT_TO_PEER:
            user, kind, ip, port, token = r.text(), r.text(), r.ip(), r.u32(), r.u32()
            if kind in ("P", "F") and len(self.tasks) < 2000:
                self._spawn(self._pierce(user, kind, ip, port, token))
        elif code == w.MESSAGE_USER:
            mid, _, user, said = r.u32(), r.u32(), r.text(), r.text()
            self._send(w.msg(w.MESSAGE_ACKED, w.u32(mid)))
            if user not in self.blocked and not self._block(user, said, "a message", asked=self._waiting_on(user)):
                self._say("message from %s: %s" % (w.shown(user), w.shown(said)[:300]))

    # ---------- reaching other users ----------
    def _may_reach(self, ip, port):
        """Only real addresses out on the internet: the server passes on what strangers told it."""
        return 0 < port < 65536 and (self.local_ok or ipaddress.ip_address(ip).is_global)

    async def _dial(self, ip, port, wait):
        if not self._may_reach(ip, port):
            raise OSError("not an address to connect to")
        return await asyncio.wait_for(asyncio.open_connection(ip, port, limit=1 << 20), wait)

    async def _pierce(self, user, kind, ip, port, token):
        """The server says this user couldn't reach us: connect to them."""
        async with self.pierces:
            rd, wr = await self._dial(ip, port, 10)
        wr.write(w.init(0, w.u32(token)))
        if kind == "P":
            await self._listen_to(user, rd, wr)
        else:
            await self._file_conn(user, rd, wr)

    async def _inbound(self, rd, wr):
        task = asyncio.current_task()
        self.tasks.add(task)
        kept = False
        try:
            if len(self.peers) > self.MAX_PEERS:
                return
            n = struct.unpack("<I", await asyncio.wait_for(rd.readexactly(4), 20))[0]
            if not 1 <= n <= 4096:
                return
            r = w.Reader(await asyncio.wait_for(rd.readexactly(n), 20))
            if r.u8() == 0:
                f = self.pierce_waiters.pop(r.u32(), None)
                if f is not None and not f.done():
                    f.set_result((rd, wr))
                    kept = True
                return
            user, kind = r.text(), r.text()
            self.reached = True
            if kind == "P":
                kept = True
                await self._listen_to(user, rd, wr)
            elif kind == "F":
                kept = True
                await self._file_conn(user, rd, wr)
        except (OSError, asyncio.TimeoutError, asyncio.IncompleteReadError, w.Bad):
            pass
        except asyncio.CancelledError:
            kept = False
        except Exception:  # noqa: BLE001 - one connection never takes the others down
            log.exception("Soulseek: an incoming connection went wrong")
        finally:
            self.tasks.discard(task)
            if not kept:
                wr.close()

    async def _address(self, user):
        f = self.loop_now().create_future()
        self.addr_waiters.setdefault(user, []).append(f)
        self._send(w.msg(w.PEER_ADDRESS, w.text(user)))
        return await asyncio.wait_for(f, self.ADDRESS)

    async def _reach(self, user, kind):
        """A new connection to a user: straight, or by asking them to connect to us."""
        ip, port = await self._address(user)
        if not port:
            raise OSError("they're offline")
        try:
            rd, wr = await self._dial(ip, port, self.CONNECT)
            wr.write(w.init(1, w.text(self.cfg["user"]), w.text(kind), w.u32(0 if kind == "F" else self._next())))
            return rd, wr
        except (OSError, asyncio.TimeoutError):
            pass
        token = self._next()
        f = self.pierce_waiters[token] = self.loop_now().create_future()
        self._send(w.msg(w.CONNECT_TO_PEER, w.u32(token), w.text(user), w.text(kind)))
        try:
            return await asyncio.wait_for(f, self.INDIRECT)
        except asyncio.TimeoutError:
            raise OSError("they can't be reached") from None
        finally:
            self.pierce_waiters.pop(token, None)

    async def _peer(self, user):
        """The connection messages to a user go over."""
        wr = self.peers.get(user)
        if wr is not None and not wr.is_closing():
            return wr

        async def go():
            rd, wr = await self._reach(user, "P")
            self.peers[user] = wr
            self._spawn(self._listen_to(user, rd, wr))
            return wr
        t = self.opening.get(user)
        if t is None:
            t = self.opening[user] = self._spawn(go())
            t.add_done_callback(lambda _: self.opening.pop(user, None))
        return await asyncio.shield(t)

    def _talking(self, user):
        return any(user in j.asks and not j.asks[user].dead for j in self.jobs.values()) or \
            any(u == user for u, _ in self.upq) or any(u["user"] == user for u in self.uploads.values())

    async def _listen_to(self, user, rd, wr):
        self.peers[user] = wr
        try:
            while True:
                try:
                    code, body = await asyncio.wait_for(self._frame(rd, w.MAX_PEER), self.IDLE)
                except asyncio.TimeoutError:
                    if self._talking(user):
                        continue
                    return
                try:
                    self._on_peer(user, code, body, wr)
                except w.Bad as e:
                    log.debug("Soulseek: message %d from a user: %s", code, e)
        finally:
            if self.peers.get(user) is wr:
                del self.peers[user]
            wr.close()

    def _on_peer(self, user, code, body, wr):
        if code == w.SEARCH_REPLY:
            return self._found(user, body)
        r = w.Reader(body)
        if code == w.TRANSFER_REQUEST:
            direction, token, path = r.u32(), r.u32(), r.text()
            if direction == 1:
                self._offered(user, token, path, r.u64() if r.left() >= 8 else 0, wr)
            else:  # an older program asks for a file this way: it's queued like any other
                ok = self.shares.lookup(path) is not None
                wr.write(w.msg(w.TRANSFER_RESPONSE, w.u32(token), w.flag(False), w.text("Queued" if ok else "File not shared.")))
                if ok:
                    self._asked_for(user, path, wr)
        elif code == w.PLACE_REPLY:
            path, place = r.text(), r.u32()
            job = self._job(user, path)
            if job is not None:
                if not job.said_place and place > 1:
                    job.said_place = True
                    self._say("%s is number %d in %s's queue" % (job.name, place, w.shown(user)))
                self._placed(job, user, place)
        elif code == w.UPLOAD_FAILED:
            path = r.text()
            job = self._job(user, path)
            if job is not None and job.taking != user:
                self._again(job, user, "their upload failed")
        elif code == w.UPLOAD_DENIED:
            path, why = r.text(), r.text() if r.left() else ""
            job = self._job(user, path)
            if job is not None and not self._block(user, why, "refusing a file", asked=True):
                if any(x in why.lower() for x in ("too many", "queued", "shutdown", "shutting")):
                    return  # asked again later
                self._no(job, user, "refused: %s" % (w.shown(why)[:100] or "no reason given"))
        elif code == w.INFO_REPLY:
            self._block(user, r.text(), "their profile")
        elif code == w.INFO_REQUEST:
            busy, slots = len(self.uploads), self.cfg["slots"]
            wr.write(w.msg(w.INFO_REPLY, w.text("Comics, from Bag & Board"), w.flag(False), w.u32(slots), w.u32(len(self.upq)),
                           w.flag(busy < slots), w.u32(1)))
        elif code == w.SHARES_REQUEST:
            self._spawn(self._answer(wr, self.shares.shares_reply))
        elif code == w.FOLDER_REQUEST:
            token, folder = r.u32(), r.text()
            self._spawn(self._answer(wr, self.shares.folder_reply, token, folder))
        elif code == w.QUEUE_UPLOAD:
            self._asked_for(user, r.text(), wr)
        elif code == w.PLACE_REQUEST:
            path = r.text()
            if (user, path) in self.upq:
                wr.write(w.msg(w.PLACE_REPLY, w.text(path), w.u32(self.upq.index((user, path)) + 1)))
        elif code == w.TRANSFER_RESPONSE:
            token, ok = r.u32(), r.u8()
            u = self.uploads.get(token)
            if u is not None and u["user"] == user and not u["started"]:
                if ok:
                    u["started"] = True
                    u["task"] = self._spawn(self._send_file(token, u))
                else:
                    self._sent(token)

    async def _answer(self, wr, make, *a):
        data = await self.loop_now().run_in_executor(None, make, *a)
        wr.write(data)
        await asyncio.wait_for(wr.drain(), 120)

    # ---------- searching ----------
    def _found(self, user, body):
        said, token, files, free, speed, queue = w.read_search_reply(body)
        user = user or said
        with self.lock:
            found = self.searches.get(token)
        if found is None or user in self.blocked:
            return
        for path, _ in files:
            if self._block(user, path, "a file name"):
                return
        kinds = filetypes.wanted()
        with self.lock:
            for path, size in files:
                name = w.shown(path).replace("/", "\\").rpartition("\\")[2]
                if not size or "." not in name or name.rpartition(".")[2].lower() not in kinds:
                    continue
                row = found.setdefault((name.lower(), size), (name, size, {}))
                row[2].setdefault(user, (path, free, queue, speed))

    # ---------- downloading ----------
    def _mark(self, job):
        os.makedirs(job.folder, exist_ok=True)
        with open(os.path.join(job.folder, MARK), "w", encoding="ascii") as f:
            json.dump({"name": job.name, "size": job.size, "peers": job.peers, "part_from": job.part_from}, f)

    def _clean(self, job, part=True):
        for p in [os.path.join(job.folder, MARK)] + ([job.part] if part else []):
            try:
                os.remove(p)
            except OSError:
                pass

    def _adopt(self):
        """Carry on, after a restart, with what was still on its way."""
        try:
            subs = os.listdir(self.staging) if self.staging else []
        except OSError:
            return
        for sub in subs:
            folder = os.path.join(self.staging, sub)
            try:
                with open(os.path.join(folder, MARK), encoding="ascii") as f:
                    m = json.load(f)
                job = Job(folder, os.path.basename(str(m["name"])), int(m["size"]), [(str(u), str(p)) for u, p in m["peers"]],
                          self.clock())
                job.part_from, job.adopted = m.get("part_from"), True
            except (OSError, ValueError, KeyError, TypeError):
                continue
            self.jobs[folder_key(folder)] = job

    def _job(self, user, path):
        for j in self.jobs.values():
            a = j.asks.get(user)
            if a is not None and not a.dead and a.path.lower() == path.lower():
                return j
        return None

    def _live(self, job):
        return self.jobs.get(folder_key(job.folder)) is job

    def _finish(self, job, error=None, slow=None):
        if not self._live(job):
            return
        self._clean(job, part=error is not None)
        with self.lock:
            self.jobs.pop(folder_key(job.folder), None)
            self.done[folder_key(job.folder)] = Progress("failed", 0.0, "Soulseek: " + error, slow=slow) if error else Progress("finished", 1.0)

    def _rest(self, user, ahead):
        """A user with a long queue is left out for a day: nothing new is asked of them, and their results aren't shown."""
        now = self.wall()
        with self.lock:
            new = self.resting.get(user, 0) <= now
            self.resting = {u: t for u, t in self.resting.items() if t > now}
            if new:
                self.resting[user] = now + self.REST
        if new:
            self.save_resting({w.shown(u): t for u, t in self.resting.items()})
            self._say("%s has %d others waiting: left out for %d hours" % (w.shown(user), ahead, self.REST / 3600))

    def _out(self, user):
        return user in self.blocked or self.resting.get(user, 0) > self.wall()

    def _place(self, job):
        """(number, user): the best place in line anyone said lately, or None."""
        now = self.clock()
        said = [(a.place, w.shown(u)) for u, a in list(job.asks.items())
                if a.place and not a.dead and now - a.placed < self.PLACE_LASTS]
        return min(said) if said and not job.taking and self.state == "ok" else None

    def _ask_places(self):
        """Ask again where every waiting file is in line. The files keep their turns, and nobody is given up on for it."""
        now, due = self.clock(), {}
        for job in list(self.jobs.values()):
            for user, a in job.asks.items():
                if not a.dead and not job.taking and now - a.place_asked >= self.PLACE_EVERY:
                    a.place_asked = now
                    due.setdefault(user, []).append(a.path)

        async def go(user, paths):
            try:
                wr = await self._peer(user)
                for path in paths:
                    wr.write(w.msg(w.PLACE_REQUEST, w.text(path)))
            except (OSError, asyncio.TimeoutError):
                pass  # asked again next time
        for user, paths in due.items():
            self._spawn(go(user, paths))

    def _placed(self, job, user, place):
        """A user says where in their queue a file is. A long queue is left, and its user for a day; our own files
        ahead of it don't make one long."""
        a = job.asks[user]
        a.place, a.placed = place, self.clock()
        ours = [j.asks.get(user) for j in list(self.jobs.values()) if j is not job and not j.taking]
        a.ahead = max(0, place - 1 - sum(1 for o in ours if o is not None and not o.dead and o.at <= a.at))
        if a.ahead >= self.LONG_QUEUE and job.taking != user:
            a.dead = "a long queue"
            job.long = min(job.long or (a.ahead, user), (a.ahead, user))
            self._rest(user, a.ahead)
            self._tend(job)

    def _tend(self, job):
        """Move a download along: ask the next user when nobody asked so far is about to send it."""
        if not self._live(job) or job.taking or self.state != "ok":
            return
        now = self.clock()
        if now - job.since > self.GIVE_UP:
            return self._finish(job, "nobody started sending it within %d hours" % (self.GIVE_UP / 3600))
        live = [(u, a) for u, a in job.asks.items() if not a.dead]
        for user, a in live:
            if now - a.at > self.AGAIN:
                self._ask(job, user, a)
        if live and now - max(a.at for _, a in live) < self.STAGGER:
            return
        for user, path in job.peers:
            if user not in job.asks and (user not in self.blocked if job.adopted else not self._out(user)):
                a = job.asks[user] = Ask(path)
                return self._ask(job, user, a)
        if not live:
            why = "%d others are ahead in %s's queue" % (job.long[0], w.shown(job.long[1])) if job.long else None
            self._finish(job, why or job.why, why)

    def _ask(self, job, user, a):
        if self.state != "ok":
            a.at = self.clock() - self.AGAIN - 1
            return
        a.at = a.place_asked = self.clock()

        async def go():
            try:
                wr = await self._peer(user)
                wr.write(w.msg(w.QUEUE_UPLOAD, w.text(a.path)))
                wr.write(w.msg(w.PLACE_REQUEST, w.text(a.path)))
                wr.write(w.msg(w.INFO_REQUEST))  # their profile: some ask there to be paid
            except (OSError, asyncio.TimeoutError) as e:
                if self.state != "ok":
                    return
                self._no(job, user, str(e) if str(e).startswith("they") else "they can't be reached")
        self._spawn(go())

    def _no(self, job, user, why):
        a = job.asks.get(user)
        if a is None or a.dead or job.taking == user:
            return
        a.dead = why
        job.why = "%s: %s" % (w.shown(user), why)
        self._tend(job)

    def _again(self, job, user, why):
        a = job.asks.get(user)
        if a is None or a.dead:
            return
        a.tries += 1
        if a.tries >= self.TRIES:
            return self._no(job, user, why)
        self._ask(job, user, a)

    def _offered(self, user, token, path, size, wr):
        """A user is ready to send a file."""
        job = self._job(user, path)
        ok = job is not None and not job.taking and user not in self.blocked
        if ok and size and size != job.size:
            ok = False
            self._no(job, user, "it isn't the same file any more")
        if not ok:
            wr.write(w.msg(w.TRANSFER_RESPONSE, w.u32(token), w.flag(False), w.text("Cancelled")))
            return
        a = job.asks[user]
        a.token, job.taking, job.last = token, user, 0.0
        wr.write(w.msg(w.TRANSFER_RESPONSE, w.u32(token), w.flag(True)))

        async def expire():
            await asyncio.sleep(60)
            if a.token == token and job.taking == user:  # said it was ready, and never came
                a.token, job.taking = None, None
                self._again(job, user, "they offered the file but never sent it")
        self._spawn(expire())

    async def _file_conn(self, user, rd, wr):
        """On a file's own connection the sender speaks first: the number of the transfer it is for."""
        try:
            token = struct.unpack("<I", await asyncio.wait_for(rd.readexactly(4), 30))[0]
            job = next((j for j in self.jobs.values() if j.taking == user and j.asks[user].token == token), None)
            if job is None:
                return
            a = job.asks[user]
            a.token, job.task = None, asyncio.current_task()
            why = fatal = None
            was = os.path.getsize(job.part) if os.path.exists(job.part) else 0
            try:
                await self._receive(job, user, rd, wr)
            except (asyncio.TimeoutError, asyncio.IncompleteReadError, ConnectionError):
                why = "the connection was lost"
            except OSError as e:
                fatal = "couldn't write it into staging (%s)" % (e.strerror or type(e).__name__)
            finally:
                job.task, job.taking, job.last = None, None, 0.0
            if not self._live(job):
                return
            if fatal:
                self._finish(job, fatal)
            elif why:
                if os.path.exists(job.part) and os.path.getsize(job.part) - was > 1 << 20:
                    a.tries = 0  # it is getting there, a piece at a time
                self._again(job, user, why)
            else:
                self._say("downloaded %s from %s" % (job.name, w.shown(user)))
                self._finish(job)
        finally:
            wr.close()

    async def _receive(self, job, user, rd, wr):
        run = self.loop_now().run_in_executor
        if job.part_from != user:  # another user's half could be of a different file
            if os.path.exists(job.part):
                os.remove(job.part)
            job.part_from = user
            self._mark(job)
        have = os.path.getsize(job.part) if os.path.exists(job.part) else 0
        if have > job.size:
            os.remove(job.part)
            have = 0
        wr.write(w.u64(have))
        with open(job.part, "ab") as f:
            while have < job.size:
                got = await asyncio.wait_for(rd.read(min(CHUNK, job.size - have)), self.STALL)
                if not got:
                    raise ConnectionError("closed early")
                await run(None, f.write, got)
                have += len(got)
                job.last = have / job.size
        if os.path.exists(job.final):
            raise OSError(17, "%s is already there" % job.name)
        os.replace(job.part, job.final)

    # ---------- sharing ----------
    def _counts(self):
        d, f = self.shares.counts()
        self._send(w.msg(w.SHARED_COUNTS, w.u32(d), w.u32(f)))

    def _rescan(self):
        if self.scan_task is not None and not self.scan_task.done():
            self.scan_task.cancel()

        async def go():
            roots = list(self.cfg["shares"])
            self.scanning = bool(roots)
            try:
                new = await self.loop_now().run_in_executor(None, Shares, roots)
                if roots == self.cfg["shares"]:
                    self.shares, self.scanned = new, self.clock()
                    self._counts()
                    if roots:
                        self._say("sharing %d comics in %d folders" % (new.counts()[1], new.counts()[0]))
            finally:
                self.scanning = False
        self.scan_task = self._spawn(go())

    def _asked_for(self, user, path, wr):
        no = None
        if user in self.blocked:
            no = "Banned"
        elif self.shares.lookup(path) is None:
            no = "File not shared."
        elif (user, path) in self.upq or any(u["user"] == user and u["path"] == path for u in self.uploads.values()):
            return
        elif len(self.upq) >= self.WHOLE_QUEUE or sum(1 for u, _ in self.upq if u == user) >= self.USER_QUEUE:
            no = "Too many files"
        if no:
            wr.write(w.msg(w.UPLOAD_DENIED, w.text(path), w.text(no)))
            return
        self.upq.append((user, path))
        self._pump()

    def _pump(self):
        while self.upq and len(self.uploads) < self.cfg["slots"]:
            user, path = self.upq.pop(0)
            token = self._next()
            self.uploads[token] = {"user": user, "path": path, "started": False}
            self._spawn(self._offer(token, user, path))

    def _sent(self, token):
        self.uploads.pop(token, None)
        self._pump()

    async def _offer(self, token, user, path):
        got = self.shares.lookup(path)
        try:
            if got is None:
                raise OSError("gone")
            self.uploads[token]["real"], self.uploads[token]["size"] = got
            wr = await self._peer(user)
            wr.write(w.msg(w.TRANSFER_REQUEST, w.u32(1), w.u32(token), w.text(path), w.u64(got[1])))
            await asyncio.sleep(60)
        except (OSError, asyncio.TimeoutError):
            pass
        u = self.uploads.get(token)
        if u is not None and not u["started"]:
            self._sent(token)

    async def _send_file(self, token, u):
        run, name = self.loop_now().run_in_executor, w.shown(u["path"]).rpartition("\\")[2]
        wr = None
        try:
            rd, wr = await self._reach(u["user"], "F")
            wr.write(w.u32(token))
            start = struct.unpack("<Q", await asyncio.wait_for(rd.readexactly(8), 30))[0]
            with open(u["real"], "rb") as f:
                f.seek(min(start, u["size"]))
                left = u["size"] - f.tell()
                while left > 0:
                    data = await run(None, f.read, min(CHUNK, left))
                    if not data:
                        break
                    left -= len(data)
                    wr.write(data)
                    await asyncio.wait_for(wr.drain(), self.STALL)
            try:  # let them hang up first, so the last bytes aren't cut off
                await asyncio.wait_for(rd.read(1), 30)
            except (OSError, asyncio.TimeoutError):
                pass
            self._say("sent %s to %s" % (name, w.shown(u["user"])))
        except (OSError, asyncio.TimeoutError, asyncio.IncompleteReadError):
            self._say("%s stopped taking %s" % (w.shown(u["user"]), name))
        finally:
            if wr is not None:
                wr.close()
            self._sent(token)
