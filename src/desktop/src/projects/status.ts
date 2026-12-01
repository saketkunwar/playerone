/** How a session status is shown: one label and one colour for every screen of the desk. */

export type StatusTone = "working" | "attention" | "done" | "warning" | "sleeping" | "failed" | "closed";

export interface StatusView {
  /** Short text on the badge. */
  label: string;
  tone: StatusTone;
  /** True while the agent is doing something, so the badge can pulse. */
  live: boolean;
  /** One sentence for a tooltip: what this status means and what to do. */
  hint: string;
}

const VIEWS: Readonly<Record<string, StatusView>> = {
  STARTING: { label: "Starting", tone: "working", live: true, hint: "The agent is starting." },
  RUNNING: { label: "Working", tone: "working", live: true, hint: "The agent is working on your prompt." },
  WAITING_ON_USER: { label: "Needs you", tone: "attention", live: true, hint: "The agent is waiting for you to approve or answer something." },
  IDLE: { label: "Finished", tone: "done", live: false, hint: "The agent finished its turn. You can send another prompt." },
  STALLED: { label: "Stalled", tone: "warning", live: false, hint: "The agent has gone quiet. It may still finish; Stop or Resume if it does not." },
  INTERRUPTED: { label: "Interrupted", tone: "warning", live: false, hint: "The session was cut off, for example by a restart. Resume it to go on." },
  SUSPENDED: { label: "Sleeping", tone: "sleeping", live: false, hint: "The agent process is stopped to save memory. A new prompt wakes it." },
  FAILED: { label: "Failed", tone: "failed", live: false, hint: "The session failed. Start a new one." },
  CLOSED: { label: "Closed", tone: "closed", live: false, hint: "The session was closed." },
};

/** The view of a raw status. A session with an open hold shows "Review needed" whenever it is not working. */
export function sessionStatusView(status: string, hold = 0): StatusView {
  const known = VIEWS[status] ?? { label: status === "" ? "Unknown" : status, tone: "sleeping" as const, live: false, hint: `Status ${status}.` };
  if (hold > 0 && !known.live && known.tone !== "failed" && known.tone !== "closed") {
    const n = hold === 1 ? "1 action" : `${String(hold)} actions`;
    return {
      label: "Review needed",
      tone: "attention",
      live: false,
      hint: `The agent ran ${n} without your approval. Open the session to see it and mark it reviewed.`,
    };
  }
  return known;
}
