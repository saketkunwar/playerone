import { describe, expect, it } from "vitest";
import {
  AgentEventApplier,
  agentPayloadValid,
  parseAgentEnvelope,
  serializeAgentEnvelope,
  type AgentWireEnvelope,
} from "../../../../src/desktop/src/agent/wire.ts";

function ev(session: string, seq: number, kind = "MESSAGE_CHUNK", body: Record<string, unknown> = {}): AgentWireEnvelope {
  return {
    v: 1,
    id: `id-${session}-${seq}`,
    type: "agent.event",
    payload: { agent_session_id: session, seq, event: { kind, payload: body } },
  };
}

function make() {
  const events: AgentWireEnvelope[] = [];
  const subs: AgentWireEnvelope[] = [];
  const withdrawn: string[] = [];
  const applier = new AgentEventApplier({
    onEvent: (e) => events.push(e),
    onSubscribe: (e) => subs.push(e),
    onApprovalWithdrawn: (p) => withdrawn.push(p),
  });
  return { applier, events, subs, withdrawn };
}

const seqOf = (e: AgentWireEnvelope) => e.payload.seq as number;

describe("Req 6.6 gap detection", () => {
  it("applies consecutive events in order", () => {
    const { applier, events, subs } = make();
    for (const s of [1, 2, 3]) applier.apply(ev("a", s));
    expect(events.map(seqOf)).toEqual([1, 2, 3]);
    expect(subs).toHaveLength(0);
    expect(applier.lastApplied("a")).toBe(3);
  });

  it("sends agent.subscribe with from_seq = last applied + 1 on a gap and applies nothing", () => {
    const { applier, events, subs } = make();
    applier.apply(ev("a", 1));
    applier.apply(ev("a", 2));
    applier.apply(ev("a", 5));
    expect(events.map(seqOf)).toEqual([1, 2]);
    expect(subs).toHaveLength(1);
    expect(subs[0].type).toBe("agent.subscribe");
    expect(subs[0].payload).toEqual({ agent_session_id: "a", from_seq: 3 });
    expect(applier.lastApplied("a")).toBe(2);
  });

  it("first event with seq > 1 triggers subscribe from 1", () => {
    const { applier, events, subs } = make();
    applier.apply(ev("a", 3));
    expect(events).toHaveLength(0);
    expect(subs[0].payload).toEqual({ agent_session_id: "a", from_seq: 1 });
  });

  it("accepts the replay after a re-subscribe", () => {
    const { applier, events } = make();
    applier.apply(ev("a", 1));
    applier.apply(ev("a", 4));
    for (const s of [2, 3, 4]) applier.apply(ev("a", s));
    expect(events.map(seqOf)).toEqual([1, 2, 3, 4]);
  });

  it("ignores duplicates and old events", () => {
    const { applier, events, subs } = make();
    applier.apply(ev("a", 1));
    applier.apply(ev("a", 2));
    applier.apply(ev("a", 2));
    applier.apply(ev("a", 1));
    expect(events.map(seqOf)).toEqual([1, 2]);
    expect(subs).toHaveLength(0);
  });

  it("tracks sessions independently", () => {
    const { applier, events, subs } = make();
    applier.apply(ev("a", 1));
    applier.apply(ev("b", 1));
    applier.apply(ev("b", 2));
    applier.apply(ev("a", 2));
    expect(events).toHaveLength(4);
    expect(subs).toHaveLength(0);
    expect(applier.lastApplied("a")).toBe(2);
    expect(applier.lastApplied("b")).toBe(2);
    expect(applier.lastApplied("unknown")).toBe(0);
  });

  it("a gap in one session does not affect another", () => {
    const { applier, events, subs } = make();
    applier.apply(ev("a", 1));
    applier.apply(ev("b", 7));
    applier.apply(ev("a", 2));
    expect(events.map(seqOf)).toEqual([1, 2]);
    expect(subs).toHaveLength(1);
    expect(subs[0].payload).toEqual({ agent_session_id: "b", from_seq: 1 });
  });

  it("ignores malformed agent.event payloads", () => {
    const { applier, events, subs } = make();
    applier.apply({ v: 1, id: "x", type: "agent.event", payload: { agent_session_id: "a", seq: 0, event: { kind: "K", payload: {} } } });
    applier.apply({ v: 1, id: "y", type: "agent.event", payload: { seq: 1 } });
    expect(events).toHaveLength(0);
    expect(subs).toHaveLength(0);
  });
});

describe("Req 6.7 merged events (client side)", () => {
  it("advances the cursor to merged_seq_to", () => {
    const { applier, events, subs } = make();
    applier.apply(ev("a", 1, "MESSAGE_CHUNK", { text: "ab", merged_seq_to: 4 }));
    expect(applier.lastApplied("a")).toBe(4);
    applier.apply(ev("a", 5));
    expect(events.map(seqOf)).toEqual([1, 5]);
    expect(subs).toHaveLength(0);
  });

  it("treats events inside a merged range as already applied", () => {
    const { applier, events } = make();
    applier.apply(ev("a", 1, "THOUGHT_CHUNK", { merged_seq_to: 3 }));
    applier.apply(ev("a", 2));
    applier.apply(ev("a", 3));
    expect(events).toHaveLength(1);
  });

  it("a gap after a merged range subscribes from merged_seq_to + 1", () => {
    const { applier, subs } = make();
    applier.apply(ev("a", 1, "MESSAGE_CHUNK", { merged_seq_to: 3 }));
    applier.apply(ev("a", 6));
    expect(subs[0].payload).toEqual({ agent_session_id: "a", from_seq: 4 });
  });

  it("ignores a merged_seq_to below seq", () => {
    const { applier } = make();
    applier.apply(ev("a", 1));
    applier.apply(ev("a", 2, "MESSAGE_CHUNK", { merged_seq_to: 1 }));
    expect(applier.lastApplied("a")).toBe(2);
  });
});

