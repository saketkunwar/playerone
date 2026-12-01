import { StatusBadge } from "../projects/StatusBadge";
import { SessionReviewPanel } from "../projects/UngatedReview";
import type { LedgerEntryView } from "../ledger/entries";
import { useEffect, useMemo, useReducer, useRef, useState } from "react";
import type { ReactElement } from "react";
import { RenderCellView } from "../cells";
import { compile } from "../compiler";
import type { CspView } from "../compiler";
import { DiffConfirmController } from "../diff/confirm";
import { declineAnswer, tapApproval } from "../wire/answers";
import type { SendFn } from "../wire/answers";
import { ViewPlanView } from "../views/components";
import { compileView } from "../views";
import type { ViewDocument } from "../views";
import { compileAgentView } from "./compiler";
import { renderMarkdownHtml } from "./markdown";
import { renderWithMermaid } from "../views/mermaid";
import { AGENT_TEXT_LABEL } from "./model";
import type { AgentViewBlock, AgentViewInput, PendingApprovalInput } from "./model";
import { BRIEF_TEMPLATE_ID, RESUMABLE_STATUSES, SUMMARY_TEMPLATE_ID, TERMINAL_STATUSES, briefUrl, dispatchViewAction, splitUnifiedDiff, summaryUrl } from "./sessionUi";
import type { SessionActions, SessionCapabilities } from "./sessionUi";

type Rec = Record<string, unknown>;
const arr = (v: unknown): Rec[] => (Array.isArray(v) ? (v as Rec[]) : []);
const str = (v: unknown): string => (typeof v === "string" ? v : "");

/** Agent and tool text as sanitized Markdown. The HTML comes from markdown-it with `html: false`. */
export function MarkdownText({ text, diagrams = true }: { text: string; diagrams?: boolean }): ReactElement {
  if (!diagrams) return <MarkdownHtml text={text} />;
  return <>{renderWithMermaid(text, (seg, i) => <MarkdownHtml key={i} text={seg} />)}</>;
}

function MarkdownHtml({ text }: { text: string }): ReactElement {
  const html = useMemo(() => renderMarkdownHtml(text), [text]);
  return <div className="md" data-testid="markdown" dangerouslySetInnerHTML={{ __html: html }} />;
}

/** Label of the desktop approve button: shows the wait while it is locked (Req 22.6). */
export function approveLabel(confirmed: boolean, enabled: boolean, remainingMs: number | null): string {
  if (confirmed) return "Approved";
  if (enabled) return "Approve";
  return `Approve (${String(Math.ceil((remainingMs ?? 0) / 1000))} s)`;
}

