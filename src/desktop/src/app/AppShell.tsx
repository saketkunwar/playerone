// Page switching for the agent screens (Wave 4 wiring). No router library: the address bar and
// the `#token=` fragment stay as they are. The text slice is the `chat` page, unchanged.
import { useEffect, useMemo, useRef, useState } from "react";
import type { Dispatch, ReactElement } from "react";
import { SessionView, agentViewInput, pendingByProject, sessionActionsFor, sessionCapabilities, sessionRows, waitingApprovals } from "../agent";
import type { AgentAction, AgentFeed, AgentState } from "../agent";
import type { LedgerEntryView } from "../ledger";
import {
  BudgetPage,
  DoctorPage,
  MetricsPage,
  InspectorPage,
  ProjectApiError,
  ProjectEditor,
  ProjectHome,
  SourcesPage,
  UngatedReview,
  openUngatedBySession,
  buildHomeRows,
  emptyForm,
  formFromProject,
  toRequestBody,
  validateForm,
} from "../projects";
import type { BudgetRow, DoctorReport, InspectReport, KiroModels, ProjectApi, ProjectMetrics, ProjectForm, SourceRow, SourceSkip } from "../projects";
import { AuditPage, ClaimPage, auditPlace } from "../audit";
import type { AuditApi, AuditTarget } from "../audit";
import { ReportPage, targetOfAction } from "../views";
import type { RefTarget } from "../views";
import type { ReportApi, UnseenCounts } from "../views";
import { RESOLVE_REQUEST_TYPE, promptRequest, resolveRequest, startRequest } from "../wire/answers";
import type { SendFn } from "../wire/answers";
import { usePageHistory } from "./pageHistory";
import { openInNewTab, viewFromHash } from "./tabLink";

export type Page =
  | { page: "home" }
  | { page: "edit"; projectId: string | null }
  | { page: "session"; sessionId: string }
  | { page: "audit"; sessionId: string; target?: AuditTarget }
  | { page: "claim"; messageId: string; index?: number }
  | { page: "sources"; projectId: string }
  | { page: "budget"; projectId: string }
  | { page: "report"; projectId: string }
  | { page: "metrics"; projectId: string }
  | { page: "inspect"; projectId: string }
  | { page: "doctor" }
  | { page: "ungated" }
  | { page: "chat" };

export interface AppShellProps {
  agent: AgentState;
  dispatchAgent: Dispatch<AgentAction>;
  feed: AgentFeed;
  ledger: readonly LedgerEntryView[];
  send: SendFn;
  api: ProjectApi;
  fetchJson: (url: string) => Promise<unknown>;
  /** Catch-up report calls (Req 27). */
  reports?: ReportApi;
  /** Hydration, audit navigation, export and deletion (Req 17). */
  audit?: AuditApi;
  /** The text slice (message box, cell render, diff modal, ledger panel). */
  chat: ReactElement;
  confirmDelayMs?: number;
}

function viewport(): { widthPx: number; heightPx: number; density: number } {
  return { widthPx: window.innerWidth, heightPx: window.innerHeight, density: window.devicePixelRatio || 1 };
}

const fail = (e: unknown): string => (e instanceof ProjectApiError ? e.message : e instanceof Error ? e.message : "request failed");

function Loaded<T>(props: { load: () => Promise<T>; deps: string; children: (value: T) => ReactElement }): ReactElement {
  const [state, setState] = useState<{ value: T } | { error: string } | null>(null);
  const load = useRef(props.load);
  load.current = props.load;
  useEffect(() => {
    let live = true;
    setState(null);
    load.current().then(
      (value) => { if (live) setState({ value }); },
      (e: unknown) => { if (live) setState({ error: fail(e) }); },
    );
    return () => { live = false; };
  }, [props.deps]);
  if (state === null) return <p data-testid="page-loading">Loading.</p>;
  if ("error" in state) return <p role="alert" data-testid="page-error">{state.error}</p>;
  return props.children(state.value);
}