describe("Req 6.5 agent.subscribe shape", () => {
  it("generated subscribe passes payload validation with from_seq >= 1", () => {
    const { applier, subs } = make();
    applier.apply(ev("a", 9));
    expect(agentPayloadValid("agent.subscribe", subs[0].payload)).toBe(true);
    expect(subs[0].v).toBe(1);
    expect(subs[0].id.length).toBeGreaterThan(0);
  });

  it("validates agent.subscribe", () => {
    expect(agentPayloadValid("agent.subscribe", { agent_session_id: "a", from_seq: 1 })).toBe(true);
    expect(agentPayloadValid("agent.subscribe", { agent_session_id: "a", from_seq: 0 })).toBe(false);
    expect(agentPayloadValid("agent.subscribe", { agent_session_id: "", from_seq: 1 })).toBe(false);
    expect(agentPayloadValid("agent.subscribe", { agent_session_id: "a" })).toBe(false);
  });
});

describe("withdrawn approvals", () => {
  it("tracks hitl.request and removes it on withdrawn, notifying the handler", () => {
    const { applier, withdrawn } = make();
    applier.apply({ v: 1, id: "h", type: "hitl.request", payload: { agent_session_id: "a", proposal_id: "p1" } });
    expect(applier.pendingApprovals()).toEqual(["p1"]);
    applier.apply({ v: 1, id: "w", type: "hitl.request.withdrawn", payload: { proposal_id: "p1" } });
    expect(applier.pendingApprovals()).toEqual([]);
    expect(withdrawn).toEqual(["p1"]);
  });

  it("tracks PERMISSION_REQUEST events", () => {
    const { applier } = make();
    applier.apply(ev("a", 1, "PERMISSION_REQUEST", { proposal_id: "p2" }));
    expect(applier.pendingApprovals()).toEqual(["p2"]);
    applier.resolve("p2");
    expect(applier.pendingApprovals()).toEqual([]);
  });

  it("ignores withdrawn without proposal_id", () => {
    const { applier, withdrawn } = make();
    applier.apply({ v: 1, id: "w", type: "hitl.request.withdrawn", payload: {} });
    expect(withdrawn).toEqual([]);
  });
});

describe("envelope parse and serialize", () => {
  it("round-trips", () => {
    const e = ev("a", 3, "MESSAGE_CHUNK", { text: "hi" });
    e.ts = 12;
    expect(parseAgentEnvelope(serializeAgentEnvelope(e))).toEqual(e);
  });

  it.each([
    ["not json", "{"],
    ["array", "[]"],
    ["missing id", JSON.stringify({ v: 1, type: "x", payload: {} })],
    ["negative v", JSON.stringify({ v: -1, id: "i", type: "x", payload: {} })],
    ["empty type", JSON.stringify({ v: 1, id: "i", type: "", payload: {} })],
    ["long type", JSON.stringify({ v: 1, id: "i", type: "t".repeat(65), payload: {} })],
    ["payload not object", JSON.stringify({ v: 1, id: "i", type: "x", payload: [] })],
    ["bad ts", JSON.stringify({ v: 1, id: "i", type: "x", ts: -1, payload: {} })],
    ["bad agent.event", JSON.stringify({ v: 1, id: "i", type: "agent.event", payload: { seq: 1 } })],
  ])("rejects %s", (_n, raw) => {
    expect(() => parseAgentEnvelope(raw)).toThrow();
  });

  it("passes unknown types through", () => {
    expect(parseAgentEnvelope(JSON.stringify({ v: 1, id: "i", type: "csp.render", payload: { a: 1 } })).type).toBe("csp.render");
  });
});

describe("payload validation", () => {
  it("agent.control", () => {
    expect(agentPayloadValid("agent.control", { action: "start", project_id: "p" })).toBe(true);
    expect(agentPayloadValid("agent.control", { action: "start", project_id: "p", agent_session_id: "s" })).toBe(false);
    expect(agentPayloadValid("agent.control", { action: "start" })).toBe(false);
    expect(agentPayloadValid("agent.control", { action: "cancel", agent_session_id: "s" })).toBe(true);
    expect(agentPayloadValid("agent.control", { action: "cancel" })).toBe(false);
    expect(agentPayloadValid("agent.control", { action: "set_mode", agent_session_id: "s", mode: "m" })).toBe(true);
    expect(agentPayloadValid("agent.control", { action: "set_mode", agent_session_id: "s" })).toBe(false);
    expect(agentPayloadValid("agent.control", { action: "bogus", agent_session_id: "s" })).toBe(false);
  });

  it("agent.prompt", () => {
    expect(agentPayloadValid("agent.prompt", { agent_session_id: "s", text: "", input: "VOICE" })).toBe(true);
    expect(agentPayloadValid("agent.prompt", { agent_session_id: "s", text: "x", input: "SMS" })).toBe(false);
  });

  it("agent.facts and desk.open", () => {
    expect(agentPayloadValid("agent.facts", { agent_session_id: "s", turn_index: 0, facts: [] })).toBe(true);
    expect(agentPayloadValid("agent.facts", { agent_session_id: "s", turn_index: -1, facts: [] })).toBe(false);
    expect(agentPayloadValid("desk.open", { agent_session_id: "s", turn_index: 2 })).toBe(true);
    expect(agentPayloadValid("desk.open.request", { agent_session_id: "s" })).toBe(false);
  });

  it("agent.session", () => {
    expect(agentPayloadValid("agent.session", { session: {} })).toBe(true);
    expect(agentPayloadValid("agent.session", {})).toBe(false);
  });
});
