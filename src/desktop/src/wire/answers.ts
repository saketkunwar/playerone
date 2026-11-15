// Outbound message builders for hitl.answer and the pin request (Req 22.7, 22.9, 22.10).
import type { Surface } from "../compiler/csp";

export type ApprovalMethod = Extract<Surface, "TAP" | "DESKTOP_DIFF">;

export interface HitlAnswerPayload extends Record<string, unknown> {
  proposal_id: string;
  decision: "APPROVE";
  surface: ApprovalMethod;
  confirmation_step: 1 | 2;
}

/** Confirm click in the split diff modal: DESKTOP_DIFF, confirmation_step 2 (explicit confirm). */
export function diffApproval(proposalId: string): HitlAnswerPayload {
  return { proposal_id: proposalId, decision: "APPROVE", surface: "DESKTOP_DIFF", confirmation_step: 2 };
}

/** Spacebar approval of a LOW or MEDIUM proposal: TAP, confirmation_step 1. */
export function tapApproval(proposalId: string): HitlAnswerPayload {
  return { proposal_id: proposalId, decision: "APPROVE", surface: "TAP", confirmation_step: 1 };
}

/** Sender seam: `WireSession.send` satisfies it. */
export type SendFn = (type: string, payload: Record<string, unknown>) => Promise<unknown>;

/** Wire type for a "Pin for Desk" request (Req 14.5); backend `LedgerPin` in bridge/events.py. */
export const PIN_REQUEST_TYPE = "ledger.pin";
/** Wire type for marking a ledger entry resolved (Req 14.10); backend `LedgerResolve`. */
export const RESOLVE_REQUEST_TYPE = "ledger.resolve";

export function pinRequest(messageId: string): Record<string, unknown> {
  return { message_id: messageId };
}

export function resolveRequest(entryId: string): Record<string, unknown> {
  return { entry_id: entryId };
}

export interface HitlDeclinePayload extends Record<string, unknown> {
  proposal_id: string;
  decision: "DECLINE";
  surface: "TAP";
  confirmation_step: 1;
}

/** Decline control of an approval card: TAP, confirmation_step 1 (a decline needs no second step). */
export function declineAnswer(proposalId: string): HitlDeclinePayload {
  return { proposal_id: proposalId, decision: "DECLINE", surface: "TAP", confirmation_step: 1 };
}

/** Wire payload of `agent.prompt` (backend `AgentPrompt`). */
export function promptRequest(agentSessionId: string, text: string): Record<string, unknown> {
  return { agent_session_id: agentSessionId, text, input: "TEXT" };
}

/** Wire payload of `agent.control` for an existing session. */
export function controlRequest(
  action: "cancel" | "cancel_and_clear" | "set_mode" | "resume" | "close",
  agentSessionId: string,
  mode?: string,
): Record<string, unknown> {
  return { action, agent_session_id: agentSessionId, project_id: null, backend: null, mode: mode ?? null };
}

/** Wire payload of `agent.control` that starts a session in a Project. */
export function startRequest(projectId: string, backend: string | null = null): Record<string, unknown> {
  return { action: "start", agent_session_id: null, project_id: projectId, backend, mode: null };
}
