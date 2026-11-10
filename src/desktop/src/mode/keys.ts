// GLANCEABLE_DESKTOP keyboard rules (Req 22.9, 22.10, 22.11).
import type { RenderCell } from "../compiler/registry";
import { PIN_REQUEST_TYPE, tapApproval, type SendFn } from "../wire/answers";

export interface AwaitingProposal {
  proposalId: string;
  riskTier: "LOW" | "MEDIUM" | "HIGH_CRITICAL" | string;
}

export interface KeyTarget {
  tagName?: string;
  type?: string;
  isContentEditable?: boolean;
}

export interface KeyContext {
  cell: RenderCell;
  awaiting: AwaitingProposal | null;
  /** Message id of the currently displayed CSP, for the pin request. */
  messageId: string | null;
}

const NON_TEXT_INPUT = new Set(["checkbox", "radio", "button", "submit", "reset", "range", "color", "file", "image"]);

export function isTextEntry(t: KeyTarget | null | undefined): boolean {
  if (!t) return false;
  if (t.isContentEditable === true) return true;
  const tag = (t.tagName ?? "").toUpperCase();
  if (tag === "TEXTAREA" || tag === "SELECT") return true;
  if (tag === "INPUT") return !NON_TEXT_INPUT.has((t.type ?? "text").toLowerCase());
  return false;
}

export type KeyAction =
  | { kind: "APPROVE_TAP"; proposalId: string }
  | { kind: "PIN"; messageId: string }
  | { kind: "NONE" };

const NONE: KeyAction = { kind: "NONE" };

/** Pure decision for one keypress. */
export function decideKey(key: string, target: KeyTarget | null | undefined, ctx: KeyContext): KeyAction {
  if (ctx.cell !== "GLANCEABLE_DESKTOP" || isTextEntry(target)) return NONE;
  if (key === " " || key === "Space" || key === "Spacebar") {
    const a = ctx.awaiting;
    if (a === null || (a.riskTier !== "LOW" && a.riskTier !== "MEDIUM")) return NONE; // Req 22.11
    return { kind: "APPROVE_TAP", proposalId: a.proposalId };
  }
  if ((key === "p" || key === "P") && ctx.messageId !== null) return { kind: "PIN", messageId: ctx.messageId };
  return NONE;
}

/** Applies key decisions; each proposal is approved at most once (single execution). */
export class KeyHandler {
  private readonly approved = new Set<string>();
  constructor(private readonly send: SendFn) {}

  /** Returns true if the keypress was handled (the caller should preventDefault). */
  handle(key: string, target: KeyTarget | null | undefined, ctx: KeyContext): boolean {
    const action = decideKey(key, target, ctx);
    if (action.kind === "APPROVE_TAP") {
      if (this.approved.has(action.proposalId)) return true;
      this.approved.add(action.proposalId);
      void this.send("hitl.answer", tapApproval(action.proposalId)).catch(() => undefined);
      return true;
    }
    if (action.kind === "PIN") {
      void this.send(PIN_REQUEST_TYPE, { message_id: action.messageId }).catch(() => undefined);
      return true;
    }
    return false;
  }
}
