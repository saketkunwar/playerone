import { controlRequest } from "../wire/answers";
import type { SendFn } from "../wire/answers";
import type { ViewAction } from "../views";
import type { SessionActions } from "./sessionUi";

/** Notice shown when a Summary-tab action needs a wire message the backend does not have (Req 2.8). */
export const RUN_CHECK_UNAVAILABLE = "RUN_CHECK_UNAVAILABLE";

/** Session controls as `agent.control` messages. Run check and compaction have no wire message, so they only notify. */
export function sessionActionsFor(args: {
  sessionId: string;
  send: SendFn;
  notify: (text: string | null) => void;
  /** Opens the audit page at a link of a view. Without it the links of the Summary tab do nothing. */
  open?: (action: ViewAction) => void;
}): SessionActions {
  const { sessionId, send, notify } = args;
  const control = (action: "cancel" | "cancel_and_clear" | "set_mode" | "resume", mode?: string): void => {
    void send("agent.control", controlRequest(action, sessionId, mode)).catch(() => undefined);
  };
  return {
    stop: () => { control("cancel"); },
    stopAndClear: () => { control("cancel_and_clear"); },
    setMode: (mode) => { control("set_mode", mode); },
    resume: () => { control("resume"); },
    runCheck: () => { notify(RUN_CHECK_UNAVAILABLE); },
    compact: () => { notify("COMPACT_UNAVAILABLE"); },
    openTurn: (turnId) => { args.open?.({ kind: "OPEN_TURN", ref: turnId }); },
    ...(args.open !== undefined ? { open: args.open } : {}),
  };
}
