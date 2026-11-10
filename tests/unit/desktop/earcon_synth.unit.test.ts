import { describe, expect, it } from "vitest";
import { createDesktopEarconEngine } from "../../../src/desktop/src/earcon/player";
import { EARCON_SPECS, playEarcon, type AudioContextLike, type GainLike, type OscillatorLike } from "../../../src/desktop/src/earcon/synth";

interface FakeOsc extends OscillatorLike {
  startAt?: number;
  stopAt?: number;
  gainNode?: GainLike;
}

function fakeCtx(time = 1) {
  const oscs: FakeOsc[] = [];
  const ctx: AudioContextLike & { time: number } = {
    time,
    get currentTime() {
      return this.time;
    },
    destination: {},
    createGain() {
      return { gain: { value: 0 }, connect: () => undefined, disconnect: () => undefined };
    },
    createOscillator() {
      const o: FakeOsc = {
        type: "sine",
        frequency: { value: 0 },
        onended: null,
        connect(dest: unknown) {
          void dest;
          return undefined;
        },
        disconnect: () => undefined,
        start(w: number) {
          o.startAt = w;
        },
        stop(w: number) {
          o.stopAt = w;
        },
      };
      oscs.push(o);
      return o;
    },
  };
  return { ctx, oscs };
}

const ms = (a: number, b: number) => Math.round((b - a) * 1000 * 1000) / 1000;

describe("earcon synthesis", () => {
  it("CHIME_VERIFIED: 523+659 Hz sine, 160 ms, starts now", () => {
    const { ctx, oscs } = fakeCtx();
    playEarcon(ctx, "CHIME_VERIFIED");
    expect(oscs.map((o) => o.frequency.value)).toEqual([523, 659]);
    for (const o of oscs) {
      expect(o.type).toBe("sine");
      expect(o.startAt).toBe(1);
      expect(ms(o.startAt ?? 0, o.stopAt ?? 0)).toBeCloseTo(160, 6);
    }
  });

  it("TONE_SPECULATIVE has half the amplitude of TONE_INFERRED", () => {
    const inf = EARCON_SPECS.TONE_INFERRED.segments[0];
    const spec = EARCON_SPECS.TONE_SPECULATIVE.segments[0];
    expect(inf?.wave).toBe("triangle");
    expect(inf?.durationMs).toBe(220);
    expect(spec?.durationMs).toBe(120);
    expect(spec?.freqs).toEqual([330]);
    expect((spec?.amplitude ?? 0) * 2).toBeCloseTo(inf?.amplitude ?? -1, 12);
  });

  it("ALERT_CONFLICT: two 120 ms pulses with a 60 ms gap, 300 ms total", () => {
    const { ctx, oscs } = fakeCtx(0);
    playEarcon(ctx, "ALERT_CONFLICT");
    expect(oscs).toHaveLength(4);
    expect(oscs.map((o) => o.frequency.value)).toEqual([440, 622, 440, 622]);
    expect(ms(0, oscs[0]?.stopAt ?? 0)).toBeCloseTo(120, 6);
    expect(ms(oscs[0]?.stopAt ?? 0, oscs[2]?.startAt ?? 0)).toBeCloseTo(60, 6);
    expect(ms(0, oscs[3]?.stopAt ?? 0)).toBeCloseTo(300, 6);
  });

  it("PROMPT_HITL: three tones in sequence, 280 ms total", () => {
    const { ctx, oscs } = fakeCtx(0);
    playEarcon(ctx, "PROMPT_HITL");
    expect(oscs.map((o) => o.frequency.value)).toEqual([523, 659, 784]);
    expect(ms(0, oscs[2]?.stopAt ?? 0)).toBeCloseTo(280, 6);
    expect(ms(oscs[0]?.startAt ?? 0, oscs[0]?.stopAt ?? 0)).toBeCloseTo(93.333, 2);
    expect(oscs[1]?.startAt).toBe(oscs[0]?.stopAt);
  });

  it("every spec total is within 1 ms of the required duration", () => {
    const want = { CHIME_VERIFIED: 160, TONE_INFERRED: 220, TONE_SPECULATIVE: 120, ALERT_CONFLICT: 300, PROMPT_HITL: 280 };
    for (const [cue, d] of Object.entries(want)) {
      const s = EARCON_SPECS[cue as keyof typeof want];
      const end = Math.max(...s.segments.map((g) => g.startMs + g.durationMs));
      expect(Math.abs(end - d)).toBeLessThanOrEqual(1);
    }
  });
});

describe("desktop earcon engine", () => {
  it("plays once per (message, cue) and stops the earlier cue", () => {
    const { ctx, oscs } = fakeCtx();
    const e = createDesktopEarconEngine({ ctx });
    e.onCue("m", "TONE_SPECULATIVE");
    e.onCue("m", "TONE_SPECULATIVE");
    expect(oscs).toHaveLength(1);
    e.onCue("m", "CHIME_VERIFIED");
    expect(oscs).toHaveLength(3);
    expect(oscs[0]?.stopAt).toBe(ctx.currentTime);
  });

  it("discards on mute, zero volume, DND, system_error and Deep Audit default", () => {
    const { ctx, oscs } = fakeCtx();
    const e = createDesktopEarconEngine({ ctx, settings: { muteToggle: true } });
    e.onCue("a", "CHIME_VERIFIED");
    e.configure({ muteToggle: false, outputVolume: 0 });
    e.onCue("b", "CHIME_VERIFIED");
    e.configure({ outputVolume: 1, dndActive: true });
    e.onCue("c", "CHIME_VERIFIED");
    e.configure({ dndActive: false });
    e.onCue("d", "CHIME_VERIFIED", { system_error: { code: "X" } });
    e.configure({ mode: "MODE_3_DEEP_AUDIT" });
    e.onCue("e", "CHIME_VERIFIED");
    expect(oscs).toHaveLength(0);
    e.configure({ deepAuditEarcons: true });
    e.onCue("f", "CHIME_VERIFIED");
    expect(oscs).toHaveLength(2);
  });
});
