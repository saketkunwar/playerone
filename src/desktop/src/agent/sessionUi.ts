/** Pure helpers for the desktop session view (Req 9.12, 14.2, 18.7, 26.10). */
import type { ViewAction } from "../views";

export interface SideBySide {
  before: string;
  after: string;
}

/** Split a unified diff into the before pane (context and removed lines) and the after pane (context and added). */
export function splitUnifiedDiff(diff: string): SideBySide {
  const before: string[] = [];
  const after: string[] = [];
  for (const line of diff.split("\n")) {
    if (line.startsWith("---") || line.startsWith("+++") || line.startsWith("@@")) continue;
    if (line.startsWith("-")) before.push(line.slice(1));
    else if (line.startsWith("+")) after.push(line.slice(1));
    else {
      const ctx = line.startsWith(" ") ? line.slice(1) : line;
      before.push(ctx);
      after.push(ctx);
    }
  }
  return { before: before.join("\n"), after: after.join("\n") };
}

export interface SessionCapabilities {
  usage: boolean;
  modes: boolean;
  available_modes: readonly string[];
  /** True only when the backend advertises a compaction method (Req 18.7). */
  compaction: boolean;
  /** True only when a run-check message exists on the wire. None does yet, so the app passes false (Req 2.8). */
  runCheck?: boolean;
  /** True only when the backend advertises session resume (Req 2.8). */
  resume?: boolean;
}

export interface SessionActions {
  stop: () => void;
  stopAndClear: () => void;
  setMode: (mode: string) => void;
  runCheck: (command: string) => void;
  compact: () => void;
  openTurn: (turnId: string) => void;
  /** Opens the audit page at the target of any other link of a view (a file, a ledger entry, a claim). */
  open?: (action: ViewAction) => void;
  resume?: () => void;
}

/** Statuses from which a session can be resumed. */
export const RESUMABLE_STATUSES: readonly string[] = ["INTERRUPTED", "SUSPENDED", "STALLED"];
/** Statuses in which a session takes no prompt (Req 4). */
export const TERMINAL_STATUSES: readonly string[] = ["CLOSED", "FAILED"];

/** Route a Summary-tab action. RUN_CHECK runs the check; OPEN_TURN and, when the page can, the other links open the audit page. */
export function dispatchViewAction(
  action: ViewAction,
  actions: Pick<SessionActions, "runCheck" | "openTurn" | "open">,
): boolean {
  if (action.kind === "RUN_CHECK") {
    actions.runCheck(action.ref);
    return true;
  }
  if (action.kind === "OPEN_TURN") {
    actions.openTurn(action.ref);
    return true;
  }
  if (actions.open !== undefined && (action.kind === "OPEN_DIFF" || action.kind === "OPEN_LEDGER" || action.kind === "OPEN_CLAIM")) {
    actions.open(action);
    return true;
  }
  return false;
}

export const SUMMARY_TEMPLATE_ID = "session_summary";
export const BRIEF_TEMPLATE_ID = "session_brief";

function viewUrl(sessionId: string, templateId: string): string {
  return `/api/agent/sessions/${encodeURIComponent(sessionId)}/views/${templateId}`;
}

export function summaryUrl(sessionId: string): string {
  return viewUrl(sessionId, SUMMARY_TEMPLATE_ID);
}

export function briefUrl(sessionId: string): string {
  return viewUrl(sessionId, BRIEF_TEMPLATE_ID);
}
