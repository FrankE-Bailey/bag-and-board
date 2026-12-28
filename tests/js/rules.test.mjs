import test from "node:test";
import assert from "node:assert/strict";
import {TYPE_NAMES, SOURCE_NAMES, READY_MADE, describe, checkRule, formatWhy} from "../../static/js/rules.js";

const r = (type, value, score = 10, label = "L") => ({label, type, value, score});

test("type and source names", () => {
  assert.deepEqual(Object.keys(TYPE_NAMES), ["contains", "words", "regex", "size", "outside", "source"]);
  assert.deepEqual(SOURCE_NAMES, {dc: "DC", easynews: "Easynews", usenet: "Usenet", getcomics: "GetComics", torrents: "Torrents", soulseek: "Soulseek"});
});

test("describe", () => {
  assert.equal(describe(r("contains", "digital", 10)), "name contains “digital”: +10");
  assert.equal(describe(r("regex", "\\bempire\\b", 5)), "name matches /\\bempire\\b/: +5");
  assert.equal(describe(r("contains", "hybrid", -10)), "name contains “hybrid”: -10");
  assert.equal(describe(r("size", "20-200", 3)), "size 20–200 MB: +3");
  assert.equal(describe(r("size", "20-", 3)), "size at least 20 MB: +3");
  assert.equal(describe(r("size", "-5", 0)), "size up to 5 MB: +0");
  assert.equal(describe(r("source", "dc", 2)), "from DC: +2");
});

test("checkRule messages match the server's", () => {
  assert.equal(checkRule(r("contains", "digital")), null);
  assert.equal(checkRule(r("contains", "digital", 10, "  ")), "Each rule needs a label");
  assert.equal(checkRule(r("contains", " ")), "L: needs a value");
  assert.equal(checkRule(r("nope", "x")), "L: type must be one of contains, words, regex, size, outside, source");
  assert.equal(checkRule(r("contains", "x", 101)), "L: score must be a whole number from -100 to 100");
  assert.equal(checkRule(r("contains", "x", 1.5)), "L: score must be a whole number from -100 to 100");
  assert.equal(checkRule(r("contains", "x", "5")), "L: score must be a whole number from -100 to 100");
  assert.equal(checkRule(r("size", "abc")), "L: size must be a range in MB like 20-200, 20- or -5");
  assert.equal(checkRule(r("size", "9-3")), "L: size must be a range in MB like 20-200, 20- or -5");
  assert.equal(checkRule(r("size", "-")), "L: size must be a range in MB like 20-200, 20- or -5");
  assert.equal(checkRule(r("size", "2.5-10")), null);
  assert.equal(checkRule(r("source", "ftp")), "L: source must be one of dc, easynews, usenet, getcomics, torrents, soulseek");
  assert.equal(checkRule(r("source", "DC")), null);
});

test("formatWhy", () => {
  assert.equal(formatWhy(["+10 digital", "+5 Empire", "+2 DC"]), "+10 digital, +5 Empire, +2 DC");
  assert.equal(formatWhy([]), "no points");
  assert.equal(formatWhy(undefined), "no points");
});

test("rules that leave results out", () => {
  assert.equal(describe(r("words", "c2c, fan edit", "exclude")), "name has “c2c” or “fan edit”: left out");
  assert.equal(describe(r("outside", "5-1500", "exclude")), "size isn't 5–1500 MB: left out");
  assert.equal(checkRule(r("words", "c2c", "exclude")), null);
  assert.equal(checkRule(r("words", " , ", "exclude")), "L: needs a value");
  assert.equal(checkRule(r("outside", "x", "exclude")), "L: size must be a range in MB like 20-200, 20- or -5");
  for (const m of READY_MADE) assert.equal(checkRule(m), null);
});