export function ApprovalCardView(props: {
  block: AgentViewBlock;
  send: SendFn;
  now?: () => number;
  delayMs?: number;
  /** Called once the user answered; the screen removes the card (Req 9.12). */
  onAnswered?: (proposalId: string, outcome: "APPROVED" | "DECLINED") => void;
  /** Approval view of an action that is not a file write (Req 9.12). */
  view?: { action_kind?: string; lines?: string[] };
}): ReactElement {
  const { block, send, now, delayMs, onAnswered, view } = props;
  const proposalId = str(block.proposal_id) || null;
  const ctl = useMemo(
    () => new DiffConfirmController({ proposalId, send, ...(now ? { now } : {}), ...(delayMs !== undefined ? { delayMs } : {}) }),
    [proposalId, send, now, delayMs],
  );
  const [, bump] = useReducer((n: number) => n + 1, 0);
  const cardRef = useRef<HTMLElement | null>(null);
  // An approval is the one thing waiting for the person: bring it into view as soon as it is shown.
  useEffect(() => {
    cardRef.current?.scrollIntoView?.({ block: "start", behavior: "smooth" });
  }, [proposalId]);
  useEffect(() => {
    ctl.open();
    ctl.setPanesDisplayed(true);
    // Re-render every 250 ms until the confirm delay is over, so the countdown on the button counts down.
    const handle = setInterval(() => {
      bump();
      if (ctl.remainingMs() === 0) clearInterval(handle);
    }, 250);
    bump();
    return () => {
      clearInterval(handle);
      ctl.setPanesDisplayed(false);
    };
  }, [ctl]);
  const surfaces = (block.allowed_surfaces as string[] | undefined) ?? [];
  const canDiff = surfaces.includes("DESKTOP_DIFF");
  return (
    <section ref={cardRef} className="approval-card" data-testid="approval-card" data-proposal-id={proposalId ?? ""} aria-label="Approval">
      <p>{str(block.summary)}</p>
      <p className="approval-help" data-testid="approval-help">
        {canDiff
          ? "This needs your decision. Read what it will do below, then press Approve or Decline."
          : "This needs your decision. Press Approve or Decline."}
      </p>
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
      {arr(block.files).length === 0 && (view?.lines?.length ?? 0) > 0 && (
        <div data-testid="approval-action" data-action-kind={view?.action_kind ?? ""}>
          {(view?.action_kind ?? "") !== "" && <strong>{view?.action_kind}</strong>}
          <pre>{(view?.lines ?? []).join("\n")}</pre>
        </div>
      )}
      {canDiff && (
        <button
          type="button"
          data-action="confirm"
          disabled={!ctl.confirmEnabled}
          aria-disabled={!ctl.confirmEnabled}
          style={{ fontWeight: ctl.confirmEnabled ? 700 : 400, padding: "6px 16px", marginRight: 8 }}
          onClick={() => {
            if (ctl.confirm()) onAnswered?.(proposalId ?? "", "APPROVED");
            bump();
          }}
        >
          {approveLabel(ctl.confirmed, ctl.confirmEnabled, ctl.remainingMs())}
        </button>
      )}
      {canDiff && !ctl.confirmEnabled && !ctl.confirmed && (
        <span data-testid="confirm-countdown" role="status">
          Approve unlocks in {String(Math.ceil((ctl.remainingMs() ?? 0) / 1000))} s. Read the action first.
        </span>
      )}
      {!canDiff && surfaces.includes("TAP") && proposalId !== null && (
        <button
          type="button"
          data-action="approve"
          onClick={() => {
            void send("hitl.answer", tapApproval(proposalId)).catch(() => undefined);
            onAnswered?.(proposalId, "APPROVED");
          }}
        >
          Approve
        </button>
      )}
      {proposalId !== null && (
        <button
          type="button"
          data-action="decline"
          onClick={() => {
            void send("hitl.answer", declineAnswer(proposalId)).catch(() => undefined);
            onAnswered?.(proposalId, "DECLINED");
          }}
        >
          Decline
        </button>
      )}
    </section>
  );
}

/** A Presenter CSP through the engine D-4 compile and the DEEP_AUDIT_DESKTOP renderer (Req 14.2). */
export function PresenterCsp({ csp, facts }: { csp: unknown; facts: Rec[] }): ReactElement {
  const plan = useMemo(() => {
    if (!isCspView(csp)) return null;
    try {
      return compile(csp, "MODE_3_DEEP_AUDIT", "DESKTOP_LANDSCAPE");
    } catch {
      return null;
    }
  }, [csp]);
  if (plan === null) {
    return (
      <div data-testid="csp-unverified">
        <small>{AGENT_TEXT_LABEL}</small>
        <dl>
          {facts.map((r, i) => (
            <div key={i}><dt>{str(r.label)}</dt><dd>{str(r.value)}</dd></div>
          ))}
        </dl>
      </div>
    );
  }
  return (
    <div data-testid="csp-render" data-cell={plan.cell}>
      <RenderCellView plan={plan} />
    </div>
  );
}

function isCspView(v: unknown): v is CspView {
  if (typeof v !== "object" || v === null) return false;
  const r = v as Rec;
  return typeof r.message_id === "string" && typeof r.epistemic_summary === "object" && r.epistemic_summary !== null &&
    typeof r.spoken_projection === "object" && r.spoken_projection !== null && Array.isArray(r.provenance_ledger);
}


