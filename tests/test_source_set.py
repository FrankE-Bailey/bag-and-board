import os
import tempfile
import unittest

import catalogue
import scoring
from source_set import DEFAULTS, SourceSet, public
from sources import SourceError


class FakeAir:
    def status(self):
        return "ok"


class Cfg:
    search_gap, collect_wait = 10, 5


class Fake:
    def __init__(self, name, settings):
        self.name, self.settings, self.busy_now = name, settings, False

    def busy(self):
        return self.busy_now

    def status(self):
        return "ok"


class TestSourceSet(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cat = catalogue.Catalogue(os.path.join(self.tmp.name, "app.db"))
        self.built = []

    def tearDown(self):
        self.tmp.cleanup()

    def make(self, fake=True):
        def build(name, settings):
            s = Fake(name, settings)
            self.built.append(s)
            return s
        return SourceSet(self.cat, FakeAir(), Cfg(), build=build if fake else None)

    def test_defaults(self):
        ss = self.make()
        self.assertEqual([s.name for s in ss.enabled()], ["dc"])
        self.assertEqual(ss.statuses(), {"dc": "ok", "easynews": "off", "usenet": "off", "getcomics": "off"})
        self.assertEqual(ss.rules(), scoring.DEFAULT_RULES)
        self.assertFalse(DEFAULTS["easynews"]["enabled"])
        self.assertEqual(DEFAULTS["getcomics"], {"enabled": False})

    def test_getcomics_turned_on_builds_the_real_source(self):
        self.cat.settings_set("sources", {"getcomics": {"enabled": True}})
        ss = self.make(fake=False)
        self.assertEqual([type(s).__name__ for s in ss.enabled()], ["DCSource", "GetComicsSource"])
        self.assertEqual(ss.statuses()["getcomics"], "ok")
        self.assertEqual(public(ss.settings())["getcomics"], {"enabled": True})

    def test_source_set_rebuilds_on_change(self):
        ss = self.make()
        self.cat.settings_set("sources", {"easynews": {"enabled": True, "user": "u", "password": "p"}})
        ss.reload()
        self.assertEqual([s.name for s in ss.enabled()], ["dc", "easynews"])
        en = ss.get("easynews")
        self.assertEqual(en.settings["user"], "u")
        self.assertIs(ss.enabled()[1], en)  # unchanged settings keep the same instance
        self.cat.settings_set("sources", {"easynews": {"enabled": False, "user": "u", "password": "p"}})
        ss.reload()
        self.assertEqual([s.name for s in ss.enabled()], ["dc"])
        self.assertIs(ss.get("easynews"), en)  # its downloads in flight can still finish
        self.assertEqual(ss.statuses()["easynews"], "off")

    def test_changed_source_with_downloads_in_flight_is_still_watched(self):
        ss = self.make()
        self.cat.settings_set("sources", {"easynews": {"enabled": True, "user": "u", "password": "p"}})
        ss.reload()
        old = ss.get("easynews")
        old.busy_now = True
        self.cat.settings_set("sources", {"easynews": {"enabled": True, "user": "u", "password": "new"}})
        ss.reload()
        new = ss.get("easynews")
        self.assertIsNot(new, old)
        self.assertEqual(new.settings["password"], "new")
        self.assertIn(old, ss.watched())
        old.busy_now = False
        self.assertNotIn(old, ss.watched())

    def test_real_sources_build(self):
        self.cat.settings_set("sources", {"dc": {"enabled": True}, "easynews": {"enabled": True, "user": "u", "password": "p"},
                                          "usenet": {"enabled": True, "indexers": [
                                              {"name": "AltHub", "url": "https://api.althub.example", "key": "k", "enabled": True}],
                                              "sab": {"url": "http://localhost:1", "key": "s", "category": "comics"}}})
        ss = self.make(fake=False)
        self.assertEqual([type(s).__name__ for s in ss.enabled()], ["DCSource", "EasynewsSource", "UsenetSource"])
        self.assertEqual(ss.statuses()["usenet"], "unreachable")  # nothing listens on port 1

    def test_rules_from_settings(self):
        r = [{"label": "x", "type": "contains", "value": "x", "score": 1}]
        self.cat.settings_set("rules", r)
        self.assertEqual(self.make().rules(), r)


if __name__ == "__main__":
    unittest.main()


class TestKeysFollowTheirAddress(unittest.TestCase):
    def test_key_dropped_when_address_host_changes(self):
        import source_set
        stored = source_set.apply({}, {"usenet": {"indexers": [{"name": "Geek", "url": "https://api.geek.example", "key": "K1"}],
                                                  "sab": {"url": "http://localhost:8085", "key": "S1"}}})
        moved = source_set.apply(stored, {"usenet": {"indexers": [{"name": "Geek", "url": "https://evil.example"}],
                                                     "sab": {"url": "http://evil.example:8085"}}})
        self.assertEqual(moved["usenet"]["indexers"][0]["key"], "")
        self.assertEqual(moved["usenet"]["sab"]["key"], "")
        same = source_set.apply(stored, {"usenet": {"indexers": [{"name": "Geek", "url": "https://API.geek.example/v2"}],
                                                    "sab": {"url": "http://localhost:8085/sabnzbd"}}})
        self.assertEqual((same["usenet"]["indexers"][0]["key"], same["usenet"]["sab"]["key"]), ("K1", "S1"))
        fresh = source_set.apply(stored, {"usenet": {"indexers": [{"name": "Geek", "url": "https://new.example", "key": "K2"}]}})
        self.assertEqual(fresh["usenet"]["indexers"][0]["key"], "K2")
