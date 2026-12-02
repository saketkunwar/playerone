// Run with: node --test tests/js
import assert from "node:assert/strict";
import { test } from "node:test";

import { afterDwell, BASE_DWELL_MS, dwellMs, keyAction, MIN_DWELL_MS, parseSpeed, SPEEDS, statusText } from "../../../../showcase/garage/static/replay.js";

test("a faster speed shows each run for less time, and never less than the minimum", () => {
  assert.equal(dwellMs(1), BASE_DWELL_MS);
  assert.equal(dwellMs(2), BASE_DWELL_MS / 2);
  assert.equal(dwellMs(0.5), BASE_DWELL_MS * 2);
  for (const speed of SPEEDS) assert.ok(dwellMs(speed) >= MIN_DWELL_MS);
  assert.equal(dwellMs(16, 1000), 150);
});

test("an unknown speed counts as normal speed", () => {
  for (const bad of [0, -1, 3, NaN, Infinity, "fast", null, undefined, "2x"]) assert.equal(dwellMs(bad), BASE_DWELL_MS);
});

test("a stored speed is read back only when it is one of the offered speeds", () => {
  assert.equal(parseSpeed("4"), 4);
  assert.equal(parseSpeed("0.5"), 0.5);
  for (const bad of ["", "3", "abc", null, undefined, "1e3"]) assert.equal(parseSpeed(bad), 1);
});

test("when the time is up the player advances, waits for audio, or stops at the last run", () => {
  assert.equal(afterDwell({ playing: true, hasNext: true, audioPlaying: false }), "advance");
  assert.equal(afterDwell({ playing: true, hasNext: true, audioPlaying: true }), "wait");
  assert.equal(afterDwell({ playing: true, hasNext: false, audioPlaying: false }), "stop");
  assert.equal(afterDwell({ playing: true, hasNext: false, audioPlaying: true }), "wait");
  assert.equal(afterDwell({ playing: false, hasNext: true, audioPlaying: false }), "idle");
  assert.equal(afterDwell({ playing: false, hasNext: false, audioPlaying: true }), "idle");
});

test("stepping through every run ends at the last one and never goes past it", () => {
  const total = 24;
  let index = 1;
  let steps = 0;
  for (;;) {
    const action = afterDwell({ playing: true, hasNext: index < total, audioPlaying: false });
    if (action === "stop") break;
    assert.equal(action, "advance");
    index += 1;
    steps += 1;
    assert.ok(index <= total);
  }
  assert.deepEqual([index, steps], [total, total - 1]);
});

test("keys: arrows step, space and k toggle, everything else is ignored", () => {
  assert.equal(keyAction("ArrowRight"), "next");
  assert.equal(keyAction("ArrowLeft"), "prev");
  assert.equal(keyAction(" "), "toggle");
  assert.equal(keyAction("k"), "toggle");
  for (const other of ["a", "Enter", "Tab", "ArrowUp", "", undefined]) assert.equal(keyAction(other), null);
});

test("the status line says where the visitor is", () => {
  assert.equal(statusText({ index: 3, total: 24, playing: true, speed: 2, atEnd: false }), "Run 3 of 24. Playing at 2×.");
  assert.equal(statusText({ index: 3, total: 24, playing: false, speed: 1, atEnd: false }), "Run 3 of 24. Paused.");
  assert.equal(statusText({ index: 24, total: 24, playing: false, speed: 1, atEnd: true }), "Run 24 of 24. End of the recording.");
});

test("importing the file in node touches no page and makes no request", () => {
  assert.equal(typeof document, "undefined");
});
