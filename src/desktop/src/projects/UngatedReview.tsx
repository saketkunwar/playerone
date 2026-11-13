import type { ReactElement } from "react";
import type { LedgerEntryView } from "../ledger/entries";

export interface UngatedReviewProps {
  entries: readonly LedgerEntryView[];
  onResolve: (entryId: string) => void;
}

/** UNGATED_ACTION entries of a session; a suspended session resumes once all are resolved (Req 10.4). */
export function ungatedEntries(entries: readonly LedgerEntryView[]): LedgerEntryView[] {
  return entries.filter((e) => e.defer_reason === "UNGATED_ACTION");
}

export function UngatedReview({ entries, onResolve }: UngatedReviewProps): ReactElement {
  const all = ungatedEntries(entries);
  const open = all.filter((e) => e.status === "PINNED_UNRESOLVED");
  return (
    <section aria-label="Ungated actions" data-testid="ungated-review">
      <h2>Ungated actions</h2>
      {open.length > 0 && (
        <p role="alert" data-testid="ungated-suspended">
          {open.length} unresolved. No further prompt is sent to this session until all are resolved.
        </p>
      )}
      {all.length === 0 && <p>No ungated actions.</p>}
      <ul>
        {all.map((e) => (
          <li key={e.entry_id} data-entry-id={e.entry_id} data-status={e.status}>
            {e.bluf_headline} <span data-testid="ungated-status">{e.status}</span>
            {e.status === "PINNED_UNRESOLVED" && (
              <button type="button" data-action="resolve" onClick={() => { onResolve(e.entry_id); }}>
                Mark resolved
              </button>
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}
