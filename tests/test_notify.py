import datetime
import json
import unittest
import urllib.parse

import notify
from activity import Activity

TG = "123456:fake-telegram-token"
HOOK = "https://discord.com/api/webhooks/1/fake-webhook-secret"


class FakeHttp:
    def __init__(self, fail=0, status=200):
        self.calls, self.fail, self.status = [], fail, status

    def __call__(self, url, data, headers):
        self.calls.append((url, data, dict(headers)))
        if self.fail:
            self.fail -= 1
            raise OSError("connection refused for %s" % url)
        return self.status


class FakeSmtp:
    sent = []

    def __init__(self, host, port, timeout=None):
        self.host, self.port, self.log = host, port, []

    def starttls(self, context=None):
        self.log.append("starttls")

    def login(self, user, password):
        self.log.append(("login", user))

    def send_message(self, m):
        FakeSmtp.sent.append((self.host, self.port, m["To"], m["Subject"], m.get_content().strip(), self.log))

    def quit(self):
        pass


class FakeCat:
    def __init__(self, settings=None):
        self.s = {"notifications": settings} if settings is not None else {}

    def settings_get(self, k, d):
        return self.s.get(k, d)

    def settings_set(self, k, v):
        self.s[k] = v


def on(name, **fields):
    s = notify.merged({})
    s["providers"][name].update(enabled=True, **fields)
    return s


class TestSettings(unittest.TestCase):
    def test_defaults_are_off(self):
        s = notify.merged({})
        self.assertFalse(s["digest"])
        self.assertEqual(set(s["providers"]), set(notify.PROVIDERS))
        self.assertTrue(all(not p["enabled"] for p in s["providers"].values()))
        self.assertEqual(s["providers"]["ntfy"]["server"], "https://ntfy.sh")

    def test_secrets_are_write_only(self):
        s = notify.apply({}, {"providers": {"telegram": {"enabled": True, "token": TG, "chat_id": "42"},
                                            "discord": {"webhook": HOOK}}})
        pub = notify.public(s)
        self.assertEqual(pub["providers"]["telegram"]["token"], {"set": True})
        self.assertEqual(pub["providers"]["telegram"]["chat_id"], "42")
        self.assertNotIn(TG, json.dumps(pub))
        self.assertNotIn(HOOK, json.dumps(pub))
        kept = notify.apply(s, {"providers": {"telegram": {"token": {"set": True}, "chat_id": "43"}}})
        self.assertEqual(kept["providers"]["telegram"]["token"], TG)
        cleared = notify.apply(s, {"providers": {"telegram": {"token": ""}}})
        self.assertEqual(cleared["providers"]["telegram"]["token"], "")

    def test_bad_input_is_refused(self):
        for body in ({"providers": {"nope": {}}}, {"providers": {"email": {"port": "abc"}}},
                     {"providers": {"ntfy": {"server": "ftp://x"}}}, {"providers": {"email": {"security": "rot13"}}},
                     {"providers": {"discord": {"events": ["filed", "dancing"]}}}, {"digest": "yes"}):
            with self.assertRaises(ValueError, msg=body):
                notify.apply({}, body)


class TestSend(unittest.TestCase):
    def test_pushover(self):
        h = FakeHttp()
        notify.send("pushover", on("pushover", token="tok", user="usr")["providers"]["pushover"], "Filed", "Saga #1", http=h)
        url, data, _ = h.calls[0]
        self.assertEqual(url, "https://api.pushover.net/1/messages.json")
        self.assertEqual(urllib.parse.parse_qs(data.decode()),
                         {"token": ["tok"], "user": ["usr"], "title": ["Filed"], "message": ["Saga #1"]})

    def test_telegram_discord_ntfy(self):
        h = FakeHttp()
        notify.send("telegram", on("telegram", token=TG, chat_id="42")["providers"]["telegram"], "Filed", "Saga #1", http=h)
        notify.send("discord", on("discord", webhook=HOOK)["providers"]["discord"], "Filed", "Saga #1", http=h)
        notify.send("ntfy", on("ntfy", topic="comics", token="nt")["providers"]["ntfy"], "Filed", "Saga #1", http=h)
        (u1, d1, _), (u2, d2, _), (u3, d3, h3) = h.calls
        self.assertEqual(u1, "https://api.telegram.org/bot%s/sendMessage" % TG)
        self.assertEqual(json.loads(d1), {"chat_id": "42", "text": "Filed\nSaga #1"})
        self.assertEqual((u2, json.loads(d2)), (HOOK, {"content": "**Filed**\nSaga #1"}))
        self.assertEqual((u3, d3.decode(), h3["Title"], h3["Authorization"]),
                         ("https://ntfy.sh/comics", "Saga #1", "Filed", "Bearer nt"))

    def test_email(self):
        FakeSmtp.sent = []
        cfg = on("email", host="smtp.example", port=587, security="starttls", user="me", password="pw",
                 to="me@example.com")["providers"]["email"]
        notify.send("email", cfg, "Filed", "Saga #1", smtp=FakeSmtp)
        host, port, to, subj, body, log = FakeSmtp.sent[0]
        self.assertEqual((host, port, to, subj, body), ("smtp.example", 587, "me@example.com", "Bag & Board: Filed",
                                                        "Saga #1"))
        self.assertEqual(log, ["starttls", ("login", "me")])

    def test_errors_never_carry_secrets(self):
        with self.assertRaises(notify.NotifyError) as e:
            notify.send("telegram", on("telegram", token=TG, chat_id="42")["providers"]["telegram"], "t", "x",
                        http=FakeHttp(fail=1))
        self.assertNotIn(TG, str(e.exception))
        with self.assertRaises(notify.NotifyError) as e:
            notify.send("discord", on("discord", webhook=HOOK)["providers"]["discord"], "t", "x", http=FakeHttp(status=404))
        self.assertNotIn("fake-webhook-secret", str(e.exception))
        self.assertIn("404", str(e.exception))

    def test_unready_provider_says_what_is_missing(self):
        with self.assertRaises(notify.NotifyError) as e:
            notify.send("telegram", notify.merged({})["providers"]["telegram"], "t", "x", http=FakeHttp())
        self.assertIn("bot token", str(e.exception))


