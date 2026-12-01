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

/** Open UNGATED_ACTION entries grouped by agent session, oldest first. */
export function openUngatedBySession(entries: readonly LedgerEntryView[]): Map<string, LedgerEntryView[]> {
  const out = new Map<string, LedgerEntryView[]>();
  for (const e of ungatedEntries(entries)) {
    if (e.status !== "PINNED_UNRESOLVED" || e.agent_session_id === null) continue;
    const list = out.get(e.agent_session_id) ?? [];
    list.push(e);
    out.set(e.agent_session_id, list);
  }
  for (const list of out.values()) list.sort((a, b) => a.created_at - b.created_at);
  return out;
}

/** The prompt sent by "Ask the agent to undo". */
export function undoPrompt(commands: readonly string[]): string {
  const list = commands.length > 0 ? commands.map((c) => `- ${c}`).join("\n") : "- the actions that ran without approval";
  return `You ran these without my approval:\n${list}\nUndo what they changed in the project, tell me what you undid, and ask me before running anything like this again.`;
}

/**
 * The review box at the top of a session page. The actions already ran, so there is nothing to approve:
 * the person either accepts them or asks the agent to undo them. Both close the review.
 */
export function SessionReviewPanel(props: {
  entries: readonly LedgerEntryView[];
  /** Commands the agent ran without approval, from the session facts. */
  commands: readonly string[];
  onResolve: (entryId: string) => void;
  /** Sends a prompt to the session; without it there is no undo button. */
  onPrompt?: (text: string) => void;
}): ReactElement | null {
  const { entries, commands, onResolve, onPrompt } = props;
  if (entries.length === 0) return null;
  const n = entries.length === 1 ? "1 action" : `${String(entries.length)} actions`;
  const resolveAll = (): void => { for (const e of entries) onResolve(e.entry_id); };
  return (
    <section className="review-panel" role="alert" aria-label="Review needed" data-testid="session-review" id="session-review">
      <h2>Review needed: the agent ran {n} without asking you</h2>
      <p>
        {entries.length === 1 ? "This has" : "These have"} already run, so there is nothing to approve or decline. Read what ran,
        then pick one:
      </p>
      <pre data-testid="review-commands">{commands.length > 0 ? commands.join("\n") : "(the command text was not recorded)"}</pre>
      <div className="review-actions">
        <button type="button" className="review-all" data-action="resolve-all" onClick={resolveAll}>
          It is fine, carry on
        </button>
        {onPrompt !== undefined && (
          <button
            type="button"
            className="review-undo"
            data-action="undo-ungated"
            onClick={() => { resolveAll(); onPrompt(undoPrompt(commands)); }}
          >
            Ask the agent to undo it
          </button>
        )}
      </div>
      <p className="review-help">
        To stop this happening, open the project, press Edit, and in Approval mode pick one that asks first, or add the command to the
        allowed list.
      </p>
    </section>
  );
}
