import { describe, expect, it } from "vitest";
import { actionFor, compileView } from "../../../src/desktop/src/views/compile";
import { formatBytes, formatDuration, formatNumber, formatTime } from "../../../src/desktop/src/views/format";
import { layoutGraph } from "../../../src/desktop/src/views/graph/layout";
import { niceTicks } from "../../../src/desktop/src/views/charts/svg";

describe("view format and helpers", () => {
  it("formats with en-GB and a time zone", () => {
    expect(formatNumber(1234.5)).toBe("1,234.5");
    expect(formatDuration(65_000)).toBe("1 min 5 s");
    expect(formatBytes(2048)).toBe("2 KiB");
    expect(formatTime("2026-01-01T00:00:00Z", "UTC")).toBe("01/01/2026, 00:00:00");
  });
  it("maps refs to the allowed actions only (Req 26.8, 28.12)", () => {
    expect(actionFor({ kind: "TURN", id: "t" })).toEqual({ kind: "OPEN_TURN", ref: "t" });
    expect(actionFor({ kind: "LEDGER", id: "l" })).toEqual({ kind: "OPEN_LEDGER", ref: "l" });
    expect(actionFor({ kind: "CSP", id: "m#0" })).toEqual({ kind: "OPEN_CLAIM", ref: "m#0" });
  });
  it("lays out layers by longest path", () => {
    const l = layoutGraph([{ id: "b", label: "B" }, { id: "a", label: "A" }], [{ from: "a", to: "b" }]);
    expect(l.nodes.find((n) => n.id === "b")?.layer).toBe(1);
  });
  it("gives rounded ticks", () => {
    expect(niceTicks(0, 10, 5)).toEqual([0, 2, 4, 6, 8, 10]);
  });
  it("shows the author label for text", () => {
    const plan = compileView(
      {
        spec: { schema_version: "1", template_id: "t", root: { kind: "text", key: "x", bind: "b", density: "compact" } },
        data: { b: { shape: "text", value: { markdown: "hi", author: "MODEL" } } },
        data_sha256: "", computed_at: "",
      },
      "DEEP_AUDIT_DESKTOP",
      { tz: "UTC" },
    );
    expect(plan.components[0]?.props.authorLabel).toBe("Model says (unverified)");
  });
});
