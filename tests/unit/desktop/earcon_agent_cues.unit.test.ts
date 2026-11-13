import { describe, expect, it } from "vitest";
import { agentTurnDedupeKey, createEarconEngine, type EarconCue } from "../../../src/desktop/src/earcon/index";
import { EARCON_SPECS } from "../../../src/desktop/src/earcon/synth";

const end = (cue: EarconCue) => Math.max(...EARCON_SPECS[cue].segments.map((g) => g.startMs + g.durationMs));

describe("agent earcons (Req 15.6, design A15)", () => {
  it("AGENT_DONE: 784 Hz then 523 Hz sine, 90 ms each, 180 ms total", () => {
    const s = EARCON_SPECS.AGENT_DONE.segments;
    expect(s.map((g) => g.freqs)).toEqual([[784], [523]]);
    expect(s.every((g) => g.wave === "sine" && g.durationMs === 90)).toBe(true);
    expect(s[1]?.startMs).toBe(90);
    expect(end("AGENT_DONE")).toBe(180);
  });

  it("AGENT_FAILED: two 150 ms 220 Hz triangle pulses, 80 ms gap, 380 ms total", () => {
    const s = EARCON_SPECS.AGENT_FAILED.segments;
    expect(s.map((g) => g.freqs)).toEqual([[220], [220]]);
    expect(s.every((g) => g.wave === "triangle" && g.durationMs === 150)).toBe(true);
    expect((s[1]?.startMs ?? 0) - 150).toBe(80);
    expect(end("AGENT_FAILED")).toBe(380);
  });

  it("dedupes on (agent_session_id:turn_index, cue)", () => {
    const log: string[] = [];
    const e = createEarconEngine({ play: (k, c) => log.push(`${k}:${c}`), stop: () => undefined });
    const k = agentTurnDedupeKey("s1", 2);
    expect(k).toBe("s1:2");
    e.onCue(k, "AGENT_DONE");
    e.onCue(k, "AGENT_DONE");
    e.markEnded(k);
    e.onCue(agentTurnDedupeKey("s1", 3), "AGENT_DONE");
    expect(log).toEqual(["s1:2:AGENT_DONE", "s1:3:AGENT_DONE"]);
  });
});
