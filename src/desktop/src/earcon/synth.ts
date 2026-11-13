// Web Audio synthesis of the five Earcons (Req 9.2 to 9.8). The audio context is injected.

import type { EarconCue } from "./index";

export type EarconWave = "sine" | "triangle";

/** One tone: frequencies sound simultaneously from `startMs` for `durationMs`. */
export interface EarconSegment {
  freqs: readonly number[];
  wave: EarconWave;
  startMs: number;
  durationMs: number;
  /** Peak amplitude per oscillator, 0..1. */
  amplitude: number;
}

export interface EarconSpec {
  segments: readonly EarconSegment[];
  totalMs: number;
}

const PEAK = 0.3;

export const EARCON_SPECS: Readonly<Record<EarconCue, EarconSpec>> = {
  CHIME_VERIFIED: {
    totalMs: 160,
    segments: [{ freqs: [523, 659], wave: "sine", startMs: 0, durationMs: 160, amplitude: PEAK / 2 }],
  },
  TONE_INFERRED: {
    totalMs: 220,
    segments: [{ freqs: [330], wave: "triangle", startMs: 0, durationMs: 220, amplitude: PEAK }],
  },
  TONE_SPECULATIVE: {
    totalMs: 120,
    segments: [{ freqs: [330], wave: "triangle", startMs: 0, durationMs: 120, amplitude: PEAK / 2 }],
  },
  ALERT_CONFLICT: {
    totalMs: 300,
    segments: [
      { freqs: [440, 622], wave: "sine", startMs: 0, durationMs: 120, amplitude: PEAK / 2 },
      { freqs: [440, 622], wave: "sine", startMs: 180, durationMs: 120, amplitude: PEAK / 2 },
    ],
  },
  PROMPT_HITL: {
    totalMs: 280,
    segments: [
      { freqs: [523], wave: "sine", startMs: 0, durationMs: 280 / 3, amplitude: PEAK },
      { freqs: [659], wave: "sine", startMs: 280 / 3, durationMs: 280 / 3, amplitude: PEAK },
      { freqs: [784], wave: "sine", startMs: 560 / 3, durationMs: 280 / 3, amplitude: PEAK },
    ],
  },
  AGENT_DONE: {
    totalMs: 180,
    segments: [
      { freqs: [784], wave: "sine", startMs: 0, durationMs: 90, amplitude: PEAK },
      { freqs: [523], wave: "sine", startMs: 90, durationMs: 90, amplitude: PEAK },
    ],
  },
  AGENT_FAILED: {
    totalMs: 380,
    segments: [
      { freqs: [220], wave: "triangle", startMs: 0, durationMs: 150, amplitude: PEAK },
      { freqs: [220], wave: "triangle", startMs: 230, durationMs: 150, amplitude: PEAK },
    ],
  },
};

export interface AudioParamLike {
  value: number;
}

export interface AudioNodeLike {
  connect(destination: unknown): unknown;
  disconnect(): void;
}

export interface OscillatorLike extends AudioNodeLike {
  type: EarconWave;
  frequency: AudioParamLike;
  onended: (() => void) | null;
  start(when: number): void;
  stop(when: number): void;
}

export interface GainLike extends AudioNodeLike {
  gain: AudioParamLike;
}

/** The subset of AudioContext the synthesiser uses. */
export interface AudioContextLike {
  readonly currentTime: number;
  readonly destination: unknown;
  createOscillator(): OscillatorLike;
  createGain(): GainLike;
}

export interface EarconPlayback {
  stop(): void;
}

/**
 * Schedules `cue` to start at the context's current time, so the first sample is
 * written immediately. `onEnded` fires once, after the last oscillator ends or on stop().
 */
export function playEarcon(ctx: AudioContextLike, cue: EarconCue, onEnded?: () => void): EarconPlayback {
  const spec = EARCON_SPECS[cue];
  const t0 = ctx.currentTime;
  const oscillators: OscillatorLike[] = [];
  const nodes: AudioNodeLike[] = [];
  let remaining = 0;
  let finished = false;
  const finish = (): void => {
    if (finished) return;
    finished = true;
    for (const n of nodes) n.disconnect();
    onEnded?.();
  };
  for (const seg of spec.segments) {
    const start = t0 + seg.startMs / 1000;
    const end = start + seg.durationMs / 1000;
    for (const freq of seg.freqs) {
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.type = seg.wave;
      osc.frequency.value = freq;
      gain.gain.value = seg.amplitude;
      osc.connect(gain);
      gain.connect(ctx.destination);
      remaining += 1;
      osc.onended = () => {
        remaining -= 1;
        if (remaining === 0) finish();
      };
      osc.start(start);
      osc.stop(end);
      oscillators.push(osc);
      nodes.push(osc, gain);
    }
  }
  return {
    stop() {
      if (finished) return;
      for (const osc of oscillators) {
        osc.onended = null;
        osc.stop(ctx.currentTime);
      }
      finish();
    },
  };
}
