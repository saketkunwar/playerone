import { describe, expect, it } from "vitest";
import { parseInspect } from "../../../src/desktop/src/projects";

describe("parseInspect", () => {
  it("maps the inspect JSON", () => {
    const r = parseInspect({
      verdict: "NOT READY",
      reasons: ["x"],
      specs: { s: { done: 2, open: 1, optional: 0, sections: [{ name: "W", on_hold: true, done: 2, open: 1, optional_open: 0 }], malformed: [{ file: "f", line: 3, reason: "bad" }] } },
      gate: { present: true, by_status: { PASSED: 2 } },
      tier_registry: { present: true, stale: true },
    });
    expect(r.verdict).toBe("NOT READY");
    expect(r.specs[0]?.sections[0]?.on_hold).toBe(true);
    expect(r.specs[0]?.malformed[0]?.line).toBe(3);
    expect(r.gate).toEqual({ PASSED: 2 });
    expect(r.registry).toBe("stale");
  });
  it("tolerates garbage", () => {
    const r = parseInspect(null);
    expect(r.verdict).toBe("UNKNOWN");
    expect(r.specs).toEqual([]);
    expect(r.registry).toBe("absent");
  });
});
