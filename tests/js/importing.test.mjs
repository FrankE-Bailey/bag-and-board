import {test} from "node:test";
import assert from "node:assert/strict";
import {guessChip, sureCount, candidateLabel, otherName} from "../../static/js/importing.js";

test("guessChip", () => {
  assert.equal(guessChip(null), null);
  assert.deepEqual(guessChip({state: "done", confidence: "sure", matched: 38, count: 40}),
                   {text: "sure · 38 of 40 files match", cls: "digital"});
  assert.deepEqual(guessChip({state: "done", confidence: "likely", matched: 1, count: 1}),
                   {text: "likely · 1 of 1 file matches", cls: "scan"});
  assert.deepEqual(guessChip({state: "done", confidence: "unsure", matched: 0, count: 3}),
                   {text: "unsure · 0 of 3 files match", cls: ""});
  assert.deepEqual(guessChip({state: "undone", confidence: "sure", matched: 2, count: 2}),
                   {text: "import undone · 2 of 2 files match", cls: ""});
  assert.deepEqual(guessChip({state: "error", error: "ComicVine: bad reply"}),
                   {text: "ComicVine: bad reply", cls: "dead"});
  assert.deepEqual(guessChip({state: "waiting"}), {text: "waiting for a ComicVine key", cls: ""});
});

test("sureCount", () => {
  const sure = {state: "done", confidence: "sure", best: {volume_id: "1"}};
  assert.equal(sureCount([
    {action: "add", guess: sure}, {action: "add", guess: {...sure, confidence: "likely"}},
    {action: "link", guess: sure}, {action: "add", guess: null}, {action: "add", guess: {...sure, state: "undone"}},
  ]), 1);
});

test("candidateLabel", () => {
  assert.equal(candidateLabel({name: "Saga", start_year: "2012", publisher: "Image", issues: 66, matched: 54}),
               "Saga (2012) · Image · 66 issues · 54 files match");
  assert.equal(candidateLabel({name: "X", start_year: null, publisher: null, issues: 1, matched: null, in_catalogue: true}),
               "X · 1 issue · in your catalogue");
});

test("otherName offers a folder's name only when it differs", () => {
  assert.equal(otherName("Spider-Man: Miles", "Miles Morales: Spider-Man"), "Spider-Man: Miles");
  assert.equal(otherName("The Batman & Robin", "Batman and Robin"), null);
  assert.equal(otherName("", "X"), null);
});
