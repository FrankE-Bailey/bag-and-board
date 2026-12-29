import test from "node:test";
import assert from "node:assert/strict";
import {yandexUrl, sizeLine, checkLine, startName, canAdd, needs, guessLine, compareLines} from "../../static/js/add-cover.js";

test("the picture's address is passed whole", () => {
  assert.equal(yandexUrl("https://a.b/c d.jpg?x=1&y=2"), "https://yandex.com/images/search?rpt=imageview&url=https%3A%2F%2Fa.b%2Fc%20d.jpg%3Fx%3D1%26y%3D2");
});

test("a size is weighed against Metron's, and a small one said so", () => {
  assert.equal(sizeLine({w: 1171, h: 1800}, {w: 832, h: 1280}), "1171 by 1800, bigger than Metron's 832 by 1280.");
  assert.match(sizeLine({w: 600, h: 900}, {w: 832, h: 1280}), /smaller than Metron's 832 by 1280\. Most released variants are at least 1500 tall/);
  assert.equal(sizeLine({w: 1171, h: 1800}, null), "1171 by 1800.");
});

test("what the search found", () => {
  const r = [{name: "a (B Variant).cbz", variant: "B"}, {name: "a (B Variant).cbz", variant: "B"}, {name: "the issue.cbz", variant: null}];
  assert.deepEqual(checkLine({results: r}, true).names, ["a (B Variant).cbz"]);
  assert.equal(checkLine({results: r}, true).found, true);
  assert.match(checkLine({results: []}, true).text, /looks new/);
  assert.match(checkLine({results: []}, false).text, /DC isn't connected/);
  assert.match(checkLine(null, true).text, /Couldn't search/);
});

test("a name that says nothing isn't filled in", () => {
  assert.deepEqual([{called: "Cover B Hack", name: "Cover B"}, {called: null, name: "Variant Cover"}, {called: null, name: "Cover C"}, {called: null, name: ""}].map(startName),
    ["Cover B Hack", "", "Cover C", ""]);
});

test("it can be added once there's a picture, a name, and the search has finished", () => {
  assert.equal(canAdd(true, "Cover B", true), true);
  assert.equal(canAdd(true, "Cover B", false), false);
  assert.equal(canAdd(false, "Cover B", true), false);
  assert.equal(canAdd(true, "  ", true), false);
});

test("a guess is filled in as a start", () => {
  assert.equal(startName({called: null, guess: "Cover B Laura Braga", name: "Variant Cover"}), "Cover B Laura Braga");
  assert.match(guessLine({guess: "Cover B Laura Braga", both: true}), /ComicVine.*Grand Comics Database lists it too.*signature/);
  assert.doesNotMatch(guessLine({guess: "Cover B Laura Braga", both: false}), /Grand/);
  assert.equal(guessLine({guess: null}), "");
  assert.equal(guessLine(null), "");
});

test("it says what's still needed", () => {
  assert.equal(needs(false, "", false), "Still needed: a picture, and which cover it is.");
  assert.equal(needs(true, " ", true), "Still needed: which cover it is.");
  assert.equal(needs(false, "Cover B", true), "Still needed: a picture.");
  assert.equal(needs(true, "Cover B", false), "Waiting for the check above to finish.");
  assert.equal(needs(true, "Cover B", true), "");
});

test("what comparing the pictures found", () => {
  assert.deepEqual(compareLines({metron: "same", have: null}), [{text: "It's the same picture as Metron's.", warn: false}]);
  assert.match(compareLines({metron: "art", have: null})[0].text, /same art as Metron's, in another version/);
  assert.deepEqual(compareLines({metron: "different", have: {name: "Cover C", how: "same"}}).map((l) => l.warn), [true, true]);
  assert.match(compareLines({metron: null, have: {name: "Cover C", how: "same"}})[0].text, /already have this one: Cover C/);
  assert.match(compareLines({metron: null, have: {name: "Cover C", how: "art"}})[0].text, /same art as your Cover C/);
  assert.deepEqual(compareLines({metron: null, have: null}), []);
});
