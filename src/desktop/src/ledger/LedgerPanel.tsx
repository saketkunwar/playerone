import type { ReactElement } from "react";
import type { LedgerEntryView } from "./entries";

export interface LedgerPanelProps {
  entries: readonly LedgerEntryView[];
  /** Called with the entry id when the user marks an entry resolved (Req 14.10). */
  onResolve?: (entryId: string) => void;
}

export function LedgerPanel({ entries, onResolve }: LedgerPanelProps): ReactElement {
  return (
    <aside className="ledger-panel" aria-label="Continuity ledger">
      <ol>
        {entries.map((e) => (
          <li key={e.entry_id} data-entry-id={e.entry_id} data-status={e.status} data-defer-reason={e.defer_reason ?? ""}>
            <span className="ledger-headline">{e.bluf_headline}</span>
            <span className="ledger-status">{e.status}</span>
            {e.status === "PINNED_UNRESOLVED" && onResolve !== undefined && (
              <button
                type="button"
                data-action="resolve"
                aria-label={`Mark resolved: ${e.bluf_headline || e.entry_id}`}
                onClick={() => {
                  onResolve(e.entry_id);
                }}
              >
                Mark resolved
              </button>
            )}
          </li>
        ))}
      </ol>
    </aside>
  );
}
