// Wires the gating engine (index.ts) to the Web Audio synthesiser.

import { createEarconEngine, type EarconEngine } from "./index";
import { DEFAULT_EARCON_SETTINGS, type EarconSettings } from "./settings";
import { playEarcon, type AudioContextLike, type EarconPlayback } from "./synth";

export interface DesktopEarconOptions {
  ctx: AudioContextLike;
  settings?: Partial<EarconSettings>;
  mode?: string;
}

export function createDesktopEarconEngine(opts: DesktopEarconOptions): EarconEngine {
  const active = new Map<string, EarconPlayback>();
  // `engine` is initialised before any playback callback can run.
  const engine: EarconEngine = createEarconEngine({
    ...DEFAULT_EARCON_SETTINGS,
    ...opts.settings,
    ...(opts.mode === undefined ? {} : { mode: opts.mode }),
    play(messageId, cue) {
      const pb = playEarcon(opts.ctx, cue, () => {
        if (active.get(messageId) === pb) active.delete(messageId);
        engine.markEnded(messageId);
      });
      active.set(messageId, pb);
    },
    stop(messageId) {
      const pb = active.get(messageId);
      active.delete(messageId);
      pb?.stop();
    },
  });
  return engine;
}
