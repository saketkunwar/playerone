import { describe, expect, it } from "vitest";
import * as fc from "fast-check";
import {
  AgentEventApplier,
  parseAgentEnvelope,
  serializeAgentEnvelope,
  type AgentWireEnvelope,
} from "../../../../../src/desktop/src/agent/wire";

const PROPERTY_SEED = 1404;
const NUM_RUNS = 80;

type JsonRecord = Record<string, unknown>;

type AgentEvent = {
  kind: "MESSAGE_CHUNK" | "THOUGHT_CHUNK" | "STATUS" | "PERMISSION_REQUEST";
  payload: JsonRecord;
};

const uuidArb = fc.uuid();
const textArb = fc.string({ minLength: 0, maxLength: 32 });

const envelopeArb: fc.Arbitrary<AgentWireEnvelope> = fc.oneof(
  uuidArb.map((id) => ({
    v: 1,
    id,
    type: "project.list",
    payload: { projects: [] },
  })),
  fc.record({ agentSessionId: uuidArb }).map(({ agentSessionId }) => ({
    v: 1,
    id: `session-${agentSessionId}`,
    type: "agent.session",
    payload: { session: { agent_session_id: agentSessionId, status: "IDLE" } },
  })),
  fc.record({ agentSessionId: uuidArb, seq: fc.integer({ min: 1, max: 1000 }) }).map(
    ({ agentSessionId, seq }) => ({
      v: 1,
      id: `event-${agentSessionId}-${seq}`,
      type: "agent.event",
      payload: {
        agent_session_id: agentSessionId,
        seq,
        event: {
          kind: "MESSAGE_CHUNK",
          payload: { text: "chunk" },
        },
      },
    }),
  ),
  fc.record({ agentSessionId: uuidArb, turnIndex: fc.integer({ min: 0, max: 100 }) }).map(
    ({ agentSessionId, turnIndex }) => ({
      v: 1,
      id: `facts-${agentSessionId}-${turnIndex}`,
      type: "agent.facts",
      payload: { agent_session_id: agentSessionId, turn_index: turnIndex, facts: [] },
    }),
  ),
  fc.record({ agentSessionId: uuidArb, turnIndex: fc.integer({ min: 0, max: 100 }) }).map(
    ({ agentSessionId, turnIndex }) => ({
      v: 1,
      id: `desk-${agentSessionId}-${turnIndex}`,
      type: "desk.open",
      payload: { agent_session_id: agentSessionId, turn_index: turnIndex },
    }),
  ),
  fc.record({ agentSessionId: uuidArb, text: textArb, input: fc.constantFrom("TEXT", "VOICE") }).map(
    ({ agentSessionId, text, input }) => ({
      v: 1,
      id: `prompt-${agentSessionId}`,
      type: "agent.prompt",
      payload: { agent_session_id: agentSessionId, text, input },
    }),
  ),
  fc.record({ agentSessionId: uuidArb, fromSeq: fc.integer({ min: 1, max: 1000 }) }).map(
    ({ agentSessionId, fromSeq }) => ({
      v: 1,
      id: `subscribe-${agentSessionId}-${fromSeq}`,
      type: "agent.subscribe",
      payload: { agent_session_id: agentSessionId, from_seq: fromSeq },
    }),
  ),
  fc.record({ agentSessionId: uuidArb, turnIndex: fc.integer({ min: 0, max: 100 }) }).map(
    ({ agentSessionId, turnIndex }) => ({
      v: 1,
      id: `open-${agentSessionId}-${turnIndex}`,
      type: "desk.open.request",
      payload: { agent_session_id: agentSessionId, turn_index: turnIndex },
    }),
  ),
  fc.record({ agentSessionId: uuidArb, action: fc.constantFrom("cancel", "cancel_and_clear", "resume", "close") }).map(
    ({ agentSessionId, action }) => ({
      v: 1,
      id: `control-${agentSessionId}-${action}`,
      type: "agent.control",
      payload: {
        action,
        agent_session_id: agentSessionId,
        project_id: null,
        backend: null,
        mode: null,
      },
    }),
  ),
  fc.record({ projectId: uuidArb, backend: fc.option(fc.constantFrom("KIRO_ACP", "DIRECT")) }).map(
    ({ projectId, backend }) => ({
      v: 1,
      id: `start-${projectId}`,
      type: "agent.control",
      payload: {
        action: "start",
        agent_session_id: null,
        project_id: projectId,
        backend,
        mode: null,
      },
    }),
  ),
  fc.record({ agentSessionId: uuidArb, mode: fc.string({ minLength: 1, maxLength: 16 }) }).map(
    ({ agentSessionId, mode }) => ({
      v: 1,
      id: `mode-${agentSessionId}`,
      type: "agent.control",
      payload: {
        action: "set_mode",
        agent_session_id: agentSessionId,
        project_id: null,
        backend: null,
        mode,
      },
    }),
  ),
) as fc.Arbitrary<AgentWireEnvelope>;

