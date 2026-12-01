import type { ReactElement } from "react";
import { sessionStatusView } from "./status";

/** A coloured pill with a dot: green and pulsing while the agent works, amber when it needs you, and so on. */
export function StatusBadge({ status, hold = 0, onReview }: { status: string; hold?: number; onReview?: () => void }): ReactElement {
  const view = sessionStatusView(status, hold);
  if (hold > 0 && onReview !== undefined && view.label === "Review needed") {
    return (
      <button
        type="button"
        className="status-badge"
        data-testid="session-status"
        data-action="review"
        data-status={status}
        data-tone={view.tone}
        data-live="false"
        title={view.hint}
        onClick={onReview}
      >
        <span className="status-dot" aria-hidden="true" />
        {view.label}: open
      </button>
    );
  }
  return (
    <span
      className="status-badge"
      data-testid="session-status"
      data-status={status}
      data-tone={view.tone}
      data-live={view.live ? "true" : "false"}
      title={view.hint}
    >
      <span className="status-dot" aria-hidden="true" />
      {view.label}
    </span>
  );
}
