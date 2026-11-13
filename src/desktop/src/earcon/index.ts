// Earcon_Engine cue gating and deduplication on (message_id, cue) (Req 1.5, 9.10, 9.12-9.14).

export type EarconCue =
  | "CHIME_VERIFIED"
  | "TONE_INFERRED"
  | "TONE_SPECULATIVE"
  | "ALERT_CONFLICT"
  | "PROMPT_HITL"
  | "AGENT_DONE"
  | "AGENT_FAILED";

/** Deduplication key for agent cues, used in place of `message_id` (Req 15.6, design A15). */
export function agentTurnDedupeKey(agentSessionId: string, turnIndex: number): string {
  return `${agentSessionId}:${turnIndex}`;
}

export interface EarconOptions {
  /** Starts playback of `cue` for `messageId`. */
  play: (messageId: string, cue: EarconCue) => void;
  /** Stops the cue still playing for `messageId`. */
  stop: (messageId: string) => void;
  muteToggle?: boolean;
  outputVolume?: number;
  dndActive?: boolean;
  mode?: string;
  deepAuditEarcons?: boolean;
}

export interface EarconCsp {
  system_error?: unknown;
}

export interface EarconEngine {
  onCue(messageId: string, cue: EarconCue, csp?: EarconCsp): void;
  /** Call when the cue for `messageId` finishes, so a later cue need not stop it. */
  markEnded(messageId: string): void;
  configure(update: Partial<Omit<EarconOptions, "play" | "stop">>): void;
}

export function createEarconEngine(options: EarconOptions): EarconEngine {
  const settings = { ...options };
  const lastCue = new Map<string, EarconCue>();
  const playing = new Set<string>();
  return {
    onCue(messageId, cue, csp) {
      if (csp?.system_error) return;
      if (settings.muteToggle === true || settings.outputVolume === 0 || settings.dndActive === true) return;
      if (settings.mode === "MODE_3_DEEP_AUDIT" && settings.deepAuditEarcons !== true) return;
      const prev = lastCue.get(messageId);
      if (prev === cue) return;
      if (prev !== undefined && playing.has(messageId)) settings.stop(messageId);
      settings.play(messageId, cue);
      lastCue.set(messageId, cue);
      playing.add(messageId);
    },
    markEnded(messageId) {
      playing.delete(messageId);
    },
    configure(update) {
      Object.assign(settings, update);
    },
  };
}