function eventEnvelope(
  sessionId: string,
  seq: number,
  event: AgentEvent,
): AgentWireEnvelope {
  return {
    v: 1,
    id: `agent-event-${sessionId}-${seq}`,
    type: "agent.event",
    payload: { agent_session_id: sessionId, seq, event },
  };
}

function applier(
  applied: AgentWireEnvelope[],
  subscriptions: AgentWireEnvelope[],
  withdrawn: string[],
): AgentEventApplier {
  return new AgentEventApplier({
    onEvent: (envelope: AgentWireEnvelope) => applied.push(envelope),
    onSubscribe: (envelope: AgentWireEnvelope) => subscriptions.push(envelope),
    onApprovalWithdrawn: (proposalId: string) => withdrawn.push(proposalId),
  });
}

describe("Property A2: agent wire envelope round-trip", () => {
  it("serializing then parsing every valid Req 6.2/6.3 envelope is identity", () => {
    fc.assert(
      fc.property(envelopeArb, (envelope) => {
        const encoded = serializeAgentEnvelope(envelope);
        expect(parseAgentEnvelope(encoded)).toStrictEqual(envelope);
      }),
      { seed: PROPERTY_SEED, numRuns: NUM_RUNS },
    );
  });

  it("rejects agent.control combinations that violate the action contract", () => {
    const invalid = [
      {
        action: "start",
        agent_session_id: "session-1",
        project_id: null,
        backend: null,
        mode: null,
      },
      {
        action: "cancel",
        agent_session_id: null,
        project_id: "project-1",
        backend: null,
        mode: null,
      },
      {
        action: "set_mode",
        agent_session_id: "session-1",
        project_id: null,
        backend: null,
        mode: null,
      },
    ];

    for (const payload of invalid) {
      const envelope = {
        v: 1,
        id: "invalid-control",
        type: "agent.control",
        payload,
      } as AgentWireEnvelope;
      expect(() => parseAgentEnvelope(JSON.stringify(envelope))).toThrow();
    }
  });
});

