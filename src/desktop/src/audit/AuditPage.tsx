// Audit navigation (design A16, Req 17.4): ledger entry to CSP, claim to span, span to snapshot bytes,
// and Agent_Action to its decision and the Work_Diff entry hash. Everything is read from stored data.
import { useEffect, useState } from "react";
import type { ReactElement } from "react";
import type { AuditApi, AuditCheckRun, AuditCsp, AuditIndex, AuditSpan, AuditTurn, DiffEntry, ExportResult } from "./api";
import { describeTarget } from "./target";
import type { AuditTarget } from "./target";

const message = (e: unknown): string => (e instanceof Error ? e.message : "request failed");

/** What a link pointed at inside a turn, so the matching row can be marked. */
export interface TurnFocus {
  path?: string;
  id?: string;
}

function EntryHash({ entry, focus }: { entry: DiffEntry; focus?: TurnFocus }): ReactElement {
  return (
    <li data-testid="diff-entry" data-target={focus?.path === entry.path ? "true" : undefined}>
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

export function TurnAudit({ turn, focus }: { turn: AuditTurn; focus?: TurnFocus }): ReactElement {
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
            <ul>{a.diff_entries.map((e) => <EntryHash key={e.entry_sha256} entry={e} {...(focus ? { focus } : {})} />)}</ul>
          </li>
        ))}
      </ul>
      <h4>Work diff</h4>
      {!turn.diff_available && <p>The work diff is not available.</p>}
      <ul>{turn.diff_entries.map((e) => <EntryHash key={e.entry_sha256} entry={e} {...(focus ? { focus } : {})} />)}</ul>
      <h4>Permission requests</h4>
      {turn.permission_requests.length === 0 && <p>No permission requests were stored for this turn.</p>}
      <ul>
        {turn.permission_requests.map((r) => (
          <li key={r.request_key} data-testid="audit-request" data-target={focus?.id !== undefined && r.request_key.endsWith(`:${focus.id}`) ? "true" : undefined}>
            <code>{r.request_key}</code>: {r.state}
            {r.option_sent !== null && <span> ({r.option_sent})</span>}
          </li>
        ))}
      </ul>
      <h4>Actions without approval</h4>
      {turn.ungated.length === 0 && <p>None.</p>}
      <ul>
        {turn.ungated.map((u) => (
          <li key={u.ungated_id} data-testid="audit-ungated" data-target={focus?.id === u.ungated_id ? "true" : undefined}>
            {u.source}: {u.detail}
          </li>
        ))}
      </ul>
    </div>
  );
}

export function CheckAudit({ check }: { check: AuditCheckRun }): ReactElement {
  const code = check.exit_code === null ? "exit code unreported" : `exit ${String(check.exit_code)}`;
  return (
    <div data-testid="check-audit" data-target="true">
      <h4>Check run</h4>
      <p>
        <code>{check.argv.length > 0 ? check.argv.join(" ") : check.name}</code>: {check.result ?? "not finished"}, {code}
      </p>
      {check.output === null ? <p>The output was not kept.</p> : <pre data-testid="check-output">{check.output}</pre>}
    </div>
  );
}

