import { useEffect, useMemo, useReducer, useState } from "react";
import type { ReactElement } from "react";
import { DiffConfirmController } from "../diff/confirm";
import type { SendFn } from "../wire/answers";
import { ViewPlanView } from "../views/components";
import { compileView } from "../views";
import type { ViewDocument } from "../views";
import { compileAgentView } from "./compiler";
import { renderMarkdownHtml } from "./markdown";
import type { AgentViewBlock, AgentViewInput } from "./model";
import { SUMMARY_TEMPLATE_ID, dispatchViewAction, splitUnifiedDiff, summaryUrl } from "./sessionUi";
import type { SessionActions, SessionCapabilities } from "./sessionUi";

type Rec = Record<string, unknown>;
const arr = (v: unknown): Rec[] => (Array.isArray(v) ? (v as Rec[]) : []);
const str = (v: unknown): string => (typeof v === "string" ? v : "");

/** Agent and tool text as sanitized Markdown. The HTML comes from markdown-it with `html: false`. */
export function MarkdownText({ text }: { text: string }): ReactElement {
  const html = useMemo(() => renderMarkdownHtml(text), [text]);
  return <div className="md" data-testid="markdown" dangerouslySetInnerHTML={{ __html: html }} />;
}

export function ApprovalCardView(props: {
  block: AgentViewBlock;
  send: SendFn;
  now?: () => number;
  delayMs?: number;
}): ReactElement {
  const { block, send, now, delayMs } = props;
  const proposalId = str(block.proposal_id) || null;
  const ctl = useMemo(
    () => new DiffConfirmController({ proposalId, send, ...(now ? { now } : {}), ...(delayMs !== undefined ? { delayMs } : {}) }),
    [proposalId, send, now, delayMs],
  );
  const [, bump] = useReducer((n: number) => n + 1, 0);
  useEffect(() => {
    ctl.open();
    ctl.setPanesDisplayed(true);
    const handle = setTimeout(bump, ctl.remainingMs() ?? 0);
    bump();
    return () => {
      clearTimeout(handle);
      ctl.setPanesDisplayed(false);
    };
  }, [ctl]);
  const surfaces = (block.allowed_surfaces as string[] | undefined) ?? [];
  const canDiff = surfaces.includes("DESKTOP_DIFF");
  return (
    <section className="approval-card" data-testid="approval-card" data-proposal-id={proposalId ?? ""} aria-label="Approval">
      <p>{str(block.summary)}</p>
      {arr(block.files).map((f, i) => {
        const panes = splitUnifiedDiff(str(f.diff));
        return (
          <div key={`${str(f.path)}-${String(i)}`} data-file={str(f.path)}>
            <strong>{str(f.path)}</strong>
            <div className="diff-split" style={{ display: "flex", gap: 8 }}>
              <pre className="diff-before" style={{ flex: 1 }}>{panes.before}</pre>
              <pre className="diff-after" style={{ flex: 1 }}>{panes.after}</pre>
            </div>
          </div>
        );
      })}
      {canDiff && (
        <button
          type="button"
          data-action="confirm"
          disabled={!ctl.confirmEnabled}
          aria-disabled={!ctl.confirmEnabled}
          onClick={() => {
            ctl.confirm();
            bump();
          }}
        >
          {ctl.confirmed ? "Approved" : "Confirm"}
        </button>
      )}
    </section>
  );
}

function Block(props: {
  block: AgentViewBlock;
  send: SendFn;
  caps: SessionCapabilities;
  actions: SessionActions;
  confirmDelayMs?: number;
}): ReactElement | null {
  const { block, caps, actions } = props;
  switch (block.type) {
    case "StatusLabel":
      return <p data-testid="status-label">{str(block.text)}</p>;
    case "UngatedBanner":
      return (block.count as number) > 0 ? (
        <p role="alert" data-testid="ungated-banner">{String(block.count)} ungated action(s): {str(block.first)}</p>
      ) : null;
    case "ApprovalCard":
      return <ApprovalCardView block={block} send={props.send} {...(props.confirmDelayMs !== undefined ? { delayMs: props.confirmDelayMs } : {})} />;
    case "Timeline":
      return (
        <ol aria-label="Timeline" data-testid="timeline">
          {arr(block.items).map((it, i) => (
            <li key={i} data-kind={str(it.type)}>
              {it.type === "AgentText" ? (
                <>
                  <small>{str(it.label)}</small>
                  <MarkdownText text={str(it.text)} />
                </>
              ) : it.type === "ToolCall" ? (
                <>
                  {str(it.title)} [{str(it.status)}]
                  {str(it.output) !== "" && <MarkdownText text={str(it.output)} />}
                </>
              ) : it.type === "Decision" ? (
                `Decision ${str(it.proposal_id)}: ${str(it.outcome)}`
              ) : (
                str(it.text) + (it.type === "Plan" ? ` [${str(it.status)}]` : "")
              )}
            </li>
          ))}
        </ol>
      );
    case "FactsPanel":
      return (
        <section aria-label="Facts" data-testid="facts">
          {arr(block.turns).map((t) => (
            <dl key={str(t.turn_id)}>
              {arr(t.rows).map((r, i) => (
                <div key={i}><dt>{str(r.label)}</dt><dd>{str(r.value)}</dd></div>
              ))}
            </dl>
          ))}
        </section>
      );
    case "CspPanel":
      return (
        <section aria-label="Presenter" data-testid="csp-panel">
          {arr(block.turns).map((t) => (
            <div key={str(t.turn_id)} data-state={str(t.state)}>
              {t.state === "UNVERIFIED" ? (
                <>
                  <small>{str((t.final_message as Rec).label)}</small>
                  <MarkdownText text={str((t.final_message as Rec).text)} />
                </>
              ) : (
                <pre>{JSON.stringify(t.csp, null, 2)}</pre>
              )}
            </div>
          ))}
        </section>
      );
    case "ChecksPanel":
      return (
        <section aria-label="Checks" data-testid="checks">
          {arr(block.runs).map((r, i) => (
            <div key={i} data-status={str(r.status)}>
              {str(r.command)}: {str(r.status)}
              <button type="button" data-action="run-check" onClick={() => { actions.runCheck(str(r.command)); }}>Run check</button>
            </div>
          ))}
        </section>
      );
    case "UsageBar":
      if (!caps.usage) return null;
      return (
        <section aria-label="Usage" data-testid="usage" data-warning={String(block.warning)}>
          <progress max={100} value={block.context_percent as number} /> {String(block.context_percent)}% context, {String(block.credits)} credits, {String(block.tokens)} tokens
          {block.warning === true && <strong role="alert"> Context is nearly full.</strong>}
          {block.warning === true && caps.compaction && (
            <button type="button" data-action="compact" onClick={actions.compact}>Compact</button>
          )}
        </section>
      );
    case "RawPanel":
      return (
        <details data-testid="raw">
          <summary>Raw events</summary>
          <pre>{arr(block.events).length === 0 ? "" : (block.events as unknown as string[]).join("\n")}</pre>
        </details>
      );
    default:
      return null;
  }
}

