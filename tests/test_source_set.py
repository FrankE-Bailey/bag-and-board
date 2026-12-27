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
    airdc_user, airdc_pass = "u", "p"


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

    def make(self, fake=True, cfg=None):
        def build(name, settings):
            s = Fake(name, settings)
            self.built.append(s)
            return s
        return SourceSet(self.cat, FakeAir(), cfg or Cfg(), build=build if fake else None)

    def test_a_new_install_searches_getcomics_alone(self):
        for user, password in (("", ""), ("me", ""), ("", "p"), ("mylar-airdcpp", "CHANGE-ME")):  # the last: the old example's
            cfg = Cfg()
            cfg.airdc_user, cfg.airdc_pass = user, password
            ss = self.make(cfg=cfg)
            self.assertEqual([s.name for s in ss.enabled()], ["getcomics"], (user, password))
            self.assertEqual(ss.statuses(), {"dc": "off", "easynews": "off", "usenet": "off", "getcomics": "ok", "torrents": "off"})
        self.assertEqual(ss.rules(), scoring.DEFAULT_RULES)
        self.assertEqual({n: DEFAULTS[n]["enabled"] for n in DEFAULTS},
                         {"dc": False, "easynews": False, "usenet": False, "getcomics": True, "torrents": False})

    def test_an_airdc_login_in_config_turns_the_hubs_on_until_settings_says_otherwise(self):
        self.assertEqual([s.name for s in self.make().enabled()], ["dc", "getcomics"])
        self.cat.settings_set("sources", {"easynews": {"enabled": False}})  # saved, but nothing about the hubs
        self.assertEqual([s.name for s in self.make().enabled()], ["dc", "getcomics"])
        self.cat.settings_set("sources", {"dc": {"enabled": False}})
        self.assertEqual([s.name for s in self.make().enabled()], ["getcomics"])
        self.cat.settings_set("sources", {"dc": {"enabled": True}, "getcomics": {"enabled": False}})
        cfg = Cfg()
        cfg.airdc_user = cfg.airdc_pass = ""
        self.assertEqual([s.name for s in self.make(cfg=cfg).enabled()], ["dc"])  # what's saved wins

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
        self.assertEqual([s.name for s in ss.enabled()], ["dc", "easynews", "getcomics"])
        en = ss.get("easynews")
        self.assertEqual(en.settings["user"], "u")
        self.assertIs(ss.enabled()[1], en)  # unchanged settings keep the same instance
        self.cat.settings_set("sources", {"easynews": {"enabled": False, "user": "u", "password": "p"}})
        ss.reload()
        self.assertEqual([s.name for s in ss.enabled()], ["dc", "getcomics"])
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
        self.assertEqual([type(s).__name__ for s in ss.enabled()], ["DCSource", "EasynewsSource", "UsenetSource", "GetComicsSource"])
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


import source_set  # noqa: E402


class TestTorrentSettings(unittest.TestCase):
    ON = {"torrents": {"enabled": True, "indexers": [{"name": "Prowlarr", "url": "http://localhost:9696/1", "key": "K1"}],
                       "qbit": {"url": "http://localhost:8080", "user": "frank", "password": "P1"}}}

    def test_secrets_never_come_out(self):
        s = source_set.apply({}, self.ON)
        self.assertEqual(sorted(source_set.secrets(s)), ["K1", "P1"])
        out = source_set.public(s)["torrents"]
        self.assertEqual((out["qbit"]["password"], out["indexers"][0]["key"]), ({"set": True}, {"set": True}))
        self.assertIs(out["auto"], False)  # automatic search leaves torrents alone until told otherwise
        self.assertEqual(out["qbit"]["category"], "bagandboard")

    def test_password_kept_but_not_for_another_host(self):
        s = source_set.apply({}, self.ON)
        same = source_set.apply(s, {"torrents": {"auto": True, "qbit": {"url": "http://localhost:9090", "password": {"set": True}}}})
        self.assertEqual((same["torrents"]["qbit"]["password"], same["torrents"]["auto"]), ("P1", True))
        self.assertEqual(same["torrents"]["indexers"], s["torrents"]["indexers"])
        moved = source_set.apply(s, {"torrents": {"qbit": {"url": "http://evil.example"}}})
        self.assertEqual(moved["torrents"]["qbit"]["password"], "")

    def test_wrong_settings(self):
        for bad in ({"auto": 1}, {"qbit": []}, {"qbit": {"url": "ftp://x"}}, {"qbit": {"user": 5}}, {"indexers": {}}):
            with self.assertRaises(ValueError):
                source_set.apply({}, {"torrents": bad})
