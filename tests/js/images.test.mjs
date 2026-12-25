import {test} from "node:test";
import assert from "node:assert/strict";
import {pictureUrl} from "../../static/js/images.js";

test("ComicVine pictures come from the local cache", () => {
  const cv = "https://comicvine.gamespot.com/a/uploads/scale_small/6/67663/123-abc.jpg";
  assert.equal(pictureUrl(cv), "/api/cv-image?url=" + encodeURIComponent(cv));
  const old = "http://static.comicvine.com/uploads/square_avatar/1/2/x.png";
  assert.equal(pictureUrl(old), "/api/cv-image?url=" + encodeURIComponent(old));
  assert.equal(pictureUrl("https://comicvine1.cbsistatic.com/uploads/original/1/2/x.jpg").slice(0, 19), "/api/cv-image?url=h");
});

test("other https pictures load as they are, anything else not at all", () => {
  assert.equal(pictureUrl("https://static.metron.cloud/media/issue/x.jpg"), "https://static.metron.cloud/media/issue/x.jpg");
  assert.equal(pictureUrl("http://example.com/x.jpg"), null);
  assert.equal(pictureUrl("javascript:alert(1)"), null);
  assert.equal(pictureUrl(""), null);
  assert.equal(pictureUrl(null), null);
});