function TimelineItem({ it }: { it: Rec }): ReactElement {
  return (
    <li data-kind={str(it.type)}>
      {it.type === "AgentText" ? (
        <>
          <small>{str(it.label)}</small>
          <MarkdownText text={str(it.text)} />
        </>
      ) : it.type === "ToolCall" ? (
        <>
          {str(it.output) === "" ? (
            `${str(it.title)} [${str(it.status)}]`
          ) : (
            <details className="tool-fold">
              <summary>{str(it.title)} [{str(it.status)}]</summary>
              <MarkdownText text={str(it.output)} diagrams={false} />
            </details>
          )}
        </>
      ) : it.type === "Decision" ? (
        `Decision ${str(it.proposal_id)}: ${str(it.outcome)}`
      ) : (
        str(it.text) + (it.type === "Plan" ? ` [${str(it.status)}]` : "")
      )}
    </li>
  );
}

export interface TurnGroup {
  turnId: string;
  prompt: string;
  items: Rec[];
}

/** Timeline items cut into one group per turn, in order. Items without a turn go into the group before them. */
export function groupByTurn(items: readonly Rec[]): TurnGroup[] {
  const groups: TurnGroup[] = [];
  for (const it of items) {
    const id = str(it.turn_id);
    let g = groups[groups.length - 1];
    if (g === undefined || (id !== "" && g.turnId !== id)) {
      g = { turnId: id, prompt: "", items: [] };
      groups.push(g);
    }
    if (it.type === "Prompt" && g.prompt === "") g.prompt = str(it.text);
    g.items.push(it);
  }
  return groups;
}

function oneLine(text: string, max = 120): string {
  const flat = text.replace(/\s+/g, " ").trim();
  return flat.length > max ? `${flat.slice(0, max - 1)}…` : flat;
}

/**
 * The agent timeline with one fold per turn. The latest turn starts open and the others closed; the person's
 * own choice per turn is kept while new events arrive.
 */
export function TimelineView({ items }: { items: readonly Rec[] }): ReactElement {
  const groups = useMemo(() => groupByTurn(items), [items]);
  const [chosen, setChosen] = useState<Record<string, boolean>>({});
  const last = groups.length - 1;
  const isOpen = (g: TurnGroup, i: number): boolean => chosen[g.turnId] ?? i === last;
  const setAll = (open: boolean): void => {
    setChosen(Object.fromEntries(groups.map((g) => [g.turnId, open])));
  };
  return (
    <section aria-label="Timeline" data-testid="timeline">
      {groups.length > 1 && (
        <div className="timeline-tools">
          <button type="button" data-action="expand-all" onClick={() => { setAll(true); }}>Expand all</button>
          <button type="button" data-action="collapse-all" onClick={() => { setAll(false); }}>Collapse all</button>
        </div>
      )}
      {groups.map((g, i) => {
        const open = isOpen(g, i);
        const tools = g.items.filter((it) => it.type === "ToolCall").length;
        return (
          <div key={`${g.turnId}-${String(i)}`} className="turn-fold" data-testid="turn-fold" data-turn-id={g.turnId} data-open={open ? "true" : "false"}>
            <button
              type="button"
              className="turn-head"
              aria-expanded={open}
              data-action="toggle-turn"
              onClick={() => { setChosen((c) => ({ ...c, [g.turnId]: !open })); }}
            >
              <span aria-hidden="true">{open ? "▾" : "▸"}</span> Turn {String(i + 1)}: {oneLine(g.prompt) || "(no prompt)"}
              <small> {tools === 1 ? "1 tool call" : `${String(tools)} tool calls`}</small>
            </button>
            {open && (
              <ol>
                {g.items.map((it, j) => <TimelineItem key={j} it={it} />)}
              </ol>
            )}
          </div>
        );
      })}
    </section>
  );
}

