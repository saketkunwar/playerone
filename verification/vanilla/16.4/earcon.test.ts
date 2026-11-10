import fc from "fast-check";
import { describe, expect, it } from "vitest";
import { createEarconEngine } from "@desktop/earcon";
import type { EarconCue, EarconOptions } from "@desktop/earcon";

function setup(extra: Partial<EarconOptions> = {}) {
  const log: string[] = [];
  const engine = createEarconEngine({
    play: (m, c) => log.push(`play:${m}:${c}`),
    stop: (m) => log.push(`stop:${m}`),
    ...extra,
  });
  return { engine, log };
}
const CUES: EarconCue[] = ["CHIME_VERIFIED", "TONE_INFERRED", "TONE_SPECULATIVE", "ALERT_CONFLICT", "PROMPT_HITL"];

describe("Req 9.10 dedupe on (message_id, cue)", () => {
  it("plays the first cue", () => {
    const { engine, log } = setup();
    engine.onCue("m1", "TONE_INFERRED");
    expect(log).toEqual(["play:m1:TONE_INFERRED"]);
  });
  it("discards an identical later cue", () => {
    const { engine, log } = setup();
    engine.onCue("m1", "TONE_INFERRED");
    engine.onCue("m1", "TONE_INFERRED");
    expect(log).toEqual(["play:m1:TONE_INFERRED"]);
  });
  it("discards an identical cue even after the first one ended", () => {
    const { engine, log } = setup();
    engine.onCue("m1", "TONE_INFERRED");
    engine.markEnded("m1");
    engine.onCue("m1", "TONE_INFERRED");
    expect(log).toEqual(["play:m1:TONE_INFERRED"]);
  });
  it("stops a still-playing earlier cue, then plays the different later cue", () => {
    const { engine, log } = setup();
    engine.onCue("m1", "TONE_SPECULATIVE");
    engine.onCue("m1", "CHIME_VERIFIED");
    expect(log).toEqual(["play:m1:TONE_SPECULATIVE", "stop:m1", "play:m1:CHIME_VERIFIED"]);
  });
  it("does not stop an earlier cue that has already ended", () => {
    const { engine, log } = setup();
    engine.onCue("m1", "TONE_SPECULATIVE");
    engine.markEnded("m1");
    engine.onCue("m1", "CHIME_VERIFIED");
    expect(log).toEqual(["play:m1:TONE_SPECULATIVE", "play:m1:CHIME_VERIFIED"]);
  });
  it("tracks message ids independently", () => {
    const { engine, log } = setup();
    engine.onCue("m1", "TONE_INFERRED");
    engine.onCue("m2", "TONE_INFERRED");
    expect(log).toEqual(["play:m1:TONE_INFERRED", "play:m2:TONE_INFERRED"]);
  });
  it("A, B, A on one message plays all three (compares to the last cue only)", () => {
    const { engine, log } = setup();
    engine.onCue("m", "TONE_INFERRED");
    engine.onCue("m", "CHIME_VERIFIED");
    engine.onCue("m", "TONE_INFERRED");
    expect(log.filter((l) => l.startsWith("play"))).toHaveLength(3);
  });
  it("markEnded for an unknown message is harmless", () => {
    const { engine, log } = setup();
    engine.markEnded("nope");
    expect(log).toEqual([]);
  });
  it("property: plays exactly when cue differs from last played for that message; stop precedes play", () => {
    const ev = fc.array(fc.tuple(fc.constantFrom("a", "b", "c"), fc.constantFrom(...CUES)), { maxLength: 40 });
    fc.assert(fc.property(ev, (events) => {
      const { engine, log } = setup();
      const last = new Map<string, EarconCue>();
      const expected: string[] = [];
      for (const [m, c] of events) {
        engine.onCue(m, c);
        if (last.get(m) !== c) {
          if (last.has(m)) expected.push(`stop:${m}`);
          expected.push(`play:${m}:${c}`);
          last.set(m, c);
        }
      }
      expect(log).toEqual(expected);
    }), { numRuns: 200 });
  });
  it("property: repeating any event immediately leaves playbacks unchanged", () => {
    const ev = fc.array(fc.tuple(fc.constantFrom("a", "b"), fc.constantFrom(...CUES)), { maxLength: 30 });
    fc.assert(fc.property(ev, (events) => {
      const once = setup();
      const twice = setup();
      for (const [m, c] of events) {
        once.engine.onCue(m, c);
        twice.engine.onCue(m, c);
        twice.engine.onCue(m, c);
      }
      expect(twice.log).toEqual(once.log);
    }), { numRuns: 200 });
  });
});