export function SummaryTab(props: {
  sessionId: string;
  fetchJson: (url: string) => Promise<unknown>;
  actions: Pick<SessionActions, "runCheck" | "openTurn">;
  tz: string;
}): ReactElement {
  const { sessionId, fetchJson, actions, tz } = props;
  const [doc, setDoc] = useState<ViewDocument | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let live = true;
    setDoc(null);
    setFailed(false);
    fetchJson(summaryUrl(sessionId)).then(
      (d) => { if (live) setDoc(d as ViewDocument); },
      () => { if (live) setFailed(true); },
    );
    return () => { live = false; };
  }, [sessionId, fetchJson]);
  if (failed) return <p role="alert" data-testid="summary-error">Summary unavailable.</p>;
  if (doc === null) return <p data-testid="summary-loading">Loading summary.</p>;
  return <SummaryDocumentView doc={doc} actions={actions} tz={tz} />;
}

/** Renders a fetched View_Document through the View_Compiler (task 25.9) for DEEP_AUDIT_DESKTOP. */
export function SummaryDocumentView(props: {
  doc: ViewDocument;
  actions: Pick<SessionActions, "runCheck" | "openTurn">;
  tz: string;
}): ReactElement {
  const plan = compileView(props.doc, "DEEP_AUDIT_DESKTOP", { tz: props.tz });
  return (
    <div data-testid="summary" data-template={SUMMARY_TEMPLATE_ID}>
      <ViewPlanView plan={plan} onAction={(a) => { dispatchViewAction(a, props.actions); }} />
    </div>
  );
}

export interface SessionViewProps {
  sessionId: string;
  input: AgentViewInput;
  caps: SessionCapabilities;
  currentMode?: string;
  actions: SessionActions;
  send: SendFn;
  fetchJson: (url: string) => Promise<unknown>;
  tz?: string;
  /** Pending `desk.open` from the phone (Req 16.3). */
  deskOpen?: { agent_session_id: string; turn_index: number } | null;
  onDeskOpen?: () => void;
  confirmDelayMs?: number;
}

export function SessionView(props: SessionViewProps): ReactElement {
  const { input, caps, actions, deskOpen } = props;
  const [tab, setTab] = useState<"agent" | "summary">("agent");
  const plan = useMemo(() => compileAgentView({ ...input, render_cell: "DEEP_AUDIT_DESKTOP" }), [input]);
  return (
    <section aria-label="Agent session" data-testid="session-view">
      {deskOpen != null && (
        <div role="status" data-testid="desk-open-banner">
          Open on desk: turn {deskOpen.turn_index}.{" "}
          <button type="button" data-action="open-desk" onClick={props.onDeskOpen}>Open</button>
        </div>
      )}
      <div>
        <button type="button" data-action="stop" onClick={actions.stop}>Stop</button>
        <button type="button" data-action="stop-clear" onClick={actions.stopAndClear}>Stop and clear queue</button>
        {caps.modes && caps.available_modes.length > 0 && (
          <select
            aria-label="Mode"
            data-testid="mode-picker"
            value={props.currentMode ?? ""}
            onChange={(e) => { actions.setMode(e.target.value); }}
          >
            {props.currentMode === undefined && <option value="" disabled>Mode</option>}
            {caps.available_modes.map((m) => <option key={m} value={m}>{m}</option>)}
          </select>
        )}
      </div>
      <div role="tablist">
        <button type="button" role="tab" aria-selected={tab === "agent"} data-tab="agent" onClick={() => { setTab("agent"); }}>Agent</button>
        <button type="button" role="tab" aria-selected={tab === "summary"} data-tab="summary" onClick={() => { setTab("summary"); }}>Summary</button>
      </div>
      {tab === "agent" ? (
        plan.map((b, i) => <Block key={`${b.type}-${String(i)}`} block={b} send={props.send} caps={caps} actions={actions} {...(props.confirmDelayMs !== undefined ? { confirmDelayMs: props.confirmDelayMs } : {})} />)
      ) : (
        <SummaryTab sessionId={props.sessionId} fetchJson={props.fetchJson} actions={actions} tz={props.tz ?? "UTC"} />
      )}
    </section>
  );
}
