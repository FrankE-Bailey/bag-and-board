import test from "node:test";
import assert from "node:assert/strict";
import {keepTrying} from "../../static/js/keep-trying.js";

const down = () => new TypeError("Failed to fetch");
const answered = (status) => Object.assign(new Error("HTTP " + status), {status});
// each entry is one try: an error to throw or an answer to give
function tries(...steps) { let n = 0; const get = async () => { const s = steps[n++]; if (s instanceof Error) throw s; return s; }; return {get, count: () => n}; }

test("asks again until the app answers, saying what's wrong meanwhile", async () => {
  const t = tries(down(), answered(500), {lists: []}), said = [];
  const got = await keepTrying(t.get, {said: (text) => said.push(text), wait: async () => {}});
  assert.deepEqual(got, {lists: []});
  assert.deepEqual(said, ["Failed to fetch. Trying again…", "HTTP 500. Trying again…"]);
});

test("a plain no isn't asked again", async () => {
  const t = tries(answered(404), {never: true}), said = [];
  assert.equal(await keepTrying(t.get, {said: (text) => said.push(text), wait: async () => {}}), null);
  assert.deepEqual([t.count(), said], [1, ["HTTP 404"]]);
});

test("stops, saying nothing, once the page has been left", async () => {
  let gone = false;
  const t = tries(down(), {late: true}), said = [];
  const got = await keepTrying(t.get, {said: (text) => said.push(text), gone: () => gone, wait: async () => { gone = true; }});
  assert.deepEqual([got, t.count(), said.length], [null, 1, 1]);
});

test("an answer that comes after the page was left is dropped", async () => {
  let gone = false;
  assert.equal(await keepTrying(async () => { gone = true; return {late: true}; }, {said: () => assert.fail("said"), gone: () => gone}), null);
});
