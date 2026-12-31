import json
import os
import tempfile
import time
import unittest

import tests.paths  # noqa: F401
import slsk_wire as w
from slsk_client import MARK, Client
from slsk_shares import Shares, problem
from soulseek import SoulseekSource, query
from sources import Hit, SourceError, folder_key
from tests.slsk_fakes import Server, User

NEVER = lambda: False  # noqa: E731
PASSWORD = "not-a-real-password"
BOOK = "Terra Obscura 003 (2003) (digital).cbz"
DATA = os.urandom(300_000)


class Feed(list):
    def add(self, kind, msg, detail=(), level="info", event=None):
        self.append(msg)


class Quick(Client):
    LONGEST, SHORTEST, QUIET, GAP = 1.5, 0.3, 0.2, 0.0
    TICK, STAGGER, CONNECT, INDIRECT, RETRY, LOGIN_WAIT = 0.1, 0.5, 1, 3, 0.2, 5


class TestWire(unittest.TestCase):
    def test_frames(self):
        self.assertEqual(w.msg(26, w.u32(7), w.text("ab")), bytes([14, 0, 0, 0, 26, 0, 0, 0, 7, 0, 0, 0, 2, 0, 0, 0]) + b"ab")
        self.assertEqual(w.init(0, w.u32(9)), bytes([5, 0, 0, 0, 0, 9, 0, 0, 0]))

    def test_text_survives_byte_for_byte(self):
        raw = b"\x03\0\0\0Zo\xeb"
        s = w.Reader(raw).text()
        self.assertEqual((w.text(s), w.shown(s)), (raw, "Zoë"))
        w.text("half \ud83d").decode("latin-1")  # a Windows name holding half a character

    def test_nothing_unpacks_without_a_limit(self):
        import zlib
        with self.assertRaises(w.Bad):
            w.unpack(zlib.compress(b"\0" * (w.MAX_UNPACKED + 1)))
        for bad in (b"", b"xx", b"\xff\xff\xff\xffab"):
            with self.assertRaises(w.Bad):
                w.Reader(bad).text()
        with self.assertRaises(w.Bad):
            w.read_search_reply(b"junk")

    def test_who_wants_paying(self):
        for s in ("send 5 USDT to unlock", "Pay with BTC", "crypto $10", "0x" + "ab" * 20):
            self.assertTrue(w.wants_paying(s), s)
        for s in ("Bitcoin Comics 001.cbz", "Pay Day 003 (2001).cbr", "The Price 01", "Tron Betrayal 001 (2010) (digital).cbz",
                  "Batman 001 (2016) (digital) (Zone-Empire).cbr"):
            self.assertFalse(w.wants_paying(s), s)

    def test_what_a_refusal_demands(self):
        for s in ("Verification required", "Please verify you're human", "Donate to unlock", "Payment required", "paid users only"):
            self.assertTrue(w.demands(s), s)
        for s in ("Banned", "Too many files", "File not shared.", "Queued", "Blocked country", "Share something first", "No access", ""):
            self.assertFalse(w.demands(s), s)

    def test_query(self):
        self.assertEqual(query("Batman - Superman #3"), "Batman Superman 3")
        self.assertEqual(query("Spider-Man: Blue (2002) -x"), "Spider-Man Blue 2002 x")


