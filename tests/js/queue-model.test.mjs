import test from "node:test";
import assert from "node:assert/strict";
import {canCancel, cancelLabel, cancelAsk, cancelSaid, sourcePill, placeWords} from "../../static/js/queue-model.js";

const row = (o = {}) => ({issue_id: "1", series: "Die", number: "3", state: "queued", filed: false, src: "dc", ...o});

test("only a download still on its way can be cancelled", () => {
  assert.equal(canCancel(row()), true);
  assert.equal(canCancel(row({state: "downloading"})), true);
  for (const o of [{state: "finished"}, {filed: true}, {state: "failed"}, {state: "failed", held: true}, {held: true}])
    assert.equal(canCancel(row(o)), false);
});

test("the pill naming where it comes from, as in search results", () => {
  assert.deepEqual(sourcePill(row({src: "soulseek", source: "Soulseek"})), {cls: "badge src-soulseek", text: "Soulseek"});
  assert.deepEqual(sourcePill(row({source: undefined})), {cls: "badge src-dc", text: "dc"});
  assert.equal(sourcePill(row({src: null, source: "GetComics"})).text, "GetComics");  // a pack found after a restart
  assert.equal(sourcePill(row({src: undefined})), null);  // found in the staging folder: nobody knows
});

test("says where in someone's queue it is, only while it waits", () => {
  assert.equal(placeWords(row({place: [469, "bob"]})), "number 469 in bob's queue");
  assert.equal(placeWords(row({place: [1, "bob"]})), "next in bob's queue");
  assert.equal(placeWords(row({place: [2380, "bob"]})), "number 2,380 in bob's queue");
  for (const o of [{}, {place: null}, {place: [3, "bob"], state: "downloading"}, {place: [3, "bob"], state: "failed"}])
    assert.equal(placeWords(row(o)), "");
});

test("a pack is cancelled whole, and asks first when it brings more than one", () => {
  const a = row({pack: "p1", pack_name: "Die 1-5"}), b = row({issue_id: "2", number: "4", pack: "p1", pack_name: "Die 1-5"});
  assert.equal(cancelLabel(row()), "Cancel");
  assert.equal(cancelLabel(a), "Cancel pack");
  assert.equal(cancelAsk(row(), [row(), a, b]), "");
  assert.equal(cancelAsk(a, [a]), "");
  assert.equal(cancelAsk(a, [a, b, row({issue_id: "3"})]), "Cancel the pack Die 1-5? All 2 comics it was bringing leave the queue.");
});

test("says what happens to the comic afterwards", () => {
  assert.equal(cancelSaid(row()), "Cancelled Die #3. If it's still Wanted, automatic search can find it again.");
  assert.equal(cancelSaid(row({variant: "Cover B"})), "Cancelled Die #3 (variant cover).");
  assert.equal(cancelSaid(row({upgrade_from: "x.cbr"})), "Cancelled Die #3. Your copy stays as it is.");
  assert.equal(cancelSaid(row({pack: "p", pack_name: "Die 1-5"})), "Cancelled the pack Die 1-5. If its comics are still Wanted, automatic search can find them again.");
  assert.match(cancelSaid(row({src: "torrents"})), / The torrent itself stays in qBittorrent\.$/);
});
