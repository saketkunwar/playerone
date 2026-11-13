/** Vanilla tests for the TypeScript Agent_View_Compiler (task 25.2; Req 14.1, 14.4, 8.7, 17.3; Property A20). */
import { readdirSync, readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { compileAgentView, statusText } from "../../../../src/desktop/src/agent/compiler";
import type { AgentViewInput, AgentViewPlan } from "../../../../src/desktop/src/agent/model";

const FIXTURE_DIR = new URL("../../../../tests/unit/fixtures/agent_view/", import.meta.url);
const fixtureNames = readdirSync(FIXTURE_DIR).filter((f) => f.endsWith(".json"));

function load(name: string): { input: AgentViewInput; expected_plan: AgentViewPlan } {
  return JSON.parse(readFileSync(new URL(name, FIXTURE_DIR), "utf8"));
}
const clone = <T>(x: T): T => JSON.parse(JSON.stringify(x));
const types = (p: AgentViewPlan): string[] => p.map((b) => b.type);
const find = (p: AgentViewPlan, t: string) => p.find((b) => b.type === t);

describe("shared fixtures", () => {
  it("finds fixtures", () => {
    expect(fixtureNames.length).toBeGreaterThanOrEqual(7);
  });
  for (const name of fixtureNames) {
    it(`${name}: matches expected_plan`, () => {
      const { input, expected_plan } = load(name);
      expect(compileAgentView(input)).toEqual(expected_plan);
    });
    it(`${name}: deterministic and does not mutate input`, () => {
      const { input } = load(name);
      const before = clone(input);
      const a = compileAgentView(input);
      const b = compileAgentView(input);
      expect(a).toEqual(b);
      expect(input).toEqual(before);
    });
  }
});

describe("block sets per Render_Cell", () => {
  it("KINETIC cells give only a StatusLabel", () => {
    for (const cell of ["KINETIC_MOBILE", "KINETIC_DESKTOP"] as const) {
      const { input } = load("deep_audit_desktop.json");
      expect(types(compileAgentView({ ...input, render_cell: cell }))).toEqual(["StatusLabel"]);
    }
  });
  it("GLANCEABLE cells give label, headline, counters, banner, dock", () => {
    const { input } = load("glanceable_mobile.json");
    expect(types(compileAgentView(input))).toEqual(["StatusLabel", "Headline", "Counters", "UngatedBanner", "ApprovalDock"]);
  });
  it("DEEP_AUDIT cells give the full set in order", () => {
    for (const cell of ["DEEP_AUDIT_DESKTOP", "DEEP_AUDIT_MOBILE"] as const) {
      const { input } = load("deep_audit_desktop.json");
      const t = types(compileAgentView({ ...input, render_cell: cell }));
      const noCards = t.filter((x) => x !== "ApprovalCard");
      expect(noCards).toEqual(["StatusLabel", "UngatedBanner", "Timeline", "FactsPanel", "CspPanel", "ChecksPanel", "UsageBar", "RawPanel"]);
    }
  });
});

describe("StatusLabel", () => {
  it("uses fixed text per status", () => {
    const { input } = load("kinetic_mobile.json");
    for (const status of ["IDLE", "RUNNING", "AWAITING_APPROVAL", "ERROR", "CLOSED"]) {
      const plan = compileAgentView({ ...input, session: { ...input.session, status } });
      expect(plan[0]).toEqual({ type: "StatusLabel", status, text: statusText(status) });
      expect(typeof plan[0]?.text).toBe("string");
    }
  });
});

describe("glanceable view (Req 14.4)", () => {
  it("headline comes from the latest Presenter CSP", () => {
    const { input } = load("glanceable_mobile.json");
    const h = find(compileAgentView(input), "Headline");
    expect(h?.type).toBe("Headline");
    expect(typeof h?.text).toBe("string");
  });
  it("headline from a normal CSP shows its text and derivation", () => {
    const { input } = load("glanceable_mobile.json");
    const i = clone(input);
    i.turns = [i.turns[0]!];
    i.csp_by_turn = { t1: { system_error: false, bluf_headline: "All good", derivation: "DIRECT_EXTRACTION" } };
    const h = find(compileAgentView(i), "Headline");
    expect(h?.text).toBe("All good");
    expect(h?.derivation).toBe("DIRECT_EXTRACTION");
  });
  it("counts files (deduplicated), approvals, ungated and check runs", () => {
    const { input } = load("glanceable_mobile.json");
    const c = find(compileAgentView(input), "Counters")!;
    expect(c.files_changed).toBe(2); // parser.py appears in both turns
    expect(c.pending_approvals).toBe(input.pending_approvals.length);
    expect(c.ungated).toBe(1);
    expect(c.checks_pass).toBe(input.check_runs.filter((r) => r.status === "PASS").length);
    expect(c.checks_fail).toBe(input.check_runs.filter((r) => r.status === "FAIL").length);
    expect(c.checks_stale).toBe(input.check_runs.filter((r) => r.status === "STALE").length);
  });
  it("dock targets the oldest approval that allows TAP", () => {
    const { input } = load("glanceable_mobile.json");
    const dock = find(compileAgentView(input), "ApprovalDock")!;
    expect(dock.proposal_id).toBe("p1"); // p2 is older-listed first but DESKTOP_DIFF only
    const controls = dock.controls as Array<{ id: string; label: string; rect: { x: { start: number; end: number }; y: { start: number; end: number } } }>;
    expect(controls.map((c) => c.id)).toEqual(["approve", "decline", "pin"]);
    expect(controls.map((c) => c.label)).toEqual(["Approve", "Decline", "Pin for Desk"]);
    for (const c of controls) {
      expect(c.rect.x.end - c.rect.x.start).toBeGreaterThanOrEqual(64);
      expect(c.rect.y.end - c.rect.y.start).toBeGreaterThanOrEqual(64);
      expect(c.rect.x.start).toBeGreaterThanOrEqual(0.05 * 400 - 1e-6);
      expect(c.rect.x.end).toBeLessThanOrEqual(0.95 * 400 + 1e-6);
      expect(c.rect.y.start).toBeGreaterThanOrEqual(0.45 * 800 - 1e-6);
      expect(c.rect.y.end).toBeLessThanOrEqual(0.95 * 800 + 1e-6);
    }
  });
  it("no dock when no approval allows TAP", () => {
    const { input } = load("glanceable_mobile.json");
    const i = clone(input);
    i.pending_approvals = i.pending_approvals.filter((a) => !a.allowed_surfaces.includes("TAP"));
    expect(find(compileAgentView(i), "ApprovalDock")).toBeUndefined();
  });
  it("no dock with no approvals; counters are zero", () => {
    const { input } = load("glanceable_mobile_empty.json");
    const plan = compileAgentView(input);
    expect(find(plan, "ApprovalDock")).toBeUndefined();
    expect(find(plan, "Counters")?.pending_approvals).toBe(0);
  });
  it("picks the oldest by created_at among TAP approvals", () => {
    const { input } = load("glanceable_mobile.json");
    const i = clone(input);
    const base = i.pending_approvals[1]!;
    i.pending_approvals = [
      { ...base, proposal_id: "late", created_at: "2026-02-01T00:00:00Z", allowed_surfaces: ["TAP"] },
      { ...base, proposal_id: "early", created_at: "2026-01-01T00:00:00Z", allowed_surfaces: ["TAP"] },
    ];
    expect(find(compileAgentView(i), "ApprovalDock")?.proposal_id).toBe("early");
  });
});

describe("deep audit view", () => {
  it("approval cards oldest first, SIDE_BY_SIDE on desktop and UNIFIED on mobile", () => {
    const { input } = load("deep_audit_desktop.json");
    const d = compileAgentView({ ...input, render_cell: "DEEP_AUDIT_DESKTOP" }).filter((b) => b.type === "ApprovalCard");
    const m = compileAgentView({ ...input, render_cell: "DEEP_AUDIT_MOBILE" }).filter((b) => b.type === "ApprovalCard");
    expect(d.map((c) => c.proposal_id)).toEqual(["p1", "p2"]);
    expect(m.map((c) => c.proposal_id)).toEqual(["p1", "p2"]);
    expect(d.every((c) => c.diff_mode === "SIDE_BY_SIDE")).toBe(true);
    expect(m.every((c) => c.diff_mode === "UNIFIED")).toBe(true);
  });
  it("agent text always carries the unverified label", () => {
    for (const name of fixtureNames) {
      const { input } = load(name);
      const cell = input.render_cell.startsWith("DEEP") ? input.render_cell : "DEEP_AUDIT_DESKTOP";
      const tl = find(compileAgentView({ ...input, render_cell: cell }), "Timeline")!;
      const items = tl.items as Array<{ type: string; label?: string }>;
      const texts = items.filter((x) => x.type === "AgentText");
      expect(texts.length).toBe(input.turns.length);
      for (const t of texts) expect(t.label).toBe("Agent says (unverified)");
    }
  });
  it("timeline lists prompt, plan, tool calls, agent text and decisions per turn", () => {
    const { input } = load("deep_audit_desktop.json");
    const tl = find(compileAgentView(input), "Timeline")!;
    const items = tl.items as Array<{ type: string; turn_id: string }>;
    const first = items.filter((x) => x.turn_id === input.turns[0]!.turn_id).map((x) => x.type);
    expect(first[0]).toBe("Prompt");
    expect(first).toContain("Plan");
    expect(first).toContain("ToolCall");
    expect(first).toContain("AgentText");
    expect(first).toContain("Decision");
  });
  it("tool output is collapsed on mobile only", () => {
    const { input } = load("deep_audit_desktop.json");
    const pick = (cell: AgentViewInput["render_cell"]) => {
      const tl = find(compileAgentView({ ...input, render_cell: cell }), "Timeline")!;
      return (tl.items as Array<{ type: string; output_collapsed?: boolean }>).filter((x) => x.type === "ToolCall");
    };
    expect(pick("DEEP_AUDIT_MOBILE").every((x) => x.output_collapsed === true)).toBe(true);
    expect(pick("DEEP_AUDIT_DESKTOP").every((x) => x.output_collapsed === false)).toBe(true);
  });
  it("CspPanel uses the 50% bottom sheet on mobile and falls back to UNVERIFIED on SYSTEM_ERROR", () => {
    const { input } = load("deep_audit_mobile.json");
    const panel = find(compileAgentView(input), "CspPanel") as unknown as {
      layout: string;
      turns: Array<{ turn_id: string; state: string; final_message?: { label: string } }>;
    };
    expect(panel.layout).toBe("BOTTOM_SHEET_50");
    expect(panel.turns[0]?.state).toBe("VERIFIED");
    expect(panel.turns[1]?.state).toBe("UNVERIFIED");
    expect(panel.turns[1]?.final_message?.label).toBe("Agent says (unverified)");
    const desk = find(compileAgentView({ ...input, render_cell: "DEEP_AUDIT_DESKTOP" }), "CspPanel");
    expect(desk?.layout).toBe("FULL");
  });
  it("ChecksPanel marks STALE runs", () => {
    const { input } = load("deep_audit_desktop.json");
    const runs = find(compileAgentView(input), "ChecksPanel")!.runs as Array<{ status: string; stale: boolean }>;
    expect(runs.length).toBe(input.check_runs.length);
    for (const r of runs) expect(r.stale).toBe(r.status === "STALE");
  });
  it("UsageBar warns at 80 percent and above only", () => {
    const { input } = load("deep_audit_desktop.json");
    const w = (p: number) =>
      find(compileAgentView({ ...input, usage: { ...input.usage, context_percent: p } }), "UsageBar")!.warning;
    expect(w(79.9)).toBe(false);
    expect(w(80)).toBe(true);
    expect(w(95)).toBe(true);
    expect(w(0)).toBe(false);
  });
  it("RawPanel is collapsed and carries raw events", () => {
    const { input } = load("deep_audit_desktop.json");
    const raw = find(compileAgentView({ ...input, raw_events: [{ a: 1 }] }), "RawPanel")!;
    expect(raw.collapsed).toBe(true);
    expect((raw.events as unknown[]).length).toBe(1);
    expect((find(compileAgentView({ ...input, raw_events: undefined }), "RawPanel")!.events as unknown[]).length).toBe(0);
  });
  it("UngatedBanner has count and first item", () => {
    const { input } = load("deep_audit_desktop.json");
    const b = find(compileAgentView(input), "UngatedBanner")!;
    const all = input.turns.flatMap((t) => input.facts_by_turn[t.turn_id]?.ungated ?? []);
    expect(b.count).toBe(all.length);
    expect(b.first).toBe(all[0] ?? null);
  });
  it("handles a session with no turns", () => {
    const { input } = load("deep_audit_desktop.json");
    const i = { ...clone(input), turns: [], pending_approvals: [], facts_by_turn: {}, csp_by_turn: {}, check_runs: [] };
    const plan = compileAgentView(i);
    expect(find(plan, "Timeline")?.items).toEqual([]);
    expect(find(plan, "ApprovalCard")).toBeUndefined();
  });
});
