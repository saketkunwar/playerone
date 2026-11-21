// Where a link from a report or a brief lands on the audit page (design A28).
import type { RefTarget } from "../views/ref";

export type AuditTarget =
  | { kind: "turn"; turn: number }
  | { kind: "diff"; turn: number; path: string }
  | { kind: "check"; checkRunId: string }
  | { kind: "ledger"; turn: number; id: string };

/** The audit page a ref opens: its session and, when the ref is exact enough, the item to open there. */
export function auditPlace(target: RefTarget): { sessionId: string; target?: AuditTarget } | null {
  switch (target.kind) {
    case "session":
      return { sessionId: target.sessionId };
    case "turn":
      return { sessionId: target.sessionId, target: { kind: "turn", turn: target.turn } };
    case "diff":
      return { sessionId: target.sessionId, target: { kind: "diff", turn: target.turn, path: target.path } };
    case "check":
      return { sessionId: target.sessionId, target: { kind: "check", checkRunId: target.checkRunId } };
    case "ledger":
      return { sessionId: target.sessionId, target: { kind: "ledger", turn: target.turn, id: target.id } };
    case "claim":
      return null; // a claim opens through its CSP, not through a session
  }
}

/** One line that says what a link opened. */
export function describeTarget(target: AuditTarget): string {
  switch (target.kind) {
    case "turn":
      return `turn ${String(target.turn)}`;
    case "diff":
      return `file ${target.path} in turn ${String(target.turn)}`;
    case "check":
      return `check run ${target.checkRunId}`;
    case "ledger":
      return `entry ${target.id} in turn ${String(target.turn)}`;
  }
}
