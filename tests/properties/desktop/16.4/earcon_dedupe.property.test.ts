import { describe, it, expect } from "vitest";
import * as fc from "fast-check";
import { checkProperty } from "./_telemetry";
import * as earcon from "../../../../src/desktop/src/earcon";

type Cue = "CHIME_VERIFIED" | "TONE_INFERRED" | "TONE_SPECULATIVE" | "ALERT_CONFLICT" | "PROMPT_HITL";
type Event = { message_id: string; cue: Cue };
type Playback = { kind: "play" | "stop"; message_id: string; cue?: Cue };

const cues: Cue[] = [
  "CHIME_VERIFIED",
  "TONE_INFERRED",
  "TONE_SPECULATIVE",
  "ALERT_CONFLICT",
  "PROMPT_HITL",
];

const eventArb: fc.Arbitrary<Event> = fc.record({
  message_id: fc.constantFrom("message-a", "message-b", "message-c"),
  cue: fc.constantFrom(...cues),
});

function runWithInjectedPlayer(events: Event[]): Playback[] {
  const log: Playback[] = [];
  let activeMessageId = "";
  const play = (...args: unknown[]): void => {
    const cue = (args.length >= 2 ? args[1] : args[0]) as Cue;
    log.push({ kind: "play", message_id: activeMessageId, cue });
  };
  const stop = (): void => log.push({ kind: "stop", message_id: activeMessageId });
  const mod = earcon as Record<string, unknown>;
  const player = { play, stop };
  const options = {
    player,
    play,
    stop,
    playCue: play,
    stopCue: stop,
    muteToggle: false,
    muted: false,
    outputVolume: 1,
    volume: 1,
    dndActive: false,
    mode: "MODE_2_GLANCEABLE",
    deepAuditEarcons: true,
  };

  let receiver: (message_id: string, cue: Cue, csp?: unknown) => unknown;
  if (typeof mod.createEarconEngine === "function") {
    const instance = (mod.createEarconEngine as (options: unknown) => unknown)(options);
    const target = instance as Record<string, unknown>;
    const method = target.onCue ?? target.handleCue ?? target.receive;
    if (typeof method !== "function") throw new Error("createEarconEngine has no cue receiver");
    receiver = (message_id, cue) => (method as (id: string, c: Cue, csp?: unknown) => unknown).call(instance, message_id, cue, {});
  } else if (typeof mod.EarconEngine === "function") {
    const Constructor = mod.EarconEngine as new (...args: unknown[]) => unknown;
    let instance: unknown;
    try {
      instance = new Constructor(options);
    } catch {
      try {
        instance = new Constructor(play, stop);
      } catch {
        instance = new Constructor();
      }
    }
    const target = instance as Record<string, unknown>;
    // The injected callbacks are deliberately installed after construction as a fallback for
    // engines whose constructor accepts an AudioContext but exposes a small playback seam.
    target.play = play;
    target.stop = stop;
    target.playCue = play;
    target.stopCue = stop;
    const method = target.onCue ?? target.handleCue ?? target.receive;
    if (typeof method !== "function") throw new Error("EarconEngine has no cue receiver");
    receiver = (message_id, cue) => (method as (id: string, c: Cue, csp?: unknown) => unknown).call(instance, message_id, cue, {});
  } else if (typeof mod.onCue === "function") {
    receiver = (message_id, cue) => (mod.onCue as (id: string, c: Cue, csp?: unknown) => unknown)(message_id, cue, {});
  } else {
    throw new Error("No Earcon_Engine cue receiver was exported");
  }

  for (const event of events) {
    activeMessageId = event.message_id;
    receiver(event.message_id, event.cue);
  }
  return log;
}

function expectedPlayback(events: Event[]): Playback[] {
  const last = new Map<string, Cue>();
  const playing = new Map<string, Cue>();
  const result: Playback[] = [];
  for (const event of events) {
    if (last.get(event.message_id) === event.cue) continue;
    const previous = playing.get(event.message_id);
    if (previous !== undefined) result.push({ kind: "stop", message_id: event.message_id });
    result.push({ kind: "play", message_id: event.message_id, cue: event.cue });
    last.set(event.message_id, event.cue);
    playing.set(event.message_id, event.cue);
  }
  return result;
}

// Feature: capme-engine, Property 50: Earcon deduplication on (message_id, cue)
// Validates: Requirements 1.5, 9.10
// Oracle: METAMORPHIC/IDEMPOTENT
// Classifier: none
// Property 50

describe("task 16.4 Earcon_Engine", () => {
  it("plays only cue changes per message and stops the still-playing predecessor first", () => {
    checkProperty(
      "16.4.property.50",
      fc.property(fc.array(eventArb, { minLength: 0, maxLength: 24 }), (events) => {
        expect(runWithInjectedPlayer(events)).toEqual(expectedPlayback(events));
      }),
    );
  });

  it("is idempotent when each cue event is delivered twice immediately", () => {
    checkProperty(
      "16.4.property.50.idempotence",
      fc.property(fc.array(eventArb, { minLength: 0, maxLength: 24 }), (events) => {
        const duplicated = events.flatMap((event) => [event, event]);
        expect(runWithInjectedPlayer(duplicated)).toEqual(runWithInjectedPlayer(events));
      }),
    );
  });
});
