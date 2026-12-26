import test from "node:test";
import assert from "node:assert/strict";
import {groupByFolder, groupBySeries, folderOf, baseName, isVariantFolder, collectSummary,
  actionLabel, progressText, skipToEnd, previewRows, keyAction, filesMatched, numberRange, yearClash, volumeYearClash, dropSummary, missingSeries, dropGroups} from "../../static/js/work.js";

test("folders and names from Windows and / paths", () => {
  assert.equal(folderOf("q:\\Comics\\Other\\x 001.cbz"), "q:\\Comics\\Other");
  assert.equal(baseName("q:\\Comics\\Other\\x 001.cbz"), "x 001.cbz");
  assert.equal(folderOf("/a/b/c.cbz"), "/a/b");
  assert.equal(folderOf("loose.cbz"), "");
});

test("groupByFolder", () => {
  assert.deepEqual(groupByFolder([]), []);
  const files = [
    {path: "q:\\L\\Zeta\\b.cbz", reason: "r1"}, {path: "q:\\L\\Élan\\x.cbz", reason: "r2"},
    {path: "q:\\L\\Zeta\\a.cbz", reason: "r1"}, {path: "q:\\L\\alpha\\c.cbz", reason: "r3"},
  ];
  const g = groupByFolder(files);
  assert.deepEqual(g.map((x) => x.folder), ["q:\\L\\alpha", "q:\\L\\Élan", "q:\\L\\Zeta"]);  // case and accents ignored
  assert.deepEqual(g[2].files.map((f) => baseName(f.path)), ["a.cbz", "b.cbz"]);
  assert.equal(g[1].name, "Élan");
  assert.deepEqual(g[2].reasons, ["r1"]);
});

test("groupBySeries", () => {
  assert.deepEqual(groupBySeries([]), []);
  const rows = [
    {comic_id: "2", series: "Batman", number: "10", annual: false},
    {comic_id: "1", series: "Ábaco", number: "2", annual: false},
    {comic_id: "2", series: "Batman", number: "1", annual: true},
    {comic_id: "2", series: "Batman", number: "2", annual: false},
    {comic_id: "3", series: null, number: "1", annual: false},
  ];
  const g = groupBySeries(rows);
  assert.deepEqual(g.map((x) => x.comic_id), ["1", "2", "3"]);  // no name sorts last
  assert.deepEqual(g[1].items.map((r) => (r.annual ? "A" : "") + r.number), ["2", "10", "A1"]);  // issues by number, then annuals
  assert.equal(g[0].series, "Ábaco");
});

test("variant folders", () => {
  for (const n of ["Variants", "Variant Covers", "variant"]) assert.equal(isVariantFolder(n), true);
  for (const n of ["V2024", "Covers", ""]) assert.equal(isVariantFolder(n), false);
});

test("collect summary", () => {
  assert.equal(collectSummary({matched: [1, 2], unmatched: [1]}), "2 to collect · 1 left where it is");
  assert.equal(collectSummary({matched: [1], unmatched: [1, 2, 3]}), "1 to collect · 3 left where they are");
  assert.equal(collectSummary({matched: [], unmatched: []}), "Nothing to collect");
});

test("actionLabel", () => {
  assert.equal(actionLabel({action: "rematch"}), "Re-match");
  assert.equal(actionLabel({action: "link"}), "Link folder");
  assert.equal(actionLabel({action: "add"}), "Add & link");
  assert.equal(actionLabel({action: "files", pairs: [{issue_id: "a"}, {reason: "x"}]}), "Match 1 file");
  assert.equal(actionLabel({action: "files", pairs: [{issue_id: "a"}, {issue_id: "b"}]}), "Match 2 files");
  assert.equal(actionLabel({action: "files", pairs: []}), "Match 0 files");
});

test("progressText", () => assert.equal(progressText(108, 12, 1560), "12 of 108 folders resolved · 1,560 files left"));

test("skipToEnd", () => {
  const plans = [{folder: "a"}, {folder: "b"}, {folder: "c"}];
  assert.deepEqual(skipToEnd(plans, "a").map((p) => p.folder), ["b", "c", "a"]);
  assert.deepEqual(plans.map((p) => p.folder), ["a", "b", "c"]);  // the input is untouched
  assert.deepEqual(skipToEnd(plans, "zz").map((p) => p.folder), ["a", "b", "c"]);
});

test("previewRows puts problems first and counts the rest", () => {
  const pairs = [...Array(10)].map((_, i) => ({path: "q:\\F\\x " + i + ".cbz", issue_id: "i" + i}));
  pairs[9] = {path: "q:\\F\\x 9.cbz", reason: "no issue number in the name"};
  pairs[5] = {path: "q:\\F\\x 5.cbz", issue_id: "i5", conflict: true};
  const {rows, more} = previewRows(pairs);
  assert.equal(rows[0].path, "q:\\F\\x 5.cbz");
  assert.equal(rows[1].reason, "no issue number in the name");
  assert.equal(rows[2].path, "q:\\F\\x 0.cbz");
  assert.equal(rows.length, 8);
  assert.equal(more, 2);
  assert.equal(previewRows(pairs.slice(0, 3)).more, 0);
});

