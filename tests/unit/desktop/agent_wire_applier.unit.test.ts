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
  it("asks once per gap and fills it from the replay", () => {
    const applied: number[] = [];
    const subs: unknown[] = [];
    const a = new AgentEventApplier({ onEvent: (e) => applied.push(e.payload.seq as number), onSubscribe: (e) => subs.push(e.payload), onApprovalWithdrawn: () => {} });
    a.apply(ev(1));
    a.apply(ev(3)); // gap: ask from 2
    a.apply(ev(4)); // same gap: do not ask again
    expect(subs).toEqual([{ agent_session_id: S, from_seq: 2 }]);
    a.apply(ev(2)); // replay
    a.apply(ev(3));
    a.apply(ev(4));
    expect(applied).toEqual([1, 2, 3, 4]);
  });
  it("steps over a hole the backend cannot fill instead of asking forever", () => {
    const applied: number[] = [];
    const subs: unknown[] = [];
    const a = new AgentEventApplier({ onEvent: (e) => applied.push(e.payload.seq as number), onSubscribe: (e) => subs.push(e.payload), onApprovalWithdrawn: () => {} });
    a.apply(ev(1));
    a.apply(ev(3)); // seq 2 was never stored
    a.apply(ev(3)); // the replay from 2 starts at 3 again
    a.apply(ev(4));
    expect(subs).toHaveLength(1);
    expect(applied).toEqual([1, 3, 4]);
    expect(a.lastApplied(S)).toBe(4);
  });
  it("rejects a malformed subscribe", () => {
    const bad = { v: 1, id: "x", type: "agent.subscribe", payload: { agent_session_id: S, from_seq: 0 } };
    expect(() => parseAgentEnvelope(JSON.stringify(bad))).toThrow();
  });
});
