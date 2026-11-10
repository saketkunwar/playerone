import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { RenderCellView } from "../../../src/desktop/src/cells";
import { STATUS_COLOURS, compile } from "../../../src/desktop/src/compiler";
import type { CspView } from "../../../src/desktop/src/compiler";

const full: CspView = {
  epistemic_summary: { earcon_cue: "CHIME_VERIFIED", dominant_derivation: "CONFLICT_DETECTED", has_unresolved_conflict: true },
  spoken_projection: { bluf_headline: "Revenue conflict", voice_options_prompt: "Say approve", grammar_triggers: [] },
  message_id: "m1",
  provenance_ledger: [
    { span_id: "s1", source_title: "Q3 report", byte_start: 0, byte_end: 5, text: "verbatim text" },
    { span_id: "s2", source_title: "Other", byte_start: 0, byte_end: 5 },
  ],
  visual_topology: {
    nodes: [
      { id: "a", status: "CONFLICT", criticality_weight: 0.9, epistemic_type: "CONFLICT_DETECTED", label: "NodeA" },
      { id: "b", status: "NOMINAL", criticality_weight: 0.1, epistemic_type: "DIRECT_EXTRACTION", label: "NodeB" },
    ],
    edges: [{ source: "a", target: "b", weight: 0.5 }],
  },
  comparative_matrix: {
    entities: [
      { entity_id: "e1", label: "Alpha" },
      { entity_id: "e2", label: "Beta", is_anomalous: true },
      { entity_id: "e3", label: "Gamma" },
    ],
    attributes: [
      { attribute_id: "x", label: "Rev", priority_rank: 2, unit: "M" },
      { attribute_id: "y", label: "Cost", priority_rank: 1 },
      { attribute_id: "z", label: "Third", priority_rank: 3 },
    ],
    cells: [
      { entity_id: "e1", attribute_id: "x", value: 10 },
      { entity_id: "e2", attribute_id: "x", value: 15 },
      { entity_id: "e2", attribute_id: "y", value: "high" },
    ],
  },
  hitl_proposal: {
    target_resource: "db", target_scope: "t", state_before: { v: 1 }, state_after: { v: 2 }, human_rationale: "Because",
  },
};

const bare: CspView = {
  epistemic_summary: { earcon_cue: "CHIME_VERIFIED", dominant_derivation: "DIRECT_EXTRACTION", has_unresolved_conflict: false },
  spoken_projection: { bluf_headline: "All good", voice_options_prompt: "", grammar_triggers: [] },
  message_id: "m2",
  provenance_ledger: [],
};

const kinds = (c: CspView, mode: "MODE_2_GLANCEABLE" | "MODE_3_DEEP_AUDIT", s?: Array<"VOICE" | "TAP" | "DESKTOP_DIFF">) =>
  compile(c, mode, "DESKTOP_LANDSCAPE", s).components.map((x) => x.kind);