function Block(props: {
  block: AgentViewBlock;
  send: SendFn;
  caps: SessionCapabilities;
  actions: SessionActions;
  confirmDelayMs?: number;
  onAnswered?: (proposalId: string, outcome: "APPROVED" | "DECLINED") => void;
  approvals?: readonly PendingApprovalInput[];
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
    {
      const pending = props.approvals?.find((a) => a.proposal_id === str(block.proposal_id));
      return (
        <ApprovalCardView
          block={block}
          send={props.send}
          {...(props.confirmDelayMs !== undefined ? { delayMs: props.confirmDelayMs } : {})}
          {...(props.onAnswered ? { onAnswered: props.onAnswered } : {})}
          {...(pending ? { view: { ...(pending.action_kind !== undefined ? { action_kind: pending.action_kind } : {}), ...(pending.lines ? { lines: pending.lines } : {}) } } : {})}
        />
      );
    }
    case "Timeline":
      return <TimelineView items={arr(block.items)} />;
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
                <PresenterCsp csp={t.csp} facts={arr(t.facts)} />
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
              {caps.runCheck === true && (
                <button type="button" data-action="run-check" onClick={() => { actions.runCheck(str(r.command)); }}>Run check</button>
              )}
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
  actions: Pick<SessionActions, "runCheck" | "openTurn" | "open">;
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
  actions: Pick<SessionActions, "runCheck" | "openTurn" | "open">;
  tz: string;
}): ReactElement {
  const plan = compileView(props.doc, "DEEP_AUDIT_DESKTOP", { tz: props.tz });
  return (
    <div data-testid="summary" data-template={SUMMARY_TEMPLATE_ID}>
      <ViewPlanView plan={plan} onAction={(a) => { dispatchViewAction(a, props.actions); }} />
    </div>
  );
}

/**
 * Where the session stands and what is open, above the tabs (design A28, Req 28.13). It reads stored records
 * only. `refreshKey` changes when a turn ends or the status changes, and the brief is fetched again; the old
 * brief stays on screen meanwhile.
 */
export function BriefPanel(props: {
  sessionId: string;
  fetchJson: (url: string) => Promise<unknown>;
  actions: Pick<SessionActions, "runCheck" | "openTurn" | "open">;
  tz: string;
  refreshKey: string;
}): ReactElement {
  const { sessionId, fetchJson, refreshKey } = props;
  const [doc, setDoc] = useState<ViewDocument | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let live = true;
    fetchJson(briefUrl(sessionId)).then(
      (d) => { if (live) { setDoc(d as ViewDocument); setFailed(false); } },
      () => { if (live) setFailed(true); },
    );
    return () => { live = false; };
  }, [sessionId, fetchJson, refreshKey]);
  let body: ReactElement;
  if (doc === null) {
    body = failed ? <p role="alert" data-testid="brief-error">The brief is unavailable.</p> : <p data-testid="brief-loading">Loading.</p>;
  } else {
    try {
      const plan = compileView(doc, "DEEP_AUDIT_DESKTOP", { tz: props.tz });
      body = <ViewPlanView plan={plan} onAction={(a) => { dispatchViewAction(a, props.actions); }} />;
    } catch {
      body = <p role="alert" data-testid="brief-error">The brief could not be drawn.</p>;
    }
  }
  return (
    <details open className="view-fold brief-fold" aria-label="Session brief" data-testid="session-brief" data-template={BRIEF_TEMPLATE_ID}>
      <summary><strong>Where we left off</strong></summary>
      {failed && doc !== null && <p role="status" data-testid="brief-stale">The brief could not be refreshed.</p>}
      {body}
    </details>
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
  /** Sends `agent.prompt`; without it there is no prompt box. */
  onPrompt?: (text: string) => void;
  /** Opens the audit page of this session (Req 17.4). */
  onAudit?: () => void;
  onAnswered?: (proposalId: string, outcome: "APPROVED" | "DECLINED") => void;
  /** Open UNGATED_ACTION entries of this session and how to mark one reviewed. */
  review?: { entries: readonly LedgerEntryView[]; onResolve: (entryId: string) => void };
}

