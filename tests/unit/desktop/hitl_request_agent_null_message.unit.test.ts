import { describe, expect, it } from "vitest";
import { agentPayloadValid, parseAgentEnvelope } from "../../../src/desktop/src/agent/wire";

const S = "00000000-0000-4000-8000-000000000001";

describe("hitl.request payload (Req 6.4)", () => {
  it("accepts a null message_id when agent_session_id is a string", () => {
    expect(agentPayloadValid("hitl.request", { message_id: null, agent_session_id: S, action: "write" })).toBe(true);
  });
  it("rejects a null message_id without agent_session_id", () => {
    expect(agentPayloadValid("hitl.request", { message_id: null })).toBe(false);
    expect(agentPayloadValid("hitl.request", { message_id: null, agent_session_id: null })).toBe(false);
  });
  it("accepts a string message_id and rejects a non-string action", () => {
    expect(agentPayloadValid("hitl.request", { message_id: "m1" })).toBe(true);
    expect(agentPayloadValid("hitl.request", { message_id: "m1", action: 5 })).toBe(false);
  });
  it("parseAgentEnvelope throws for the invalid null message_id", () => {
    const bad = { v: 1, id: "h", type: "hitl.request", payload: { message_id: null } };
    expect(() => parseAgentEnvelope(JSON.stringify(bad))).toThrow();
  });
});
