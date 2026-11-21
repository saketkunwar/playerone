/**
 * The target of a link in a report or a brief (design A28, Property A40).
 *
 * A ref has a grammar that depends on its kind. Session ids and message ids contain no colon.
 *
 *   TURN       `<session>:<turn>`
 *   CHECK_RUN  `<session>:<check run id>`
 *   WORK_DIFF  `<session>:<turn>:<path>`        the path may contain colons
 *   LEDGER     `<session>:<turn>:<id>`          an approval request key or an ungated action
 *              `<session>`                      the session itself (a crashed session)
 *   CSP        `<message id>#<claim index>`
 *
 * Stored reports made before design A28 hold refs of the same shapes plus a bare ledger id and
 * `<session>:<id>`; those open the session's audit page without a more exact target.
 */
import type { ViewAction, ViewRefKind } from "./types";

export type RefTarget =
  | { kind: "session"; sessionId: string }
  | { kind: "turn"; sessionId: string; turn: number }
  | { kind: "diff"; sessionId: string; turn: number; path: string }
  | { kind: "check"; sessionId: string; checkRunId: string }
  | { kind: "ledger"; sessionId: string; turn: number; id: string }
  | { kind: "claim"; messageId: string; index: number };

const ACTION_REF: Record<ViewAction["kind"], ViewRefKind> = {
  OPEN_TURN: "TURN",
  OPEN_SPAN: "SPAN",
  OPEN_DIFF: "WORK_DIFF",
  RUN_CHECK: "CHECK_RUN",
  OPEN_LEDGER: "LEDGER",
  OPEN_CLAIM: "CSP",
};

const COUNT = /^(0|[1-9][0-9]*)$/;
const toCount = (text: string | undefined): number | null => (text !== undefined && COUNT.test(text) ? Number(text) : null);

/** Split at the first `n` colons. The last part keeps any further colons. */
function split(id: string, n: number): string[] {
  const parts: string[] = [];
  let rest = id;
  for (let i = 0; i < n; i++) {
    const at = rest.indexOf(":");
    if (at < 0) break;
    parts.push(rest.slice(0, at));
    rest = rest.slice(at + 1);
  }
  parts.push(rest);
  return parts;
}

export function parseRef(kind: ViewRefKind, id: string): RefTarget | null {
  switch (kind) {
    case "TURN": {
      const [sessionId, turn] = split(id, 1);
      const n = toCount(turn);
      return sessionId !== undefined && sessionId !== "" && n !== null ? { kind: "turn", sessionId, turn: n } : null;
    }
    case "WORK_DIFF": {
      const [sessionId, turn, path] = split(id, 2);
      const n = toCount(turn);
      return sessionId !== undefined && sessionId !== "" && n !== null && path !== undefined && path !== ""
        ? { kind: "diff", sessionId, turn: n, path }
        : null;
    }
    case "CHECK_RUN": {
      const [sessionId, checkRunId] = split(id, 1);
      return sessionId !== undefined && sessionId !== "" && checkRunId !== undefined && checkRunId !== ""
        ? { kind: "check", sessionId, checkRunId }
        : null;
    }
    case "LEDGER": {
      if (id === "") return null;
      const [sessionId, turn, rest] = split(id, 2);
      const n = toCount(turn);
      if (sessionId === undefined || sessionId === "") return null;
      if (n !== null && rest !== undefined && rest !== "") return { kind: "ledger", sessionId, turn: n, id: rest };
      return { kind: "session", sessionId: split(id, 1)[0] ?? id }; // a bare session id, or an old two-part id
    }
    case "CSP": {
      const at = id.lastIndexOf("#");
      const index = at < 0 ? null : toCount(id.slice(at + 1));
      return at > 0 && index !== null ? { kind: "claim", messageId: id.slice(0, at), index } : null;
    }
    case "SPAN":
      return null; // no report entry carries a span ref yet
  }
}

export function formatRef(target: RefTarget): { kind: ViewRefKind; id: string } {
  switch (target.kind) {
    case "session":
      return { kind: "LEDGER", id: target.sessionId };
    case "turn":
      return { kind: "TURN", id: `${target.sessionId}:${String(target.turn)}` };
    case "diff":
      return { kind: "WORK_DIFF", id: `${target.sessionId}:${String(target.turn)}:${target.path}` };
    case "check":
      return { kind: "CHECK_RUN", id: `${target.sessionId}:${target.checkRunId}` };
    case "ledger":
      return { kind: "LEDGER", id: `${target.sessionId}:${String(target.turn)}:${target.id}` };
    case "claim":
      return { kind: "CSP", id: `${target.messageId}#${String(target.index)}` };
  }
}

/** The kind of ref that an action's `ref` string belongs to. */
export function refKindOf(action: Pick<ViewAction, "kind">): ViewRefKind {
  return ACTION_REF[action.kind];
}

export function targetOfAction(action: ViewAction): RefTarget | null {
  return parseRef(refKindOf(action), action.ref);
}

/** The session a target belongs to, when it names one. */
export function sessionOfTarget(target: RefTarget): string | null {
  return target.kind === "claim" ? null : target.sessionId;
}