export function PromptBox(props: { disabled: boolean; onPrompt: (text: string) => void }): ReactElement {
  const [text, setText] = useState("");
  return (
    <form
      data-testid="prompt-box"
      onSubmit={(e) => {
        e.preventDefault();
        const value = text.trim();
        if (value === "" || props.disabled) return;
        props.onPrompt(value);
        setText("");
      }}
    >
      <input aria-label="Prompt" placeholder={props.disabled ? "Session ended" : "Ask the agent something"} value={text} disabled={props.disabled} maxLength={8000} onChange={(e) => { setText(e.target.value); }} />
      <button type="submit" data-action="send-prompt" disabled={props.disabled}>Send prompt</button>
    </form>
  );
}

/** The last `n` commands the agent ran without approval in this session. */
function recentUngated(input: AgentViewInput, n: number): string[] {
  const all = input.turns.flatMap((t) => input.facts_by_turn[t.turn_id]?.ungated ?? []);
  return n <= 0 ? [] : all.slice(-n);
}

export function SessionView(props: SessionViewProps): ReactElement {
  const { input, caps, actions, deskOpen } = props;
  const [tab, setTab] = useState<"agent" | "summary">("agent");
  const plan = useMemo(() => compileAgentView({ ...input, render_cell: "DEEP_AUDIT_DESKTOP" }), [input]);
  const status = input.session.status;
  const ended = TERMINAL_STATUSES.includes(status);
  return (
    <section aria-label="Agent session" data-testid="session-view">
      <div data-testid="session-status-bar">
        <StatusBadge status={status} hold={input.session.hold ?? 0} />
      </div>
      {props.review !== undefined && (
        <SessionReviewPanel
          entries={props.review.entries}
          commands={recentUngated(input, props.review.entries.length)}
          onResolve={props.review.onResolve}
          {...(props.onPrompt !== undefined && !ended ? { onPrompt: props.onPrompt } : {})}
        />
      )}
      {deskOpen != null && (
        <div role="status" data-testid="desk-open-banner">
          Open on desk: turn {deskOpen.turn_index}.{" "}
          <button type="button" data-action="open-desk" onClick={props.onDeskOpen}>Open</button>
        </div>
      )}
      <div>
        {props.onAudit !== undefined && <button type="button" data-action="audit" onClick={props.onAudit}>Audit</button>}
        {!ended && <button type="button" data-action="stop" onClick={actions.stop}>Stop</button>}
        {!ended && <button type="button" data-action="stop-clear" onClick={actions.stopAndClear}>Stop and clear queue</button>}
        {caps.resume === true && actions.resume !== undefined && RESUMABLE_STATUSES.includes(status) && (
          <button type="button" data-action="resume" onClick={actions.resume}>Resume</button>
        )}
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
      <BriefPanel
        sessionId={props.sessionId}
        fetchJson={props.fetchJson}
        actions={actions}
        tz={props.tz ?? "UTC"}
        refreshKey={`${input.session.status}:${String(input.turns.length)}`}
      />
      <div role="tablist">
        <button type="button" role="tab" aria-selected={tab === "agent"} data-tab="agent" onClick={() => { setTab("agent"); }}>Agent</button>
        <button type="button" role="tab" aria-selected={tab === "summary"} data-tab="summary" onClick={() => { setTab("summary"); }}>Summary</button>
      </div>
      {tab === "agent" ? (
        plan.map((b, i) => <Block key={`${b.type}-${String(i)}`} block={b} send={props.send} caps={caps} actions={actions} approvals={input.pending_approvals} {...(props.onAnswered ? { onAnswered: props.onAnswered } : {})} {...(props.confirmDelayMs !== undefined ? { confirmDelayMs: props.confirmDelayMs } : {})} />)
      ) : (
        <SummaryTab sessionId={props.sessionId} fetchJson={props.fetchJson} actions={actions} tz={props.tz ?? "UTC"} />
      )}
      {props.onPrompt !== undefined && <PromptBox disabled={ended} onPrompt={props.onPrompt} />}
    </section>
  );
}