describe("Property A3: client applier ordering and replay", () => {
  it("applies an exact ordered suffix for every from_seq", () => {
    fc.assert(
      fc.property(
        uuidArb,
        fc.array(textArb, { minLength: 0, maxLength: 16 }),
        fc.integer({ min: 1, max: 17 }),
        (sessionId, chunks, requestedFrom) => {
          const events = chunks.map((text, index) =>
            eventEnvelope(sessionId, index + 1, {
              kind: "MESSAGE_CHUNK",
              payload: { text },
            }),
          );
          const fromSeq = Math.min(requestedFrom, events.length + 1);
          const applied: AgentWireEnvelope[] = [];
          const subscriptions: AgentWireEnvelope[] = [];
          const instance = applier(applied, subscriptions, []);

          for (const envelope of events.slice(0, fromSeq - 1)) instance.apply(envelope);
          for (const envelope of events.slice(fromSeq - 1)) instance.apply(envelope);

          expect(applied.map((item) => (item.payload as JsonRecord).seq)).toStrictEqual(
            events.map((item) => (item.payload as JsonRecord).seq),
          );
          expect(subscriptions).toHaveLength(0);
        },
      ),
      { seed: PROPERTY_SEED + 1, numRuns: NUM_RUNS },
    );
  });

  it("does not apply a gap and requests the missing per-session suffix", () => {
    fc.assert(
      fc.property(uuidArb, fc.integer({ min: 2, max: 50 }), (sessionId, gapSeq) => {
        const applied: AgentWireEnvelope[] = [];
        const subscriptions: AgentWireEnvelope[] = [];
        const instance = applier(applied, subscriptions, []);

        instance.apply(
          eventEnvelope(sessionId, gapSeq, {
            kind: "STATUS",
            payload: { status: "RUNNING" },
          }),
        );

        expect(applied).toHaveLength(0);
        expect(subscriptions).toHaveLength(1);
        expect(subscriptions[0]).toMatchObject({
          type: "agent.subscribe",
          payload: { agent_session_id: sessionId, from_seq: 1 },
        });
      }),
      { seed: PROPERTY_SEED + 2, numRuns: NUM_RUNS },
    );
  });

  it("requests only the missing suffix after an interleaved live gap", () => {
    fc.assert(
      fc.property(uuidArb, fc.integer({ min: 2, max: 50 }), (sessionId, missingSeq) => {
        const applied: AgentWireEnvelope[] = [];
        const subscriptions: AgentWireEnvelope[] = [];
        const instance = applier(applied, subscriptions, []);

        instance.apply(
          eventEnvelope(sessionId, 1, {
            kind: "STATUS",
            payload: { status: "RUNNING" },
          }),
        );
        instance.apply(
          eventEnvelope(sessionId, missingSeq + 1, {
            kind: "STATUS",
            payload: { status: "IDLE" },
          }),
        );

        expect(applied.map((item) => (item.payload as JsonRecord).seq)).toStrictEqual([1]);
        expect(subscriptions).toHaveLength(1);
        expect(subscriptions[0]).toMatchObject({
          type: "agent.subscribe",
          payload: { agent_session_id: sessionId, from_seq: 2 },
        });
      }),
      { seed: PROPERTY_SEED + 3, numRuns: NUM_RUNS },
    );
  });

  it("advances over merged_seq_to and applies the next event without a false gap", () => {
    const sessionId = "00000000-0000-4000-8000-000000000014";
    const applied: AgentWireEnvelope[] = [];
    const subscriptions: AgentWireEnvelope[] = [];
    const instance = applier(applied, subscriptions, []);

    instance.apply(
      eventEnvelope(sessionId, 1, {
        kind: "MESSAGE_CHUNK",
        payload: { text: "abc", merged_seq_to: 3 },
      }),
    );
    instance.apply(
      eventEnvelope(sessionId, 4, {
        kind: "STATUS",
        payload: { status: "IDLE" },
      }),
    );

    expect(applied).toHaveLength(2);
    expect(subscriptions).toHaveLength(0);
    expect((applied[1].payload as JsonRecord).seq).toBe(4);
  });

  it("withdraws an approval and removes it from the client approval surface", () => {
    const applied: AgentWireEnvelope[] = [];
    const subscriptions: AgentWireEnvelope[] = [];
    const withdrawn: string[] = [];
    const instance = applier(applied, subscriptions, withdrawn);
    const sessionId = "00000000-0000-4000-8000-000000000014";
    const proposalId = "00000000-0000-4000-8000-000000000099";

    instance.apply(
      eventEnvelope(sessionId, 1, {
        kind: "PERMISSION_REQUEST",
        payload: { proposal_id: proposalId, request_id: "request-1" },
      }),
    );
    instance.apply({
      v: 1,
      id: "withdrawn-1",
      type: "hitl.request.withdrawn",
      payload: { proposal_id: proposalId },
    });

    expect(withdrawn).toStrictEqual([proposalId]);
    expect(instance.pendingApprovals()).not.toContain(proposalId);
  });
});
