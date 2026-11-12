import { describe, expect, it } from "vitest";
import { AgentEventApplier, parseAgentEnvelope, serializeAgentEnvelope } from "../../../src/desktop/src/agent/wire";

describe("agent wire unit", () => {
  it("round-trips an agent.subscribe envelope and rejects a bad one", () => {
    const e = { v: 1, id: "a", type: "agent.subscribe", payload: { agent_session_id: "s", from_seq: 2 } };
    expect(parseAgentEnvelope(serializeAgentEnvelope(e))).toStrictEqual(e);
    expect(() => parseAgentEnvelope(JSON.stringify({ ...e, payload: { agent_session_id: "s", from_seq: 0 } }))).toThrow();
  });
  it("drops duplicates and tracks approvals", () => {
    const got: number[] = [];
    const a = new AgentEventApplier({ onEvent: (x) => got.push(x.payload.seq as number), onSubscribe: () => {}, onApprovalWithdrawn: () => {} });
    const ev = (seq: number) => ({ v: 1, id: `i${seq}`, type: "agent.event", payload: { agent_session_id: "s", seq, event: { kind: "PERMISSION_REQUEST", payload: { proposal_id: "p" } } } });
    a.apply(ev(1)); a.apply(ev(1));
    expect(got).toStrictEqual([1]);
    expect(a.pendingApprovals()).toStrictEqual(["p"]);
    a.resolve("p");
    expect(a.pendingApprovals()).toStrictEqual([]);
  });
});
