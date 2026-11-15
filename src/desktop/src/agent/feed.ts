/**
 * Feeds wire envelopes to the agent reducer in order. Wraps the existing `AgentEventApplier`
 * (Req 6.6): a gap in `agent.event` sequence numbers sends one `agent.subscribe`; a reconnect
 * subscribes again from the last applied event.
 */
import type { Envelope } from "../wire";
import { AgentEventApplier } from "./wire";
import type { AgentWireEnvelope } from "./wire";

export type FeedSend = (type: string, payload: Record<string, unknown>) => Promise<unknown>;

export class AgentFeed {
  private readonly applier: AgentEventApplier;
  private readonly subscribed = new Set<string>();
  private expectStart = false;
  private wasConnected = false;

  constructor(
    private readonly send: FeedSend,
    private readonly deliver: (env: Envelope) => void,
  ) {
    this.applier = new AgentEventApplier({
      onEvent: (e) => {
        this.deliver(e as Envelope);
      },
      onSubscribe: (e) => {
        void this.send(e.type, e.payload).catch(() => undefined);
      },
      onApprovalWithdrawn: () => undefined,
    });
  }

  /** The next new `agent.session` is the reply to a start of this client, which the backend subscribes (W3). */
  expectOwnStart(): void {
    this.expectStart = true;
  }

  isSubscribed(sessionId: string): boolean {
    return this.subscribed.has(sessionId);
  }

  lastApplied(sessionId: string): number {
    return this.applier.lastApplied(sessionId);
  }

  /** Subscribe to a session this client has not subscribed to yet, from its first event. */
  open(sessionId: string): void {
    if (this.subscribed.has(sessionId)) return;
    this.subscribed.add(sessionId);
    void this.send("agent.subscribe", { agent_session_id: sessionId, from_seq: this.applier.lastApplied(sessionId) + 1 }).catch(
      () => undefined,
    );
  }

  onConnection(connected: boolean): void {
    if (connected && this.wasConnected) {
      for (const id of this.subscribed) {
        void this.send("agent.subscribe", { agent_session_id: id, from_seq: this.applier.lastApplied(id) + 1 }).catch(() => undefined);
      }
    }
    if (connected) this.wasConnected = true;
  }

  onEnvelope(env: Envelope): void {
    switch (env.type) {
      case "agent.event": {
        const id = env.payload["agent_session_id"];
        if (typeof id === "string") this.subscribed.add(id);
        this.applier.apply(env as AgentWireEnvelope);
        return;
      }
      case "agent.session": {
        const s = env.payload["session"];
        const id = typeof s === "object" && s !== null ? (s as Record<string, unknown>)["agent_session_id"] : undefined;
        if (this.expectStart && typeof id === "string" && !this.subscribed.has(id)) {
          this.expectStart = false;
          this.subscribed.add(id);
        }
        this.deliver(env);
        return;
      }
      case "hitl.request":
      case "hitl.request.withdrawn":
        this.applier.apply(env as AgentWireEnvelope);
        this.deliver(env);
        return;
      case "notice":
        this.expectStart = false; // a refused start gets a notice and no session
        this.deliver(env);
        return;
      default:
        this.deliver(env);
    }
  }
}