class Net(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.staging = os.path.join(self.tmp.name, "staging")
        self.folder = os.path.join(self.staging, "123")
        os.makedirs(self.staging)
        self.server = Server({"me": PASSWORD, "bob": "x", "ann": "x"})
        self.addCleanup(self.server.close)
        self.feed = Feed()

    def client(self, user="me", password=PASSWORD, shares=(), port=0, on=True, **kw):
        c = Quick(self.staging if user == "me" else None, self.feed, ("127.0.0.1", self.server.port), local_ok=True, **kw)
        self.addCleanup(c.close)
        c.configure(user, password, port, shares, 2)
        if on:
            c.want(True)
        return c

    def until(self, what, secs=8):
        end = time.monotonic() + secs
        while time.monotonic() < end:
            got = what()
            if got:
                return got
            time.sleep(0.02)
        self.fail("never happened; said: %s" % self.feed)

    def user(self, name, **kw):
        u = User(self.server, name, **dict(dict(data=DATA), **kw))
        self.addCleanup(u.close)
        return u

    def get(self, c, *names, size=len(DATA)):
        c.download(self.folder, BOOK, size, [(n, "@@x\\Comics\\" + BOOK) for n in names])

    def ended(self, c, secs=8):
        return self.until(lambda: next((p for p in [c.progress().get(folder_key(self.folder))]
                                        if p and p.state in ("finished", "failed")), None), secs)

    def whole(self):
        with open(os.path.join(self.folder, BOOK), "rb") as f:
            return f.read() == DATA and os.listdir(self.folder) == [BOOK]


class TestLogin(Net):
    def test_off_until_wanted_and_off_again(self):
        c = self.client(on=False)
        time.sleep(0.2)
        self.assertEqual(self.server.logins, [])
        c.want(True)
        self.until(lambda: c.status() == "ok")
        c.want(False)
        self.until(lambda: c.state == "off" and not self.server.users)

    def test_a_wrong_password_is_tried_once_and_never_said(self):
        c = self.client(password="wrong-wrong")
        self.until(lambda: c.status() == "auth failed")
        time.sleep(0.6)
        self.assertEqual(len(self.server.logins), 1)
        with self.assertRaises(SourceError) as e:
            c.search("x", 5, NEVER)
        self.assertEqual(e.exception.kind, "auth")
        self.assertNotIn("wrong-wrong", " ".join(self.feed) + str(e.exception))
        c.configure("me", PASSWORD, 0, [], 2)
        self.until(lambda: c.status() == "ok")

    def test_another_program_with_the_name_is_not_fought(self):
        c = self.client()
        self.until(lambda: c.status() == "ok")
        other = self.client()
        self.until(lambda: c.status() == "logged in elsewhere" and other.status() == "ok")
        time.sleep(0.6)
        self.assertEqual(len(self.server.logins), 2)
        c.wake()  # only when asked to
        self.until(lambda: c.status() == "ok" and other.status() == "logged in elsewhere")

    def test_comes_back_when_the_server_hangs_up(self):
        c = self.client()
        self.until(lambda: c.status() == "ok")
        self.server.hang_up("me")
        self.until(lambda: len(self.server.logins) == 2 and c.status() == "ok")

    def test_no_name_or_password(self):
        c = self.client(password="")
        self.assertEqual(c.status(), "not configured")
        with self.assertRaises(SourceError):
            c.search("x", 5, NEVER)
        self.assertEqual(self.server.logins, [])

    def test_a_port_in_use_is_said_and_searching_still_logs_in(self):
        u = self.user("bob")
        c = self.client(port=u.port)
        self.until(lambda: c.status() == "ok")
        if not c.listening:  # Windows may let two programs listen on one port
            self.assertIn("in use", " ".join(self.feed))

    def test_messages_are_shown(self):
        c = self.client()
        self.until(lambda: c.status() == "ok")
        self.server.message("me", "bob", "nice comics")
        self.until(lambda: "Soulseek: message from bob: nice comics" in self.feed and self.server.acked == [7])


class TestSearch(Net):
    def test_same_file_from_several_is_one_result(self):
        def answers(user, token, q):
            self.server.answer(user, token, "slow", [("a\\" + BOOK, 100)], free=False, queue=9)
            self.server.answer(user, token, "resting", [("r\\" + BOOK, 100), ("r\\Only theirs 001.cbz", 7)])
            self.server.answer(user, token, "bob", [("b\\Comics\\" + BOOK, 100), ("b\\song.mp3", 5), ("b\\" + BOOK, 999)])
            self.server.answer(user, token, "payme", [("send 5 usdt to unlock\\" + BOOK, 100)])
            self.server.answer(user, token + 1, "late", [("c\\old.cbz", 1)])
        self.server.answers = answers
        saved = []
        src = SoulseekSource(self.client(save_blocked=saved.append, resting={"resting": 5000}, wall=lambda: 1000))
        hits = src.search("Terra Obscura #003", 50, NEVER).hits
        self.assertEqual(self.server.searches, ["Terra Obscura 003"])
        self.assertEqual(sorted((h.name, h.size, h.sources, h.free_slots) for h in hits), [(BOOK, 100, 2, 1), (BOOK, 999, 1, 1)])
        h = next(h for h in hits if h.size == 100)
        self.assertEqual(h.mirrors, (("bob", "b\\Comics\\" + BOOK), ("slow", "a\\" + BOOK)))
        self.assertEqual([list(b) for b in saved], [["payme"]])
        self.assertTrue(src.client.unblock("payme"))
        self.assertEqual(src.client.blocked, {})

    def test_nothing_found_and_cancelled(self):
        src = SoulseekSource(self.client())
        self.assertEqual(src.search("Nothing", 50, NEVER).hits, [])
        self.assertIsNone(src.search("Nothing", 50, lambda: True))

    def test_searches_are_spaced(self):
        c = self.client()
        c.PER_WINDOW, c.WINDOW, c.LONGEST = 2, 1.5, 0.2
        t = time.monotonic()
        for _ in range(3):
            c.search("x", 5, NEVER)
        self.assertGreater(time.monotonic() - t, 1.4)

    def test_a_search_logs_in_by_itself_while_off(self):
        c = self.client(on=False)  # the Test button on a source that isn't switched on
        self.assertEqual(c.search("x", 5, NEVER), [])


class TestDownload(Net):
    def test_whole(self):
        c, u = self.client(), self.user("bob")
        self.get(c, "bob")
        self.assertEqual(self.ended(c).state, "finished")
        self.assertTrue(self.whole())
        self.assertFalse(c.busy())
        self.assertEqual(u.asked, ["@@x\\Comics\\" + BOOK])

    def test_the_next_user_is_asked(self):
        c = self.client()
        self.user("bob", how="deny")
        self.user("ann", how="other-size")
        self.user("cat")
        self.get(c, "gone", "bob", "ann", "cat")
        self.assertEqual(self.ended(c).state, "finished", self.feed)
        self.assertTrue(self.whole())

    def test_nobody_can(self):
        c = self.client()
        self.user("bob", how="deny")
        self.get(c, "bob")
        p = self.ended(c)
        self.assertEqual((p.state, p.error), ("failed", "Soulseek: bob: refused: Banned"))
        self.assertEqual(os.listdir(self.folder), [])

    def test_a_slow_queue_doesnt_hold_it_up(self):
        c, slow = self.client(), self.user("bob", how="silent")
        self.user("ann")
        self.get(c, "bob", "ann")
        self.assertEqual(self.ended(c).state, "finished")
        self.assertEqual(len(slow.asked), 1)

    def test_a_long_queue_sends_it_straight_to_the_next_user(self):
        c, bob = self.client(), self.user("bob", how="silent", place=21)
        c.STAGGER = 60
        self.user("ann")
        self.get(c, "bob", "ann")
        self.assertEqual(self.ended(c).state, "finished")
        self.assertEqual(len(bob.asked), 1)

    def test_only_long_queues_ends_it_and_says_so(self):
        saved = []
        c = self.client(save_resting=saved.append, wall=lambda: 1000)
        self.user("bob", how="silent", place=500)
        self.user("ann", how="silent", place=30)
        self.get(c, "bob", "ann")
        p = self.ended(c)
        self.assertEqual((p.state, p.slow, p.error), ("failed", "29 others are ahead in ann's queue",
                                                      "Soulseek: 29 others are ahead in ann's queue"))
        self.assertEqual(saved[-1], {"bob": 1000 + 86400, "ann": 1000 + 86400})
        self.assertEqual([r["user"] for r in c.info()["resting"]], ["ann", "bob"])
        self.assertEqual(c.info()["blocked"], [])

    def test_a_long_queue_leaves_its_user_out_for_a_day(self):
        now = [1000]
        c = self.client(resting={"bob": 1000 + 86400, "old": 999}, wall=lambda: now[0])
        self.assertEqual([r["user"] for r in c.info()["resting"]], ["bob"])
        bob = self.user("bob", place=1)
        with self.assertRaises(SourceError) as e:
            self.get(c, "bob")
        self.assertIn("long queue", str(e.exception))
        now[0] += 86401
        self.get(c, "bob")
        self.assertEqual((self.ended(c).state, len(bob.asked)), ("finished", 1))

    def test_a_user_left_out_can_be_let_back_in(self):
        saved = []
        c = self.client(resting={"bob": 5000}, save_resting=saved.append, wall=lambda: 1000)
        self.assertTrue(c.unblock("bob"))
        self.assertEqual((c.info()["resting"], saved), ([], [{}]))

    def test_their_other_files_keep_a_short_wait(self):
        c = self.client()
        self.user("bob", how="silent", place=lambda path: 5 if "Near" in path else 90)
        near, far = os.path.join(self.staging, "near"), os.path.join(self.staging, "far")
        c.download(near, "Near.cbz", 100, [("bob", "@@x\\Near.cbz")])
        c.download(far, "Far.cbz", 100, [("bob", "@@x\\Far.cbz")])
        self.until(lambda: c.progress()[folder_key(far)].state == "failed")
        self.assertEqual(c.progress()[folder_key(near)].state, "queued")

    def test_a_queue_of_twenty_is_waited_in(self):
        c, bob = self.client(), self.user("bob", how="silent", place=20)
        self.get(c, "bob")
        self.until(lambda: any("number 20 in" in m for m in self.feed))
        self.assertEqual((c.progress()[folder_key(self.folder)].state, c.info()["resting"]), ("queued", []))

    def place(self, c):
        p = c.progress().get(folder_key(self.folder))
        return p and p.place

    def test_the_place_in_line_is_known_and_asked_again(self):
        c = self.client()
        c.PLACE_EVERY = 0.2
        bob = self.user("bob", how="silent", place=12)
        self.get(c, "bob")
        self.until(lambda: self.place(c) == (12, "bob"))
        bob.place = 7
        self.until(lambda: self.place(c) == (7, "bob"))
        self.assertEqual(len(bob.asked), 1)  # only its place is asked for again: the file keeps its turn

    def test_the_best_place_is_the_one_told(self):
        c = self.client()
        self.user("bob", how="silent", place=15)
        self.user("ann", how="silent", place=3)
        self.get(c, "bob", "ann")
        self.until(lambda: self.place(c) == (3, "ann"))

    def test_a_place_nobody_confirms_any_more_goes(self):
        c = self.client()
        c.PLACE_EVERY, c.PLACE_LASTS = 0.2, 0.6
        bob = self.user("bob", how="silent", place=12)
        self.get(c, "bob")
        self.until(lambda: self.place(c) == (12, "bob"))
        bob.place = 0  # says nothing
        self.until(lambda: self.place(c) is None)
        self.assertEqual(c.progress()[folder_key(self.folder)].state, "queued")

    def test_someone_out_of_reach_when_asked_their_place_is_not_given_up_on(self):
        c = self.client()
        c.PLACE_EVERY = 0.2
        bob = self.user("bob", how="silent", place=12)
        self.get(c, "bob")
        self.until(lambda: self.place(c) == (12, "bob"))
        self.server.ports["bob"] = 0
        c.loop.call_soon_threadsafe(lambda: [wr.close() for wr in list(c.peers.values())])
        time.sleep(1)
        self.assertEqual(c.progress()[folder_key(self.folder)].state, "queued")
        self.server.ports["bob"] = bob.port
        bob.place = 9
        self.until(lambda: self.place(c) == (9, "bob"))

    def test_our_own_files_in_the_queue_dont_make_it_long(self):
        order = []
        def place(path):
            order.append(path)
            return len(order)
        c = self.client()
        self.user("bob", how="silent", place=place)
        folders = [os.path.join(self.staging, "f%02d" % n) for n in range(25)]
        for n, f in enumerate(folders):
            c.download(f, "Book %02d.cbz" % n, 100, [("bob", "@@x\\Book %02d.cbz" % n)])
        self.until(lambda: len(order) == 25 and any("number 25 in" in m for m in self.feed))
        self.assertEqual({p.state for p in c.progress().values()}, {"queued"})

    def test_a_cut_off_file_carries_on_where_it_was(self):
        c, u = self.client(), self.user("bob", how="short")
        self.get(c, "bob")
        self.until(lambda: len(u.offsets) >= 2)
        u.how = "send"
        self.assertEqual(self.ended(c).state, "finished")
        self.assertGreater(u.offsets[1], 0)
        self.assertTrue(self.whole())

    def test_another_users_half_is_never_carried_on(self):
        c = self.client()
        self.user("bob", how="short", data=b"x" * len(DATA))
        ann = self.user("ann")
        c.TRIES = 1
        self.get(c, "bob", "ann")
        self.assertEqual(self.ended(c).state, "finished")
        self.assertEqual(ann.offsets, [0])
        self.assertTrue(self.whole())

    def test_asked_to_pay(self):
        c = self.client()
        self.user("bob", how="silent", profile="Downloads: pay 5 USDT first")
        self.get(c, "bob")
        self.assertEqual(self.ended(c).state, "failed")
        self.assertIn("bob", c.blocked)
        with self.assertRaises(SourceError):
            self.get(c, "bob")

    def test_asked_to_verify(self):
        saved = []
        c = self.client(save_blocked=saved.append)
        self.user("bob", how="deny", say="Verification required")
        ann = self.user("ann")
        self.get(c, "bob", "ann")  # the next user is asked
        self.assertEqual(self.ended(c).state, "finished")
        self.assertEqual((len(ann.asked), [list(b) for b in saved]), (1, [["bob"]]))
        self.assertIn("Verification required", c.blocked["bob"])

    def test_carries_on_after_a_restart(self):
        c = self.client()
        u = self.user("bob", how="silent")
        self.get(c, "bob")
        self.until(lambda: u.asked)
        c.close()
        with open(os.path.join(self.folder, MARK), encoding="ascii") as f:
            self.assertEqual(json.load(f)["name"], BOOK)
        u.how = "send"
        c = self.client()
        self.assertTrue(c.busy())
        self.assertEqual(self.ended(c).state, "finished")
        self.assertTrue(self.whole())

    def test_the_server_going_away_doesnt_fail_it(self):
        c, u = self.client(), self.user("bob", how="silent")
        self.get(c, "bob")
        self.until(lambda: u.asked)
        self.server.hang_up("me")
        u.how = "send"
        self.assertEqual(self.ended(c).state, "finished")

    def test_forgotten(self):
        c, u = self.client(), self.user("bob", how="silent")
        self.get(c, "bob")
        self.until(lambda: u.asked)
        c.forget(self.folder)
        self.assertEqual((c.busy(), c.progress(), os.listdir(self.folder)), (False, {}, []))

    def test_an_offer_nobody_asked_for_is_turned_down(self):
        c, u = self.client(), self.user("bob", how="silent")
        self.get(c, "bob")
        self.until(lambda: u.asked)
        u.offer(u.open[0], "C:\\evil.exe")
        self.until(lambda: u.replies == [False])

    def test_only_addresses_out_on_the_internet(self):
        c = Quick()
        for ip in ("127.0.0.1", "192.168.1.1", "10.0.0.1", "169.254.1.1"):
            self.assertFalse(c._may_reach(ip, 80), ip)
        self.assertTrue(c._may_reach("8.8.8.8", 80))
        self.assertFalse(c._may_reach("8.8.8.8", 0))


class TestSharing(Net):
    def setUp(self):
        super().setUp()
        self.lib = os.path.join(self.tmp.name, "My Comics")
        os.makedirs(os.path.join(self.lib, "Terra Obscura"))
        for name, data in ((BOOK, DATA), ("notes.txt", b"private"), ("letter.pdf", b"private"), (".hidden.cbz", b"x"), ("half.cbz.part", b"x")):
            with open(os.path.join(self.lib, "Terra Obscura", name), "wb") as f:
                f.write(data)

    PATH = "My Comics\\Terra Obscura\\" + BOOK

    def test_only_comics_and_only_whats_listed(self):
        s = Shares([self.lib])
        self.assertEqual(s.counts(), (1, 1))
        self.assertEqual(s.lookup(self.PATH.upper()), (os.path.join(self.lib, "Terra Obscura", BOOK), len(DATA)))
        for bad in ("My Comics\\Terra Obscura\\notes.txt", "My Comics\\..\\staging", os.path.join(self.lib, "Terra Obscura", BOOK), ""):
            self.assertIsNone(s.lookup(bad), bad)
        r = w.Reader(w.unpack(s.shares_reply()[8:]))
        self.assertEqual((r.u32(), r.text()), (1, "My Comics\\Terra Obscura"))
        self.assertNotIn(self.tmp.name.encode(), w.unpack(s.shares_reply()[8:]))
        r = w.Reader(w.unpack(s.folder_reply(5, "My Comics")[8:]))
        self.assertEqual((r.u32(), r.text(), r.u32()), (5, "My Comics", 1))

    def test_folders_that_cant_be_shared(self):
        self.assertIsNone(problem(self.lib))
        root = os.path.abspath(os.sep)
        for bad in ("", "Comics", root, os.path.join(self.lib, "nope")):
            self.assertIsNotNone(problem(bad), bad)
        self.assertIsNotNone(problem(self.tmp.name, app_dir=self.lib))
        self.assertIsNotNone(problem(self.lib, app_dir=self.tmp.name))

    def test_one_of_us_downloads_from_another(self):
        bob = self.client("bob", "x", shares=[self.lib])
        self.until(lambda: self.server.counts.get("bob") == (1, 1))
        c = self.client()
        c.download(self.folder, BOOK, len(DATA), [("bob", self.PATH)])
        self.assertEqual(self.ended(c).state, "finished", self.feed)
        self.assertTrue(self.whole())
        self.until(lambda: not bob.uploads)

    def test_both_ways_through_the_server_when_one_cant_be_reached(self):
        for hidden in ("bob", "me"):
            with self.subTest(hidden=hidden):
                self.server.hidden = {hidden}
                self.server.counts.clear()  # what the last round's bob shared
                bob = self.client("bob", "x", shares=[self.lib])
                self.until(lambda: self.server.counts.get("bob") == (1, 1))
                c = self.client()
                c.download(self.folder, BOOK, len(DATA), [("bob", self.PATH)])
                self.assertEqual(self.ended(c).state, "finished", self.feed)
                self.assertTrue(self.whole())
                os.remove(os.path.join(self.folder, BOOK))
                bob.close()  # or the next round's logins, under the same names, cut these off mid-way
                c.close()

    def test_what_isnt_shared_is_refused(self):
        self.client("bob", "x", shares=[self.lib])
        self.until(lambda: self.server.counts.get("bob") == (1, 1))
        c = self.client()
        c.download(self.folder, "notes.cbz", 7, [("bob", "My Comics\\Terra Obscura\\notes.txt")])
        self.assertIn("File not shared", self.ended(c).error)

    def test_a_banned_user_gets_nothing(self):
        bob = self.client("bob", "x", shares=[self.lib])
        self.until(lambda: self.server.counts.get("bob") == (1, 1))
        bob.blocked["me"] = "their profile: pay first"
        c = self.client()
        c.download(self.folder, BOOK, len(DATA), [("bob", self.PATH)])
        self.assertIn("refused: Banned", self.ended(c).error)
        self.assertEqual(c.blocked, {})  # being refused isn't being asked for money


class TestSource(unittest.TestCase):
    def test_an_old_result_says_search_again(self):
        with self.assertRaises(SourceError) as e:
            SoulseekSource(None).download(Hit("soulseek", "k", "a.cbz", 1), "x")
        self.assertEqual(e.exception.kind, "expired")


if __name__ == "__main__":
    unittest.main()
