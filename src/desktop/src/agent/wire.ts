/** Agent events on the Wire_Protocol (Req 6): payload models, parser and per-session applier. */

export interface AgentWireEnvelope {
  v: number;
  id: string;
  type: string;
  ts?: number;
  payload: Record<string, unknown>;
}

export type AgentControlAction =
  | "start"
  | "cancel"
  | "cancel_and_clear"
  | "resume"
  | "close"
  | "set_mode";

export interface AgentEventBody {
  kind: string;
  payload: Record<string, unknown>;
}

export interface AgentEventPayload {
  agent_session_id: string;
  seq: number;
  event: AgentEventBody;
}

type Rec = Record<string, unknown>;

function isRec(value: unknown): value is Rec {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}
function isStr(value: unknown): value is string {
  return typeof value === "string" && value.length > 0;
}
function isInt(value: unknown, min: number): value is number {
  return typeof value === "number" && Number.isInteger(value) && value >= min;
}

const CONTROL_ACTIONS = new Set(["start", "cancel", "cancel_and_clear", "resume", "close", "set_mode"]);

function controlValid(p: Rec): boolean {
  const action = p.action;
  if (typeof action !== "string" || !CONTROL_ACTIONS.has(action)) return false;
  const session = p.agent_session_id ?? null;
  const project = p.project_id ?? null;
  const mode = p.mode ?? null;
  if (action === "start") return isStr(project) && session === null;
  if (!isStr(session)) return false;
  if (action === "set_mode") return isStr(mode);
  return true;
}

/** Shape check of the agent payloads of Req 6.2 and 6.3. Unknown types pass through. */
export function agentPayloadValid(type: string, p: Rec): boolean {
  switch (type) {
    case "agent.session":
      return isRec(p.session);
    case "agent.event":
      return (
        isStr(p.agent_session_id) &&
        isInt(p.seq, 1) &&
        isRec(p.event) &&
        isStr(p.event.kind) &&
        isRec(p.event.payload)
      );
    case "agent.facts":
      return isStr(p.agent_session_id) && isInt(p.turn_index, 0) && Array.isArray(p.facts);
    case "desk.open":
    case "desk.open.request":
      return isStr(p.agent_session_id) && isInt(p.turn_index, 0);
    case "agent.prompt":
      return (
        isStr(p.agent_session_id) &&
        typeof p.text === "string" &&
        (p.input === "TEXT" || p.input === "VOICE")
      );
    case "agent.subscribe":
      return isStr(p.agent_session_id) && isInt(p.from_seq, 1);
    case "agent.control":
      return controlValid(p);
    case "hitl.request":
      // Req 6.4: message_id may be null only for an agent request, which carries agent_session_id.
      if (p.agent_session_id !== undefined && p.agent_session_id !== null && !isStr(p.agent_session_id)) return false;
      if (p.action !== undefined && p.action !== null && !isStr(p.action)) return false;
      return p.message_id !== null || isStr(p.agent_session_id);
    case "hitl.request.withdrawn":
      return isStr(p.proposal_id);
    default:
      return true;
  }
}

export function serializeAgentEnvelope(envelope: AgentWireEnvelope): string {
  return JSON.stringify(envelope);
}

/** Parse and validate a frame. Throws Error when it is not a valid envelope. */
export function parseAgentEnvelope(raw: string): AgentWireEnvelope {
  const data: unknown = JSON.parse(raw);
  if (!isRec(data)) throw new Error("envelope must be an object");
  const { v, id, type, ts, payload } = data;
  if (!isInt(v, 0)) throw new Error("invalid v");
  if (!isStr(id)) throw new Error("invalid id");
  if (typeof type !== "string" || type.length < 1 || type.length > 64) throw new Error("invalid type");
  if (ts !== undefined && !isInt(ts, 0)) throw new Error("invalid ts");
  if (!isRec(payload)) throw new Error("invalid payload");
  if (!agentPayloadValid(type, payload)) throw new Error(`invalid ${type} payload`);
  return data as unknown as AgentWireEnvelope;
}

export interface AgentEventApplierHandlers {
  onEvent: (envelope: AgentWireEnvelope) => void;
  onSubscribe: (envelope: AgentWireEnvelope) => void;
  onApprovalWithdrawn: (proposalId: string) => void;
}

function newId(): string {
  return globalThis.crypto.randomUUID();
}

/** Applies agent.event envelopes in per-session order; a gap triggers agent.subscribe (Req 6.6). */
export class AgentEventApplier {
  private readonly cursors = new Map<string, number>();
  private readonly pending = new Set<string>();
  /** Per session: the `from_seq` already requested for the current gap, and the seqs seen past it. */
  private readonly gaps = new Map<string, { from: number; seen: Set<number> }>();

  constructor(private readonly handlers: AgentEventApplierHandlers) {}

  lastApplied(sessionId: string): number {
    return this.cursors.get(sessionId) ?? 0;
  }

  pendingApprovals(): string[] {
    return [...this.pending];
  }

  /** Remove an approval that this client answered itself. */
  resolve(proposalId: string): void {
    this.pending.delete(proposalId);
  }

  apply(envelope: AgentWireEnvelope): void {
    const p = envelope.payload;
    if (envelope.type === "agent.event") this.applyEvent(envelope);
    else if (envelope.type === "hitl.request") {
      if (isStr(p.agent_session_id) && isStr(p.proposal_id)) this.pending.add(p.proposal_id);
    } else if (envelope.type === "hitl.request.withdrawn") {
      if (isStr(p.proposal_id)) {
        this.pending.delete(p.proposal_id);
        this.handlers.onApprovalWithdrawn(p.proposal_id);
      }
    }
  }

  private applyEvent(envelope: AgentWireEnvelope): void {
    const p = envelope.payload;
    if (!agentPayloadValid("agent.event", p)) return;
    const sessionId = p.agent_session_id as string;
    const seq = p.seq as number;
    const event = p.event as Rec;
    const last = this.lastApplied(sessionId);
    if (seq <= last) return;
    if (seq > last + 1) {
      const gap = this.gaps.get(sessionId);
      if (gap === undefined || gap.from !== last + 1) {
        // Ask once per gap; later events past the same gap wait for that replay.
        this.gaps.set(sessionId, { from: last + 1, seen: new Set([seq]) });
        this.handlers.onSubscribe({
          v: envelope.v,
          id: newId(),
          type: "agent.subscribe",
          payload: { agent_session_id: sessionId, from_seq: last + 1 },
        });
        return;
      }
      if (!gap.seen.has(seq)) {
        gap.seen.add(seq);
        return;
      }
      // The replay sent this event again without the missing ones: the backend has no record
      // of them, so step over the hole instead of asking again forever.
    }
    this.gaps.delete(sessionId);
    const body = event.payload as Rec;
    const mergedTo = body.merged_seq_to;
    this.cursors.set(sessionId, isInt(mergedTo, seq) ? mergedTo : seq);
    if (event.kind === "PERMISSION_REQUEST" && isStr(body.proposal_id)) {
      this.pending.add(body.proposal_id);
    }
    this.handlers.onEvent(envelope);
  }
}