export function AppShell(props: AppShellProps): ReactElement {
  const { agent, dispatchAgent, feed, send, api } = props;
  // A tab opened from a link starts on what the link names (a stored CSP); every other start is the home page.
  const [start] = useState<Page>(() => {
    const view = typeof window === "undefined" ? null : viewFromHash(window.location.hash);
    if (view === null) return { page: "home" };
    return view.claim === undefined ? { page: "claim", messageId: view.messageId } : { page: "claim", messageId: view.messageId, index: view.claim };
  });
  const nav = usePageHistory<Page>(start);
  const page = nav.page;
  const setPage = nav.go;
  const HOME: Page = { page: "home" };
  const [form, setForm] = useState<ProjectForm>(emptyForm());
  const [formError, setFormError] = useState<string | null>(null);
  const [local, setLocal] = useState<string | null>(null);
  const [models, setModels] = useState<KiroModels | null>(null);
  const wantModels = page.page === "edit";
  useEffect(() => {
    if (!wantModels || models !== null || api.getModels === undefined) return;
    let live = true;
    api.getModels().then((m) => { if (live) setModels(m); }, () => undefined);
    return () => { live = false; };
  }, [wantModels, models, api]);
  const starting = useRef<{ projectId: string; known: Set<string> } | null>(null);

  // A session started here opens as soon as its `agent.session` arrives.
  useEffect(() => {
    const wait = starting.current;
    if (wait === null) return;
    const fresh = agent.order.find((id) => !wait.known.has(id) && agent.sessions[id]?.row.project_id === wait.projectId);
    if (fresh !== undefined) {
      starting.current = null;
      setPage({ page: "session", sessionId: fresh });
    }
  }, [agent.order, agent.sessions, setPage]);

  const [unseen, setUnseen] = useState<Record<string, UnseenCounts>>({});
  const reports = props.reports;
  const projectKey = agent.projects.map((p) => p.project_id).join(",");
  const loadUnseen = (): void => {
    if (reports === undefined) return;
    for (const p of agent.projects) {
      reports.unseen(p.project_id).then(
        (u) => { setUnseen((prev) => ({ ...prev, [p.project_id]: u })); },
        () => undefined,
      );
    }
  };
  useEffect(() => {
    if (page.page === "home") loadUnseen();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [page.page, projectKey, reports]);

  const projectName = (id: string): string => agent.projects.find((p) => p.project_id === id)?.name ?? id;
  const note = (text: string | null): void => { setLocal(text); };

  const rows = buildHomeRows(agent.projects, sessionRows(agent), pendingByProject(agent), true);

  const guarded = (fn: () => Promise<unknown>): void => {
    note(null);
    fn().catch((e: unknown) => { note(fail(e)); });
  };

  const startSession = (projectId: string): void => {
    note(null);
    starting.current = { projectId, known: new Set(agent.order) };
    feed.expectOwnStart();
    const backend = agent.details[projectId]?.default_backend ?? null;
    void send("agent.control", startRequest(projectId, backend)).catch((e: unknown) => { note(fail(e)); });
  };

  const openSession = (sessionId: string): void => {
    feed.open(sessionId);
    setPage({ page: "session", sessionId });
  };

  /** A link of a report or a brief: open the audit page at its item. */
  /** A stored CSP opens in a new tab. If the browser blocks the tab, it opens here instead. */
  const openCsp = (messageId: string, index?: number): void => {
    note(null);
    const view = index === undefined ? { view: "csp" as const, messageId } : { view: "csp" as const, messageId, claim: index };
    if (typeof window !== "undefined" && openInNewTab(window, view)) return;
    note("The browser blocked the new tab, so the CSP is open here.");
    setPage(index === undefined ? { page: "claim", messageId } : { page: "claim", messageId, index });
  };

  const openTarget = (target: RefTarget): void => {
    if (target.kind === "claim") {
      openCsp(target.messageId, target.index);
      return;
    }
    const place = auditPlace(target);
    if (place === null) {
      note("This link cannot be opened here.");
      return;
    }
    note(null);
    setPage(place.target === undefined
      ? { page: "audit", sessionId: place.sessionId }
      : { page: "audit", sessionId: place.sessionId, target: place.target });
  };

  const save = (projectId: string | null): void => {
    setFormError(null);
    const body = toRequestBody(form);
    (projectId === null ? api.create(body) : api.edit(projectId, body)).then(
      () => { nav.back(HOME); },
      (e: unknown) => { setFormError(fail(e)); },
    );
  };

  let body: ReactElement;
  switch (page.page) {
    case "home":
      body = (
        <ProjectHome
          rows={rows}
          onCreate={() => { setForm(emptyForm()); setFormError(null); setPage({ page: "edit", projectId: null }); }}
          onEdit={(id) => {
            const p = agent.details[id];
            setForm(p ? formFromProject(p) : emptyForm());
            setFormError(null);
            setPage({ page: "edit", projectId: id });
          }}
          onArchive={(id) => { guarded(() => api.archive(id)); }}
          onUnarchive={(id) => { guarded(() => api.unarchive(id)); }}
          onOpenSession={openSession}
          onStartSession={startSession}
          onSources={(id) => { setPage({ page: "sources", projectId: id }); }}
          onBudget={(id) => { setPage({ page: "budget", projectId: id }); }}
          onMetrics={(id) => { setPage({ page: "metrics", projectId: id }); }}
          onInspect={(id) => { setPage({ page: "inspect", projectId: id }); }}
          {...(reports !== undefined ? { unseen, onReport: (id: string) => { setPage({ page: "report", projectId: id }); } } : {})}
        />
      );
      break;
    case "edit":
      body = (
        <ProjectEditor
          form={form}
          projectId={page.projectId}
          error={formError}
          models={models}
          onChange={setForm}
          onSave={() => { if (validateForm(form).length === 0) save(page.projectId); }}
          onCancel={() => { nav.back(HOME); }}
        />
      );
      break;
    case "session":
      body = (
        <SessionPage
          {...props}
          sessionId={page.sessionId}
          note={note}
          onAudit={() => { setPage({ page: "audit", sessionId: page.sessionId }); }}
          onTarget={openTarget}
        />
      );
      break;
    case "audit":
      body = props.audit === undefined ? (
        <p role="alert" data-testid="page-error">Audit is not available.</p>
      ) : (
        <AuditPage
          sessionId={page.sessionId}
          {...(page.target !== undefined ? { target: page.target } : {})}
          api={props.audit}
          onOpenCsp={(messageId) => { openCsp(messageId); }}
          onBack={() => { nav.back({ page: "session", sessionId: page.sessionId }); }}
          onDeleted={() => { setPage(HOME, { replace: true }); }}
        />
      );
      break;
    case "claim":
      body = props.audit === undefined ? (
        <p role="alert" data-testid="page-error">Audit is not available.</p>
      ) : (
        <ClaimPage
          messageId={page.messageId}
          {...(page.index !== undefined ? { index: page.index } : {})}
          api={props.audit}
          onBack={() => { nav.back(HOME); }}
        />
      );
      break;
    case "sources":
      body = (
        <Loaded<{ sources: SourceRow[]; skipped: SourceSkip[] }> key="sources" load={() => api.getSources(page.projectId)} deps={page.projectId}>
          {(v) => <SourcesPage projectName={projectName(page.projectId)} sources={v.sources} skipped={v.skipped} />}
        </Loaded>
      );
      break;
    case "budget":
      body = (
        <Loaded<BudgetRow[]> key="budget" load={() => api.getBudgets(page.projectId)} deps={page.projectId}>
          {(v) => <BudgetPage projectName={projectName(page.projectId)} budgets={v} />}
        </Loaded>
      );
      break;
    case "metrics":
      body = (
        <Loaded<ProjectMetrics> key="metrics" load={() => api.getMetrics(page.projectId)} deps={page.projectId}>
          {(v) => <MetricsPage projectName={projectName(page.projectId)} metrics={v} />}
        </Loaded>
      );
      break;
    case "inspect":
      body = (
        <Loaded<InspectReport> key="inspect" load={() => api.getInspect(page.projectId)} deps={page.projectId}>
          {(v) => <InspectorPage projectName={projectName(page.projectId)} report={v} />}
        </Loaded>
      );
      break;
    case "doctor":
      body = (
        <Loaded<DoctorReport> key="doctor" load={() => api.getDoctor()} deps="doctor">
          {(v) => <DoctorPage report={v} />}
        </Loaded>
      );
      break;
    case "report":
      body = reports === undefined ? (
        <p role="alert" data-testid="page-error">Reports are not available.</p>
      ) : (
        <ReportPage
          projectId={page.projectId}
          projectName={projectName(page.projectId)}
          api={reports}
          onOpenTarget={openTarget}
          onSeen={loadUnseen}
        />
      );
      break;
    case "ungated":
      body = (
        <UngatedReview
          entries={props.ledger}
          onResolve={(id) => { void send(RESOLVE_REQUEST_TYPE, resolveRequest(id)).catch(() => undefined); }}
        />
      );
      break;
    case "chat":
      body = props.chat;
      break;
  }

  const notice = local ?? agent.notice;
  const waiting = waitingApprovals(agent);
  const toReview = [...openUngatedBySession(props.ledger).entries()];
  const reviewCount = toReview.reduce((n, [, list]) => n + list.length, 0);
  return (
    <div data-testid="app-shell" data-page={page.page}>
      <nav aria-label="Pages">
        <button
          type="button"
          data-nav="back"
          aria-label="Go back"
          disabled={!nav.canGoBack}
          onClick={() => { nav.back(HOME); }}
        >
          ← Back
        </button>
        <button type="button" data-nav="home" onClick={() => { setPage({ page: "home" }); }}>Projects</button>
        <button
          type="button"
          data-nav="ungated"
          data-attention={reviewCount > 0 ? "true" : "false"}
          onClick={() => { setPage({ page: "ungated" }); }}
        >
          {reviewCount > 0 ? `Review needed (${String(reviewCount)})` : "Ungated actions"}
        </button>
        <button type="button" data-nav="doctor" onClick={() => { setPage({ page: "doctor" }); }}>Doctor</button>
        <button type="button" data-nav="chat" onClick={() => { setPage({ page: "chat" }); }}>Chat</button>
      </nav>
      {waiting.length > 0 && (
        <section role="alert" aria-label="Approvals waiting" data-testid="approvals-banner">
          <h2>{waiting.length === 1 ? "1 approval is waiting for you" : `${String(waiting.length)} approvals are waiting for you`}</h2>
          <ul>
            {waiting.map((w) => (
              <li key={w.proposalId} data-proposal-id={w.proposalId}>
                <span>
                  <strong>{projectName(w.projectId)}</strong>: {w.gist}
                </span>
                <button type="button" data-action="review-approval" onClick={() => { openSession(w.sessionId); }}>
                  Review and approve
                </button>
              </li>
            ))}
          </ul>
        </section>
      )}
      {toReview.length > 0 && !(page.page === "session" && toReview.length === 1 && toReview[0]?.[0] === page.sessionId) && (
        <section role="alert" className="review-banner" aria-label="Review needed" data-testid="review-banner">
          <h2>{reviewCount === 1 ? "1 action needs your review" : `${String(reviewCount)} actions need your review`}</h2>
          <ul>
            {toReview.map(([sid, list]) => {
              const projectId = agent.sessions[sid]?.row.project_id;
              return (
                <li key={sid} data-session-id={sid}>
                  <span>
                    <strong>{projectId !== undefined ? projectName(projectId) : "A session"}</strong>: the agent ran{" "}
                    {list.length === 1 ? "1 action" : `${String(list.length)} actions`} without approval.
                  </span>
                  {page.page === "session" && page.sessionId === sid ? (
                    <span> It is shown below.</span>
                  ) : (
                    <button type="button" data-action="open-review" onClick={() => { openSession(sid); }}>Review now</button>
                  )}
                </li>
              );
            })}
          </ul>
        </section>
      )}
      {agent.deskOpen !== null && (
        <div role="status" data-testid="desk-open-banner">
          Open on desk: turn {agent.deskOpen.turn_index}.{" "}
          <button
            type="button"
            data-action="open-desk"
            onClick={() => {
              const id = agent.deskOpen?.agent_session_id;
              dispatchAgent({ kind: "dismiss_desk_open" });
              if (id !== undefined) openSession(id);
            }}
          >
            Open
          </button>
        </div>
      )}
      {notice !== null && <p role="alert" data-testid="agent-notice">{notice}</p>}
      {body}
    </div>
  );
}

function SessionPage(
  props: AppShellProps & {
    sessionId: string;
    note: (t: string | null) => void;
    onAudit: () => void;
    onTarget: (target: RefTarget) => void;
  },
): ReactElement {
  const { agent, send, sessionId } = props;
  const entry = agent.sessions[sessionId];
  const input = useMemo(() => agentViewInput(agent, sessionId, viewport()), [agent, sessionId]);
  const actions = useMemo(
    () =>
      sessionActionsFor({
        sessionId,
        send,
        notify: props.note,
        open: (action) => {
          const target = targetOfAction(action);
          if (target !== null) props.onTarget(target);
        },
      }),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [sessionId, send, props.note, props.onTarget],
  );
  if (entry === undefined || input === null) return <p role="alert" data-testid="session-missing">Session not found.</p>;
  const caps = sessionCapabilities(entry.caps);
  return (
    <SessionView
      sessionId={sessionId}
      input={input}
      caps={caps}
      {...(entry.mode !== null ? { currentMode: entry.mode } : {})}
      actions={actions}
      send={send}
      fetchJson={props.fetchJson}
      onAudit={props.onAudit}
      onPrompt={(text) => {
        props.dispatchAgent({ kind: "prompt", sessionId, text });
        void send("agent.prompt", promptRequest(sessionId, text)).catch(() => undefined);
      }}
      onAnswered={(proposalId, outcome) => { props.dispatchAgent({ kind: "answered", proposalId, outcome }); }}
      review={{
        entries: openUngatedBySession(props.ledger).get(sessionId) ?? [],
        onResolve: (id) => { void send(RESOLVE_REQUEST_TYPE, resolveRequest(id)).catch(() => undefined); },
      }}
      {...(props.confirmDelayMs !== undefined ? { confirmDelayMs: props.confirmDelayMs } : {})}
    />
  );
}
