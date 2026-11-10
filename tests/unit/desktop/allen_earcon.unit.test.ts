import { describe, expect, it } from "vitest";
import { compose, composeRelation } from "../../../src/desktop/src/allen";
import { createEarconEngine } from "../../../src/desktop/src/earcon";

describe("allen composition", () => {
  it("matches known table entries", () => {
    expect(composeRelation("<", "<")).toEqual(["<"]);
    expect(composeRelation("m", "m")).toEqual(["<"]);
    expect(composeRelation("<", ">")).toHaveLength(13);
    expect(compose(["="], ["d"])).toEqual(["d"]);
  });
});

describe("earcon engine", () => {
  it("skips system errors and mute, stops predecessor on change", () => {
    const log: string[] = [];
    const e = createEarconEngine({ play: (m, c) => log.push(`play ${m} ${c}`), stop: (m) => log.push(`stop ${m}`) });
    e.onCue("a", "TONE_INFERRED", { system_error: {} });
    e.onCue("a", "TONE_INFERRED");
    e.onCue("a", "TONE_INFERRED");
    e.onCue("a", "CHIME_VERIFIED");
    e.markEnded("a");
    e.onCue("a", "ALERT_CONFLICT");
    expect(log).toEqual([
      "play a TONE_INFERRED",
      "stop a",
      "play a CHIME_VERIFIED",
      "play a ALERT_CONFLICT",
    ]);
  });
});