describe("compile", () => {
  it("renders no visual components on kinetic cells", () => {
    expect(compile(full, "MODE_1_KINETIC", "DESKTOP_LANDSCAPE", ["VOICE"]).components).toEqual([]);
  });

  it("glanceable desktop: components, dual KPI cards and primary source", () => {
    const plan = compile(full, "MODE_2_GLANCEABLE", "DESKTOP_LANDSCAPE", ["TAP"]);
    expect(plan.cell).toBe("GLANCEABLE_DESKTOP");
    expect(plan.components.map((c) => c.kind)).toEqual(["STATUS_BADGE", "CAPTION", "PRUNED_FLOW", "KPI_CARDS", "SOURCE_BADGE", "ACTION_BAR"]);
    const kpi = plan.components.find((c) => c.kind === "KPI_CARDS");
    if (kpi?.kind !== "KPI_CARDS") throw new Error("missing");
    expect(kpi.cards.map((c) => c.entityId)).toEqual(["e2", "e1"]);
    expect(kpi.cards[0]?.rows.map((r) => r.attributeId)).toEqual(["y", "x"]);
    expect(kpi.cards[0]?.rows[1]?.delta).toBe(5);
    expect(kpi.cards[1]?.rows[1]?.delta).toBe(-5);
    const src = plan.components.find((c) => c.kind === "SOURCE_BADGE");
    expect(src).toEqual({ kind: "SOURCE_BADGE", sourceTitle: "Q3 report" });
  });

  it("omits components for absent optional fields", () => {
    expect(kinds(bare, "MODE_2_GLANCEABLE")).toEqual(["STATUS_BADGE", "CAPTION", "ACTION_BAR"]);
    expect(kinds(bare, "MODE_3_DEEP_AUDIT")).toEqual(["TELEMETRY_HEADER", "BLUF_BANNER"]);
  });

  it("approve control only for an allowed active surface", () => {
    const bar = (s: Array<"VOICE" | "TAP" | "DESKTOP_DIFF">) => {
      const c = compile(full, "MODE_2_GLANCEABLE", "DESKTOP_LANDSCAPE", s).components.find((x) => x.kind === "ACTION_BAR");
      return c?.kind === "ACTION_BAR" ? c.bar : null;
    };
    expect(bar(["TAP"])?.approve).toEqual({ key: "Space", surface: "TAP" });
    expect(bar(["DESKTOP_DIFF"])?.approve).toBeNull();
    expect(bar([])?.pin).toEqual({ key: "P" });
  });

  it("deep audit: diff approve needs DESKTOP_DIFF, else pin only", () => {
    expect(kinds(full, "MODE_3_DEEP_AUDIT", ["DESKTOP_DIFF"])).toEqual(["TELEMETRY_HEADER", "BLUF_BANNER", "CANVAS", "MATRIX", "INSPECTOR", "DIFF_MODAL"]);
    const none = compile(full, "MODE_3_DEEP_AUDIT", "DESKTOP_LANDSCAPE", ["TAP"]).components;
    expect(none.at(-1)).toEqual({ kind: "PIN_CONTROL" });
    const diff = none.find((c) => c.kind === "DIFF_MODAL");
    expect(diff?.kind === "DIFF_MODAL" && diff.approve).toBeNull();
  });

  it("captures mode and device in the plan", () => {
    const plan = compile(full, "MODE_3_DEEP_AUDIT", "DESKTOP_LANDSCAPE");
    expect(plan).toMatchObject({ mode: "MODE_3_DEEP_AUDIT", device: "DESKTOP_LANDSCAPE", messageId: "m1" });
  });
});

describe("render cells", () => {
  const html = (c: CspView, mode: "MODE_2_GLANCEABLE" | "MODE_3_DEEP_AUDIT", s: Array<"VOICE" | "TAP" | "DESKTOP_DIFF">) =>
    renderToStaticMarkup(createElement(RenderCellView, { plan: compile(c, mode, "DESKTOP_LANDSCAPE", s) }));

  it("glanceable markup has badge colour, caption, Space and P bindings", () => {
    const out = html(full, "MODE_2_GLANCEABLE", ["TAP"]);
    expect(out).toContain(STATUS_COLOURS.red);
    expect(out).toContain("Revenue conflict");
    expect(out).toContain('data-key="Space"');
    expect(out).toContain('data-key="P"');
    expect(out).toContain("Q3 report");
    expect(out).toContain("NodeA");
  });

  it("glanceable markup has no approve button without an allowed surface", () => {
    const out = html(full, "MODE_2_GLANCEABLE", []);
    expect(out).not.toContain('data-action="approve"');
    expect(out).toContain('data-action="pin"');
  });

  it("deep audit markup: filter toggles, diff sides, matrix, node colours", () => {
    const out = html(full, "MODE_3_DEEP_AUDIT", ["DESKTOP_DIFF"]);
    expect(out).toContain('data-derivation="CONFLICT_DETECTED"');
    expect(out).toContain('data-derivation="DIRECT_EXTRACTION"');
    expect(out).toContain("diff-before");
    expect(out).toContain("diff-after");
    expect(out).toContain('data-action="approve"');
    expect(out).toContain("Gamma");
    expect(out).toContain(STATUS_COLOURS.green);
    expect(out.indexOf("diff-before")).toBeLessThan(out.indexOf("diff-after"));
  });

  it("system error CSP is grey", () => {
    const err: CspView = {
      ...bare,
      epistemic_summary: { earcon_cue: null, dominant_derivation: null, has_unresolved_conflict: false },
      system_error: { kind: "PARSE_FAILURE", reason: "x" },
    };
    expect(html(err, "MODE_2_GLANCEABLE", [])).toContain(STATUS_COLOURS.grey);
    expect(html(err, "MODE_2_GLANCEABLE", [])).toContain("SYSTEM ERROR");
  });
});