describe("Req 9.12 mute / volume / DND", () => {
  it.each([
    ["mute", { muteToggle: true }],
    ["volume 0", { outputVolume: 0 }],
    ["DND", { dndActive: true }],
  ] as Array<[string, Partial<EarconOptions>]>)("discards when %s", (_n, opts) => {
    const { engine, log } = setup(opts);
    engine.onCue("m", "ALERT_CONFLICT");
    expect(log).toEqual([]);
  });
  it("plays at non-zero volume", () => {
    const { engine, log } = setup({ outputVolume: 0.3, muteToggle: false, dndActive: false });
    engine.onCue("m", "ALERT_CONFLICT");
    expect(log).toEqual(["play:m:ALERT_CONFLICT"]);
  });
  it("a discarded cue is not played later when gating lifts", () => {
    const { engine, log } = setup({ muteToggle: true });
    engine.onCue("m", "ALERT_CONFLICT");
    engine.configure({ muteToggle: false });
    expect(log).toEqual([]);
  });
  it("after un-muting a new cue plays", () => {
    const { engine, log } = setup({ muteToggle: true });
    engine.onCue("m", "ALERT_CONFLICT");
    engine.configure({ muteToggle: false });
    engine.onCue("m", "ALERT_CONFLICT");
    expect(log).toEqual(["play:m:ALERT_CONFLICT"]);
  });
  it("a muted later cue does not stop the earlier playing one", () => {
    const { engine, log } = setup();
    engine.onCue("m", "TONE_INFERRED");
    engine.configure({ muteToggle: true });
    engine.onCue("m", "CHIME_VERIFIED");
    expect(log).toEqual(["play:m:TONE_INFERRED"]);
  });
});

describe("Req 9.13 Deep Audit gating", () => {
  it("discards in MODE_3_DEEP_AUDIT by default", () => {
    const { engine, log } = setup({ mode: "MODE_3_DEEP_AUDIT" });
    engine.onCue("m", "CHIME_VERIFIED");
    expect(log).toEqual([]);
  });
  it("plays in MODE_3 when Deep Audit Earcons is on", () => {
    const { engine, log } = setup({ mode: "MODE_3_DEEP_AUDIT", deepAuditEarcons: true });
    engine.onCue("m", "CHIME_VERIFIED");
    expect(log).toEqual(["play:m:CHIME_VERIFIED"]);
  });
  it.each(["MODE_1_KINETIC", "MODE_2_GLANCEABLE"])("plays in %s regardless of the setting", (mode) => {
    const { engine, log } = setup({ mode, deepAuditEarcons: false });
    engine.onCue("m", "CHIME_VERIFIED");
    expect(log).toHaveLength(1);
  });
});

describe("Req 9.14 system_error", () => {
  it("discards cue whose CSP carries a system_error", () => {
    const { engine, log } = setup();
    engine.onCue("m", "ALERT_CONFLICT", { system_error: { code: "X" } });
    expect(log).toEqual([]);
  });
  it("plays when the CSP has no system_error", () => {
    const { engine, log } = setup();
    engine.onCue("m", "ALERT_CONFLICT", {});
    expect(log).toEqual(["play:m:ALERT_CONFLICT"]);
  });
  it("a discarded system_error cue does not record dedupe state", () => {
    const { engine, log } = setup();
    engine.onCue("m", "ALERT_CONFLICT", { system_error: {} });
    engine.onCue("m", "ALERT_CONFLICT");
    expect(log).toEqual(["play:m:ALERT_CONFLICT"]);
  });
});
