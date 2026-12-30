import test from "node:test";
import assert from "node:assert/strict";
import {shiftWeek, weekLabel, fetchedNote} from "../../static/js/releases.js";

test("shiftWeek moves whole weeks across months, years and clock changes", () => {
  assert.equal(shiftWeek("2026-12-21", 1), "2026-12-28");
  assert.equal(shiftWeek("2026-12-28", 1), "2027-01-04");
  assert.equal(shiftWeek("2027-03-29", -1), "2027-03-22");
  assert.equal(shiftWeek("2027-11-01", -1), "2027-10-25");
  assert.equal(shiftWeek("2026-12-21", 0), "2026-12-21");
});

test("weekLabel names this, next and last week", () => {
  assert.equal(weekLabel("2026-12-21", "2026-12-27", "2026-12-21"), "This week · 21–27 Dec 2026");
  assert.equal(weekLabel("2026-12-28", "2027-01-03", "2026-12-21"), "Next week · 28 Dec 2026 – 3 Jan 2027");
  assert.equal(weekLabel("2026-12-14", "2026-12-20", "2026-12-21"), "Last week · 14–20 Dec 2026");
  assert.equal(weekLabel("2026-11-30", "2026-12-06", "2026-12-21"), "30 Nov – 6 Dec 2026");
});

test("fetchedNote", () => {
  const now = new Date(2026, 11, 25, 15, 0, 0);
  const t = now.getTime() / 1000 - 3 * 3600;
  assert.equal(fetchedNote(null, true, false, now), "Fetching from ComicVine…");
  assert.equal(fetchedNote(t, true, false, now), "Fetching from ComicVine…");
  assert.equal(fetchedNote(null, false, false, now), "Nothing listed yet");
  assert.equal(fetchedNote(t, false, false, now), "Checked 3 hours ago");
  assert.equal(fetchedNote(t, false, true, now), "Checked 3 hours ago · ComicVine's list was cut short at 500 issues");
});

test("fetchedNote says a failed fetch", () => {
  const now = new Date(2026, 11, 25, 15, 0, 0);
  const t = now.getTime() / 1000 - 3 * 3600;
  assert.equal(fetchedNote(null, false, false, now, "ComicVine: key rejected"), "Couldn't fetch from ComicVine: ComicVine: key rejected");
  assert.equal(fetchedNote(t, false, false, now, "busy"), "Couldn't fetch from ComicVine: busy · last checked 3 hours ago");
  assert.equal(fetchedNote(null, true, false, now, "busy"), "Fetching from ComicVine…");
});

test("the second source's notes", async () => {
  const {earlyNote, newMeta, releaseCover, coverCredit} = await import("../../static/js/releases.js");
  const p = {image: "https://p/a b.jpg", from: "Metron"}, cv = "https://comicvine.gamespot.com/a/uploads/scale_small/6/67663/123-abc.jpg";
  assert.deepEqual(releaseCover({cover_url: null, early_cover: p}), {src: "/api/release-image?url=https%3A%2F%2Fp%2Fa%20b.jpg", title: "Cover from Metron"});
  assert.deepEqual(releaseCover({cover_url: cv, early_cover: p}), {src: "/api/cv-image?url=" + encodeURIComponent(cv), title: ""});
  assert.equal(releaseCover({cover_url: null}), null);
  const v = {yours: [{items: [{early_cover: p}]}], new: [{items: [{early_cover: {image: "x", from: "Image Comics"}}, {early_cover: p}, {early_cover: null}, {}]}]};
  assert.equal(coverCredit(v), " · early covers from Image Comics, Metron");
  assert.equal(coverCredit({yours: [], new: [{items: [{}]}]}), "");
  assert.equal(earlyNote({early: true, early_error: null}), "");
  assert.equal(earlyNote({early: true, early_error: "TalkHard didn't answer"}), " · TalkHard didn't answer, so some comics may be missing");
  assert.equal(newMeta({volume: {start_year: "2026"}, store_date: "2026-12-30", early: true}), "(2026) · 2026-12-30 · not on ComicVine yet");
  assert.equal(newMeta({volume: {}, store_date: "2026-12-30"}), "2026-12-30");
});

test("issueLabel and viewMode", async () => {
  const {issueLabel, viewMode} = await import("../../static/js/releases.js");
  assert.equal(issueLabel({series: "Batman", number: "12", annual: 0}), "Batman #12");
  assert.equal(issueLabel({series: "Batman", number: "2", annual: 1}), "Batman Annual #2");
  assert.equal(issueLabel({volume: {name: "New Thing"}, number: "1"}), "New Thing #1");
  assert.equal(issueLabel({volume: {name: null}, number: null}), "? #?");
  assert.equal(viewMode("list"), "list");
  assert.equal(viewMode("shelf"), "shelf");
  assert.equal(viewMode(""), "shelf");
  assert.equal(viewMode("nonsense"), "shelf");
});
