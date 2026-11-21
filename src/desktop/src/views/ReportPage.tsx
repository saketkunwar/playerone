// Catch-up report page (design A27, Req 27.2, 27.7, 27.9). The stored View_Spec and data are
// compiled by the View_Compiler (task 25.9); nothing is recomputed on this side.
import { useCallback, useEffect, useState } from "react";
import type { ReactElement } from "react";
import { compileView } from "./compile";
import { ErrorBoundary } from "./ErrorBoundary";
import { ViewPlanView } from "./components";
import { REPORT_TEMPLATES, hasModelNarrative, isEmptyReport, reportDocument, requestFor } from "./reportApi";
import { targetOfAction } from "./ref";
import type { RefTarget } from "./ref";
import type { ReportApi, ReportDoc, StoredReportRow } from "./reportApi";
import type { ViewAction, ViewPlan } from "./types";

export const MODEL_NARRATIVE_LABEL = "Written by the model, not verified";
export const DEFAULT_LAYOUT_LABEL = "default layout";

const message = (e: unknown): string => (e instanceof Error ? e.message : "request failed");

/** The plan for a report, or the reason it cannot be drawn. Never throws. */
export function safePlan(report: ReportDoc, tz: string): { plan: ViewPlan } | { error: string } {
  try {
    return { plan: compileView(reportDocument(report), "DEEP_AUDIT_DESKTOP", { tz }) };
  } catch (e) {
    return { error: e instanceof Error ? e.message : "the report could not be compiled" };
  }
}

export interface ReportPageProps {
  projectId: string;
  projectName: string;
  api: ReportApi;
  tz?: string;
  /** Opens what a link points at: its turn, file, check run or ledger entry on the audit page (Req 27.9, 28.12). */
  onOpenTarget: (target: RefTarget) => void;
  onSeen?: () => void;
}

export function ReportPage(props: ReportPageProps): ReactElement {
  const { api, projectId } = props;
  const tz = props.tz ?? "UTC";
  const [mode, setMode] = useState<"since_marker" | "range">("since_marker");
  const [start, setStart] = useState("");
  const [end, setEnd] = useState("");
  const [template, setTemplate] = useState(REPORT_TEMPLATES[0]?.id ?? "catch_up");
  const [report, setReport] = useState<ReportDoc | null>(null);
  const [stored, setStored] = useState<StoredReportRow[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [seen, setSeen] = useState(false);
  const [followed, setFollowed] = useState<string | null>(null);
  const [retry, setRetry] = useState<(() => void) | null>(null);

  const refresh = useCallback(() => {
    api.list(projectId).then(setStored, (e: unknown) => { setError(message(e)); });
  }, [api, projectId]);
  useEffect(() => { refresh(); }, [refresh]);

  const show = (r: ReportDoc): void => { setReport(r); setSeen(false); setFollowed(null); };

  const generate = (): void => {
    const req = requestFor(mode, template, start, end);
    if (typeof req === "string") { setError(req); return; }
    setError(null);
    setRetry(null);
    setBusy(true);
    api.generate(projectId, req).then(
      (r) => { show(r); setBusy(false); refresh(); },
      (e: unknown) => { setError(message(e)); setBusy(false); setRetry(() => generate); },
    );
  };

  const reopen = (id: string): void => {
    setError(null);
    api.open(id).then(show, (e: unknown) => { setError(message(e)); });
  };

  const markSeen = (): void => {
    if (report === null) return;
    api.markSeen(report.report_id).then(
      () => { setSeen(true); props.onSeen?.(); },
      (e: unknown) => { setError(message(e)); },
    );
  };

  const follow = (action: ViewAction): void => {
    setFollowed(`${action.kind} ${action.ref}`);
    const target = targetOfAction(action);
    if (target === null) {
      setError("This link cannot be opened. The stored reference is not one this page can follow.");
      return;
    }
    setError(null);
    props.onOpenTarget(target);
  };

  return (
    <section aria-label="Catch-up report" data-testid="report-page">
      <h2>Catch-up report: {props.projectName}</h2>
      <fieldset data-testid="report-controls">
        <legend>Window and layout</legend>
        <label>
          Window{" "}
          <select aria-label="Window" value={mode} onChange={(e) => { setMode(e.target.value === "range" ? "range" : "since_marker"); }}>
            <option value="since_marker">Since last viewed</option>
            <option value="range">Date range</option>
          </select>
        </label>
        {mode === "range" && (
          <>
            <label>Start (UTC) <input type="datetime-local" aria-label="Start" value={start} onChange={(e) => { setStart(e.target.value); }} /></label>
            <label>End (UTC) <input type="datetime-local" aria-label="End" value={end} onChange={(e) => { setEnd(e.target.value); }} /></label>
          </>
        )}
        <label>
          Template{" "}
          <select aria-label="Template" value={template} onChange={(e) => { setTemplate(e.target.value); }}>
            {REPORT_TEMPLATES.map((t) => <option key={t.id} value={t.id}>{t.label}</option>)}
          </select>
        </label>
        <button type="button" data-action="generate-report" disabled={busy} onClick={generate}>
          {busy ? "Generating." : "Generate report"}
        </button>
      </fieldset>
      {error !== null && (
        <p role="alert" data-testid="report-error">
          {error}
          {retry !== null && (
            <>
              {" "}
              <button type="button" data-action="retry-report" disabled={busy} onClick={retry}>Retry</button>
            </>
          )}
        </p>
      )}
      {report !== null && (
        <article data-testid="report" data-report-id={report.report_id} data-layout={report.layout}>
          <p data-testid="report-window">Window: {report.window_start} to {report.window_end}</p>
          {report.layout === "DEFAULT" && <p data-testid="default-layout-label">{DEFAULT_LAYOUT_LABEL}</p>}
          {hasModelNarrative(report) && <p data-testid="narrative-label">{MODEL_NARRATIVE_LABEL}</p>}
          {isEmptyReport(report) && (
            <p data-testid="report-empty">
              Nothing happened in this window: no turns, check runs, approvals or other records between the two times above.
            </p>
          )}
          <ErrorBoundary label="This report" resetKey={report.report_id}>
            <ReportBody report={report} tz={tz} onAction={follow} />
          </ErrorBoundary>
          {followed !== null && <p data-testid="report-link-target">Opened {followed}</p>}
          <button type="button" data-action="mark-seen" disabled={seen} onClick={markSeen}>
            {seen ? "Seen" : "Mark as seen"}
          </button>
        </article>
      )}
      <section aria-label="Stored reports" data-testid="stored-reports">
        <h3>Stored reports</h3>
        {stored.length === 0 ? <p>No stored reports.</p> : (
          <ul>
            {stored.map((r) => (
              <li key={r.report_id} data-report-id={r.report_id}>
                <button type="button" data-action="open-report" onClick={() => { reopen(r.report_id); }}>
                  {r.template_id} {r.window_start} to {r.window_end}
                </button>
                {r.layout === "DEFAULT" && <span> ({DEFAULT_LAYOUT_LABEL})</span>}
              </li>
            ))}
          </ul>
        )}
      </section>
    </section>
  );
}

function ReportBody(props: { report: ReportDoc; tz: string; onAction: (a: ViewAction) => void }): ReactElement {
  const drawn = safePlan(props.report, props.tz);
  if ("error" in drawn) {
    return <p role="alert" data-testid="render-error">This report could not be drawn: {drawn.error}</p>;
  }
  return <ViewPlanView plan={drawn.plan} onAction={props.onAction} />;
}