class Clock:
    def __init__(self):
        self.t = 1_000_000.0

    def __call__(self):
        return self.t


class TestNotifier(unittest.TestCase):
    def setUp(self):
        self.feed, self.http, self.clock = Activity(), FakeHttp(), Clock()
        self.local = [datetime.datetime(2026, 12, 26, 7, 0)]
        self.settings = on("discord", webhook=HOOK)
        self.cat = FakeCat(self.settings)
        self.n = notify.Notifier(self.cat, self.feed, http=self.http, clock=self.clock, local=lambda: self.local[0])
        self.feed.listen(self.n.on_entry)

    def sent(self):
        return [json.loads(d)["content"] for _, d, _ in self.http.calls]

    def test_events_are_sent_others_not(self):
        self.feed.add("download", "Saga #1: filed as Saga 001.cbz", event="filed")
        self.feed.add("download", "Saga #2: queued")
        self.n.tick()
        self.assertEqual(self.sent(), ["**Filed**\nSaga #1: filed as Saga 001.cbz"])

    def test_only_chosen_events(self):
        self.settings["providers"]["discord"]["events"] = ["failed"]
        self.feed.add("download", "Saga #1: filed", event="filed")
        self.feed.add("download", "Saga #2: Easynews answered HTTP 404", event="failed", level="error")
        self.n.tick()
        self.assertEqual(self.sent(), ["**Download failed**\nSaga #2: Easynews answered HTTP 404"])

    def test_retries_three_times_then_says_so_once(self):
        self.http.fail = 10
        self.feed.add("download", "Saga #1: filed", event="filed")
        for _ in range(6):
            self.n.tick()
            self.clock.t += 600
        self.assertEqual(len(self.http.calls), 3)
        said = [e["msg"] for e in self.feed.since(0) if e["src"] == "notify"]
        self.assertEqual(len(said), 1)
        self.assertIn("Discord", said[0])
        self.assertNotIn("fake-webhook-secret", said[0])

    def test_retry_waits(self):
        self.http.fail = 1
        self.feed.add("download", "Saga #1: filed", event="filed")
        self.n.tick()
        self.n.tick()
        self.assertEqual(len(self.http.calls), 1)  # not again at once
        self.clock.t += 61
        self.n.tick()
        self.assertEqual(len(self.http.calls), 2)

    def test_digest_once_a_day_after_eight(self):
        self.settings["digest"] = True
        self.feed.add("download", "Saga #1: filed", event="filed")
        self.feed.add("catalogue", "ComicVine: 2 new issues for Saga", event="new_issues")
        self.n.tick()
        self.assertEqual(self.http.calls, [])
        self.local[0] = datetime.datetime(2026, 12, 26, 8, 5)
        self.n.tick()
        self.assertEqual(self.sent(), ["**Today in Bag & Board**\nFiled: Saga #1: filed\n"
                                       "New issues: ComicVine: 2 new issues for Saga"])
        self.feed.add("download", "Saga #2: filed", event="filed")
        self.n.tick()
        self.assertEqual(len(self.http.calls), 1)  # tomorrow's
        self.local[0] = datetime.datetime(2026, 12, 27, 8, 0)
        self.n.tick()
        self.assertEqual(len(self.http.calls), 2)

    def test_source_down_only_after_an_hour(self):
        self.feed.add("download", "Couldn't read Easynews's downloads: timed out", event="source_down:easynews", level="error")
        self.n.tick()
        self.clock.t += 1800
        self.feed.add("download", "Easynews's downloads can be read again", event="source_up:easynews")
        self.clock.t += 3600
        self.n.tick()
        self.assertEqual(self.http.calls, [])
        self.feed.add("download", "Couldn't read Easynews's downloads: timed out", event="source_down:easynews", level="error")
        self.clock.t += 3601
        self.n.tick()
        self.n.tick()
        self.assertEqual(self.sent(), ["**Source down**\nCouldn't read Easynews's downloads: timed out "
                                       "(over an hour now)"])

    def test_off_provider_sends_nothing(self):
        self.settings["providers"]["discord"]["enabled"] = False
        self.feed.add("download", "Saga #1: filed", event="filed")
        self.n.tick()
        self.assertEqual(self.http.calls, [])

    def test_send_test(self):
        self.assertEqual(self.n.test("discord"), {"ok": True})
        self.assertIn("test", self.sent()[0].lower())
        with self.assertRaises(notify.NotifyError):
            self.n.test("pushover")  # no token yet


class TestFeedEvents(unittest.TestCase):
    def test_listeners_get_events_and_a_bad_one_is_harmless(self):
        feed, got = Activity(), []
        feed.listen(lambda e: 1 / 0)
        feed.listen(got.append)
        feed.add("download", "x", event="filed")
        self.assertEqual([(e["msg"], e["event"]) for e in got], [("x", "filed")])


if __name__ == "__main__":
    unittest.main()
