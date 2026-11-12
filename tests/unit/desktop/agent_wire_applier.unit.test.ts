import { describe, expect, it } from "vitest";
import { AgentEventApplier, parseAgentEnvelope, type AgentWireEnvelope } from "../../../src/desktop/src/agent/wire";

const S = "00000000-0000-4000-8000-000000000001";
const ev = (seq: number, payload: Record<string, unknown> = {}, kind = "STATUS"): AgentWireEnvelope => ({
  v: 1,
  id: `e${seq}`,
  type: "agent.event",
  payload: { agent_session_id: S, seq, event: { kind, payload } },
});

describe("AgentEventApplier", () => {
  it("ignores duplicates and tracks sessions independently", () => {
    const applied: AgentWireEnvelope[] = [];
    const a = new AgentEventApplier({ onEvent: (e) => applied.push(e), onSubscribe: () => {}, onApprovalWithdrawn: () => {} });
    a.apply(ev(1));
    a.apply(ev(1));
    expect(applied).toHaveLength(1);
    expect(a.lastApplied(S)).toBe(1);
    expect(a.lastApplied("other")).toBe(0);
  });
  it("tracks permission requests until withdrawn", () => {
    const withdrawn: string[] = [];
    const a = new AgentEventApplier({ onEvent: () => {}, onSubscribe: () => {}, onApprovalWithdrawn: (p) => withdrawn.push(p) });
    a.apply(ev(1, { proposal_id: "p1" }, "PERMISSION_REQUEST"));
    expect(a.pendingApprovals()).toEqual(["p1"]);
    a.apply({ v: 1, id: "w", type: "hitl.request.withdrawn", payload: { proposal_id: "p1" } });
    expect(a.pendingApprovals()).toEqual([]);
    expect(withdrawn).toEqual(["p1"]);
  });
  it("rejects a malformed subscribe", () => {
    const bad = { v: 1, id: "x", type: "agent.subscribe", payload: { agent_session_id: S, from_seq: 0 } };
    expect(() => parseAgentEnvelope(JSON.stringify(bad))).toThrow();
  });
});
