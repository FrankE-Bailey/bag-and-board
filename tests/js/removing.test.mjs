import {test} from "node:test";
import assert from "node:assert/strict";
import {filesLine, keptLine, doneText} from "../../static/js/removing.js";
import {entryText, opLabel} from "../../static/js/filing.js";

test("filesLine", () => {
  assert.equal(filesLine({files: 0, bytes: 0}), null);
  assert.equal(filesLine({files: 1, bytes: 2048}), "Also send its 1 file (2 KB) to the Recycle Bin");
  assert.equal(filesLine({files: 42, bytes: 3.1 * 2 ** 30}), "Also send its 42 files (3.1 GB) to the Recycle Bin");
});

test("keptLine", () => {
  assert.equal(keptLine({kept: []}), null);
  assert.equal(keptLine({kept: ["a"]}), "1 other file in its folder isn't this series' and stays");
  assert.equal(keptLine({kept: ["a", "b"]}), "2 other files in its folder aren't this series' and stay");
});

test("doneText", () => {
  assert.equal(doneText({removed: true, recycled: 3, problems: []}, true),
               "Removed. 3 files sent to the Recycle Bin. Filing history has the record.");
  assert.equal(doneText({removed: true, recycled: 0, problems: []}, false),
               "Removed. Its files stay in the library and now show as unmatched.");
  assert.equal(doneText({removed: false, recycled: 1, problems: ["Couldn't send x: in use", "The series is still here"]}, true),
               "Couldn't send x: in use. The series is still here");
});

test("Filing history words for a removal", () => {
  assert.equal(opLabel("remove"), "removed series");
  assert.equal(entryText({op: "remove", src: JSON.stringify({comic_id: "7", label: "Saga (2012)"})}), "Saga (2012) (ComicVine 7)");
});
