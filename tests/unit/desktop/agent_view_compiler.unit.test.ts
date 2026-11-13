import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { compileAgentView } from "../../../src/desktop/src/agent/compiler";
import type { AgentViewInput } from "../../../src/desktop/src/agent/model";

const load = (n: string): { input: AgentViewInput } =>
  JSON.parse(readFileSync(new URL(`../fixtures/agent_view/${n}.json`, import.meta.url), "utf8"));

describe("compileAgentView", () => {
  it("orders approval cards oldest first and uses side-by-side on desktop", () => {
    const plan = compileAgentView(load("deep_audit_desktop").input);
    const cards = plan.filter((b) => b.type === "ApprovalCard");
    expect(cards.map((c) => c.proposal_id)).toEqual(["p1", "p2"]);
    expect(cards.every((c) => c.diff_mode === "SIDE_BY_SIDE")).toBe(true);
  });
  it("warns at 80 percent context and shows the unverified fallback on SYSTEM_ERROR", () => {
    const plan = compileAgentView(load("deep_audit_mobile").input);
    expect(plan.find((b) => b.type === "UsageBar")?.warning).toBe(true);
    const csp = plan.find((b) => b.type === "CspPanel") as { turns: Array<{ state: string }> };
    expect(csp.turns[1]?.state).toBe("UNVERIFIED");
  });
  it("omits the dock when no approval allows TAP", () => {
    const input = load("glanceable_desktop").input;
    input.pending_approvals = input.pending_approvals.filter((a) => !a.allowed_surfaces.includes("TAP"));
    expect(compileAgentView(input).some((b) => b.type === "ApprovalDock")).toBe(false);
  });
});
