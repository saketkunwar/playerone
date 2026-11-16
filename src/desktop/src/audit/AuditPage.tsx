// Audit navigation (design A16, Req 17.4): ledger entry to CSP, claim to span, span to snapshot bytes,
// and Agent_Action to its decision and the Work_Diff entry hash. Everything is read from stored data.
import { useEffect, useState } from "react";
import type { ReactElement } from "react";
import type { AuditApi, AuditCsp, AuditIndex, AuditSpan, AuditTurn, DiffEntry, ExportResult } from "./api";

const message = (e: unknown): string => (e instanceof Error ? e.message : "request failed");

function EntryHash({ entry }: { entry: DiffEntry }): ReactElement {
  return (
    <li data-testid="diff-entry">
      {entry.path} ({entry.change}) <code data-testid="diff-hash">{entry.entry_sha256}</code>
    </li>
  );
}

function saveZip(api: AuditApi, exported: ExportResult): void {
  void api.download(exported.download).then((blob) => {
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${exported.bundle}.zip`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  });
}

export function TurnAudit({ turn }: { turn: AuditTurn }): ReactElement {
  return (
    <div data-testid="turn-audit">
      <p>
        Turn {turn.turn_index}: {turn.line_count} record lines, hash <code>{turn.record_sha256}</code>
      </p>
      <h4>Actions</h4>
      {turn.actions.length === 0 && <p>No actions.</p>}
      <ul>
        {turn.actions.map((a, i) => (
          <li key={i} data-testid="audit-action">
            <span>{a.action_kind}</span> {a.summary}: <strong data-testid="decision">{a.outcome}</strong>
            {a.permission !== null && (
              <span data-testid="permission">
                {" "}
                (request {a.permission.request_id}, {a.permission.surface}, {a.permission.option_kind})
              </span>
            )}
            <ul>{a.diff_entries.map((e) => <EntryHash key={e.entry_sha256} entry={e} />)}</ul>
          </li>
        ))}
      </ul>
      <h4>Work diff</h4>
      {!turn.diff_available && <p>The work diff is not available.</p>}
      <ul>{turn.diff_entries.map((e) => <EntryHash key={e.entry_sha256} entry={e} />)}</ul>
    </div>
  );
}

function CspAudit({ csp, api }: { csp: AuditCsp; api: AuditApi }): ReactElement {
  const [shown, setShown] = useState<{ span: AuditSpan; bytes: string } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const open = (span: AuditSpan): void => {
    setError(null);
    if (span.source_id === null) {
      setError("This span's snapshot is no longer stored.");
      return;
    }
    api.bytes(span.source_id, span.start, span.end).then(
      (bytes) => { setShown({ span, bytes }); },
      (e: unknown) => { setError(message(e)); },
    );
  };
  const spanById = new Map(csp.spans.map((s) => [s.span_id, s] as const));
  return (
    <div data-testid="csp-audit">
      <h4>Claims</h4>
      {csp.claims.length === 0 && <p>No claims.</p>}
      <ul>
        {csp.claims.map((c, i) => (
          <li key={i} data-testid="audit-claim">
            {c.statement}
            {c.cited_span_ids.map((id) => {
              const span = spanById.get(id);
              return span === undefined ? null : (
                <button key={id} type="button" data-action="open-span" onClick={() => { open(span); }}>
                  Span {id}
                </button>
              );
            })}
          </li>
        ))}
      </ul>
      {error !== null && <p role="alert" data-testid="audit-error">{error}</p>}
      {shown !== null && (
        <pre data-testid="span-bytes" data-source-id={shown.span.source_id ?? ""}>{shown.bytes}</pre>
      )}
    </div>
  );
}

export interface AuditPageProps {
  sessionId: string;
  api: AuditApi;
  onBack: () => void;
  /** Called after the session and its unreferenced snapshots are deleted. */
  onDeleted: () => void;
}

export function AuditPage(props: AuditPageProps): ReactElement {
  const { api, sessionId } = props;
  const [index, setIndex] = useState<AuditIndex | null>(null);
  const [turn, setTurn] = useState<AuditTurn | null>(null);
  const [csp, setCsp] = useState<AuditCsp | null>(null);
  const [exported, setExported] = useState<ExportResult | null>(null);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api.index(sessionId).then(setIndex, (e: unknown) => { setError(message(e)); });
  }, [api, sessionId]);

  const fail = (e: unknown): void => { setError(message(e)); };
  const openTurn = (n: number): void => { setError(null); api.turn(sessionId, n).then(setTurn, fail); };
  const openCsp = (id: string): void => { setError(null); api.csp(id).then(setCsp, fail); };

  return (
    <section aria-label="Audit" data-testid="audit-page">
      <h2>Audit</h2>
      <button type="button" data-action="audit-back" onClick={props.onBack}>Back to session</button>
      <button
        type="button"
        data-action="export-bundle"
        onClick={() => { setError(null); api.exportSession(sessionId).then(setExported, fail); }}
      >
        Export audit bundle
      </button>
      {!confirmDelete ? (
        <button type="button" data-action="delete-session" onClick={() => { setConfirmDelete(true); }}>Delete session</button>
      ) : (
        <span data-testid="delete-confirm">
          Delete this session and its records?
          <button
            type="button"
            data-action="confirm-delete"
            onClick={() => { api.deleteSession(sessionId).then(props.onDeleted, fail); }}
          >
            Confirm delete
          </button>
          <button type="button" data-action="cancel-delete" onClick={() => { setConfirmDelete(false); }}>Cancel</button>
        </span>
      )}
      {error !== null && <p role="alert" data-testid="audit-error">{error}</p>}
      {exported !== null && (
        <p data-testid="export-result" data-verified={String(exported.verified)}>
          Exported {exported.bundle}: {exported.verified ? "verified" : `verification failed (${exported.failures.join("; ")})`}.{" "}
          <button type="button" data-testid="export-download" onClick={() => { saveZip(api, exported); }}>Download zip</button>
        </p>
      )}
      {index === null ? <p>Loading.</p> : (
        <>
          <h3>Turns</h3>
          <ul>
            {index.turns.map((t) => (
              <li key={t.turn_index} data-testid="audit-turn-row">
                <button type="button" data-action="open-turn" onClick={() => { openTurn(t.turn_index); }}>Turn {t.turn_index}</button>
                {t.csp_message_id !== null && (
                  <button type="button" data-action="open-csp" onClick={() => { openCsp(t.csp_message_id ?? ""); }}>Open CSP</button>
                )}
              </li>
            ))}
          </ul>
          <h3>Ledger entries</h3>
          {index.ledger.length === 0 && <p>No ledger entries.</p>}
          <ul>
            {index.ledger.map((e) => (
              <li key={e.entry_id} data-testid="audit-ledger-row">
                {e.headline} ({e.status})
                {e.csp_message_id !== null && (
                  <button type="button" data-action="ledger-open-csp" onClick={() => { openCsp(e.csp_message_id ?? ""); }}>Open CSP</button>
                )}
              </li>
            ))}
          </ul>
        </>
      )}
      {turn !== null && <TurnAudit turn={turn} />}
      {csp !== null && <CspAudit csp={csp} api={api} />}
    </section>
  );
}