test("keyAction ignores typing and modifiers", () => {
  assert.equal(keyAction({key: "j", target: {tagName: "DIV"}}), "next");
  assert.equal(keyAction({key: "k", target: {tagName: "DIV"}}), "prev");
  assert.equal(keyAction({key: "Enter", target: {tagName: "DIV"}}), "apply");
  assert.equal(keyAction({key: "s", target: {tagName: "DIV"}}), "skip");
  assert.equal(keyAction({key: "/", target: {tagName: "DIV"}}), "search");
  assert.equal(keyAction({key: "x", target: {tagName: "DIV"}}), null);
  assert.equal(keyAction({key: "j"}), "next");
  for (const tagName of ["INPUT", "SELECT", "TEXTAREA"]) assert.equal(keyAction({key: "j", target: {tagName}}), null);
  assert.equal(keyAction({key: "j", target: {tagName: "DIV", isContentEditable: true}}), null);
  for (const m of ["ctrlKey", "metaKey", "altKey"]) assert.equal(keyAction({key: "Enter", [m]: true, target: {tagName: "DIV"}}), null);
});

test("filesMatched counts only this card's change", () => {
  assert.equal(filesMatched(12, 0, 0), 12);
  assert.equal(filesMatched(12, 2, 1), 9);
  assert.equal(filesMatched(3, 3, 0), 0);
  assert.equal(filesMatched(2, 0, 5), 0);
});

test("numberRange runs lowest to highest", () => {
  assert.equal(numberRange([{number: "10"}, {number: "1"}, {number: "157"}, {number: "2"}]), "#1–#157");
  assert.equal(numberRange([{number: "5"}, {number: null}]), "#5");
  assert.equal(numberRange([{number: null}, {}, {number: "x"}]), "");
  assert.equal(numberRange([{number: "0.5"}, {number: "3"}]), "#0.5–#3");
});

test("yearClash only when both years are known and differ", () => {
  assert.deepEqual(yearClash({year: 1990, suggestion: {year: 1992}}), {folder: 1990, series: 1992});
  assert.deepEqual(yearClash({year: "1990", suggestion: {year: "1992"}}), {folder: 1990, series: 1992});
  assert.equal(yearClash({year: 2015, suggestion: {year: "2015"}}), null);
  assert.equal(yearClash({year: null, suggestion: {year: 1992}}), null);
  assert.equal(yearClash({year: 1990, suggestion: {year: null}}), null);
  assert.equal(yearClash({year: 1990, suggestion: null}), null);
});

test("keyAction: a held Enter applies once", () => {
  assert.equal(keyAction({key: "Enter", repeat: false, target: {tagName: "DIV"}}), "apply");
  assert.equal(keyAction({key: "Enter", repeat: true, target: {tagName: "DIV"}}), null);
  assert.equal(keyAction({key: "j", repeat: true, target: {tagName: "DIV"}}), "next");
});

test("volumeYearClash compares the folder's year with the volume's start", () => {
  assert.deepEqual(volumeYearClash({year: "1990"}, {start_year: "1992"}), {folder: 1990, volume: 1992});
  assert.equal(volumeYearClash({year: "1990"}, {start_year: "1990"}), null);
  assert.equal(volumeYearClash({year: null}, {start_year: "1992"}), null);
  assert.equal(volumeYearClash({year: "1990"}, {start_year: null}), null);
  assert.equal(volumeYearClash({year: "1990"}, null), null);
});

test("the drop folder's line on the Import page", () => {
  assert.equal(dropSummary({folder: "", ready: false, waiting: []}), null);  // none set: no panel
  assert.equal(dropSummary({folder: "D:\\Drop", ready: false, waiting: []}), "The drop folder D:\\Drop isn't there. Check it in Settings › Library.");
  assert.equal(dropSummary({folder: "D:\\Drop", ready: true, waiting: []}), "Nothing waiting in D:\\Drop. Comics put there are filed by themselves.");
  assert.equal(dropSummary({folder: "D:\\Drop", ready: true, waiting: [{}]}), "1 file in D:\\Drop couldn't be filed by itself. Match it by hand, or fix its name.");
  assert.equal(dropSummary({folder: "D:\\Drop", ready: true, waiting: [{}, {}]}), "2 files in D:\\Drop couldn't be filed by themselves. Match them by hand, or fix their names.");
});

test("the series a reason says is missing, for its Add series button", () => {
  assert.equal(missingSeries("no series called Warhammer 40,000 - Sisters of Battle"), "Warhammer 40,000 - Sisters of Battle");
  assert.equal(missingSeries("no series called Saga started by 2012"), "Saga");
  assert.equal(missingSeries("no #9 in this series"), null);
  assert.equal(missingSeries(undefined), null);
});

test("the drop folder's files by what they need", () => {
  const f = (name, kind) => ({name, kind});
  const got = dropGroups([f("a", "unmatched"), f("b", "damaged"), f("c", "duplicate"), f("d", "mismatch"), f("e", "problem"), f("g")]);
  assert.deepEqual(got.map(g => [g.title, g.files.map(x => x.name).join("")]),
    [["Needs you", "adeg"], ["Duplicates", "c"], ["Damaged", "b"]]);
  assert.deepEqual(dropGroups([f("b", "damaged")]).map(g => g.title), ["Damaged"]);
  assert.deepEqual(dropGroups([]), []);
});