/** The claims of a stored CSP with their spans. `focus` is the index of the claim a link named. */
export function CspAudit({ csp, api, focus }: { csp: AuditCsp; api: AuditApi; focus?: number }): ReactElement {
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
  // A link to a claim shows the bytes it rests on at once.
  useEffect(() => {
    if (focus === undefined) return;
    const first = csp.claims[focus]?.cited_span_ids[0];
    const span = first === undefined ? undefined : spanById.get(first);
    if (span !== undefined) open(span);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [csp, focus]);
  return (
    <div data-testid="csp-audit">
      <h4>Claims</h4>
      {csp.claims.length === 0 && <p>No claims.</p>}
      <ul>
        {csp.claims.map((c, i) => (
          <li key={i} data-testid="audit-claim" data-target={focus === i ? "true" : undefined}>
            {c.statement}
            {c.derivation !== null && <small data-testid="claim-derivation"> ({c.derivation})</small>}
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

export interface ClaimPageProps {
  messageId: string;
  /** The claim a link named; none when the whole CSP was opened. */
  index?: number;
  api: AuditApi;
  onBack: () => void;
}

/** A claim of a catch-up narrative, opened from a link: the statement, its cited lines and their bytes. */
export function ClaimPage(props: ClaimPageProps): ReactElement {
  const { api, messageId } = props;
  const [csp, setCsp] = useState<AuditCsp | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    let live = true;
    api.csp(messageId).then(
      (c) => { if (live) setCsp(c); },
      (e: unknown) => { if (live) setError(message(e)); },
    );
    return () => { live = false; };
  }, [api, messageId]);
  return (
    <section aria-label="Claim" data-testid="claim-page">
      <h2>{props.index === undefined ? "Stored CSP" : `Claim ${String(props.index + 1)}`}</h2>
      <button type="button" data-action="audit-back" onClick={props.onBack}>Back</button>
      {error !== null && <p role="alert" data-testid="audit-error">{error}</p>}
      {csp === null && error === null && <p>Loading.</p>}
      {csp !== null && props.index !== undefined && csp.claims[props.index] === undefined && (
        <p role="alert" data-testid="audit-error">This claim is not in the stored record.</p>
      )}
      {csp !== null && <CspAudit csp={csp} api={api} {...(props.index !== undefined ? { focus: props.index } : {})} />}
    </section>
  );
}

export interface AuditPageProps {
  sessionId: string;
  /** A link opens the page at one item: a turn, a file of a turn, a check run, a request of a turn. */
  target?: AuditTarget;
  api: AuditApi;
  onBack: () => void;
  /** Opens a stored CSP in a new tab. Without it the CSP opens on this page. */
  onOpenCsp?: (messageId: string) => void;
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
  const [check, setCheck] = useState<AuditCheckRun | null>(null);
  const [focus, setFocus] = useState<TurnFocus | undefined>(undefined);
  const target = props.target;
  const targetKey = target === undefined ? "" : JSON.stringify(target);

  useEffect(() => {
    api.index(sessionId).then(setIndex, (e: unknown) => { setError(message(e)); });
  }, [api, sessionId]);

  // Open what the link pointed at, once the index is there. The turn is the Turn_Record and its Work_Diff.
  useEffect(() => {
    if (index === null || target === undefined) return;
    let live = true;
    const failed = (e: unknown): void => { if (live) setError(message(e)); };
    setError(null);
    if (target.kind === "check") {
      api.checkRun(sessionId, target.checkRunId).then((c) => { if (live) { setCheck(c); setTurn(null); } }, failed);
    } else {
      setFocus(target.kind === "diff" ? { path: target.path } : target.kind === "ledger" ? { id: target.id } : undefined);
      api.turn(sessionId, target.turn).then((t) => { if (live) { setTurn(t); setCheck(null); } }, failed);
    }
    return () => { live = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [index, sessionId, targetKey]);

  const fail = (e: unknown): void => { setError(message(e)); };
  const openTurn = (n: number): void => { setError(null); api.turn(sessionId, n).then(setTurn, fail); };
  const openCsp = (id: string): void => {
    setError(null);
    if (props.onOpenCsp !== undefined) props.onOpenCsp(id);
    else api.csp(id).then(setCsp, fail);
  };

  return (
    <section aria-label="Audit" data-testid="audit-page">
      <h2>Audit</h2>
      <button type="button" data-action="audit-back" onClick={props.onBack}>Back</button>
      {target !== undefined && <p data-testid="audit-target">Opened from a link: {describeTarget(target)}.</p>}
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
      {turn !== null && <TurnAudit turn={turn} {...(focus ? { focus } : {})} />}
      {check !== null && <CheckAudit check={check} />}
      {csp !== null && <CspAudit csp={csp} api={api} />}
    </section>
  );
}
