// Page switching for the agent screens (Wave 4 wiring). No router library: the address bar and
// the `#token=` fragment stay as they are. The text slice is the `chat` page, unchanged.
import { useEffect, useMemo, useRef, useState } from "react";
import type { Dispatch, ReactElement } from "react";
import { SessionView, agentViewInput, pendingByProject, sessionActionsFor, sessionCapabilities, sessionRows } from "../agent";
import type { AgentAction, AgentFeed, AgentState } from "../agent";
import type { LedgerEntryView } from "../ledger";
import {
  BudgetPage,
  ProjectApiError,
  ProjectEditor,
  ProjectHome,
  SourcesPage,
  UngatedReview,
  buildHomeRows,
  emptyForm,
  formFromProject,
  toRequestBody,
  validateForm,
} from "../projects";
import type { BudgetRow, ProjectApi, ProjectForm, SourceRow, SourceSkip } from "../projects";
import { RESOLVE_REQUEST_TYPE, promptRequest, resolveRequest, startRequest } from "../wire/answers";
import type { SendFn } from "../wire/answers";

export type Page =
  | { page: "home" }
  | { page: "edit"; projectId: string | null }
  | { page: "session"; sessionId: string }
  | { page: "sources"; projectId: string }
  | { page: "budget"; projectId: string }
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
  const [page, setPage] = useState<Page>({ page: "home" });
  const [form, setForm] = useState<ProjectForm>(emptyForm());
  const [formError, setFormError] = useState<string | null>(null);
  const [local, setLocal] = useState<string | null>(null);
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
  }, [agent.order, agent.sessions]);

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

  const save = (projectId: string | null): void => {
    setFormError(null);
    const body = toRequestBody(form);
    (projectId === null ? api.create(body) : api.edit(projectId, body)).then(
      () => { setPage({ page: "home" }); },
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
        />
      );
      break;
    case "edit":
      body = (
        <ProjectEditor
          form={form}
          projectId={page.projectId}
          error={formError}
          onChange={setForm}
          onSave={() => { if (validateForm(form).length === 0) save(page.projectId); }}
          onCancel={() => { setPage({ page: "home" }); }}
        />
      );
      break;
    case "session":
      body = (
        <SessionPage
          {...props}
          sessionId={page.sessionId}
          note={note}
        />
      );
      break;
    case "sources":
      body = (
        <Loaded<{ sources: SourceRow[]; skipped: SourceSkip[] }> load={() => api.getSources(page.projectId)} deps={page.projectId}>
          {(v) => <SourcesPage projectName={projectName(page.projectId)} sources={v.sources} skipped={v.skipped} />}
        </Loaded>
      );
      break;
    case "budget":
      body = (
        <Loaded<BudgetRow[]> load={() => api.getBudgets(page.projectId)} deps={page.projectId}>
          {(v) => <BudgetPage projectName={projectName(page.projectId)} budgets={v} />}
        </Loaded>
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
  return (
    <div data-testid="app-shell" data-page={page.page}>
      <nav aria-label="Pages">
        <button type="button" data-nav="home" onClick={() => { setPage({ page: "home" }); }}>Projects</button>
        <button type="button" data-nav="ungated" onClick={() => { setPage({ page: "ungated" }); }}>Ungated actions</button>
        <button type="button" data-nav="chat" onClick={() => { setPage({ page: "chat" }); }}>Chat</button>
      </nav>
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

function SessionPage(props: AppShellProps & { sessionId: string; note: (t: string | null) => void }): ReactElement {
  const { agent, send, sessionId } = props;
  const entry = agent.sessions[sessionId];
  const input = useMemo(() => agentViewInput(agent, sessionId, viewport()), [agent, sessionId]);
  const actions = useMemo(
    () =>
      sessionActionsFor({ sessionId, send, notify: props.note }),
    [sessionId, send, props.note],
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
      onPrompt={(text) => {
        props.dispatchAgent({ kind: "prompt", sessionId, text });
        void send("agent.prompt", promptRequest(sessionId, text)).catch(() => undefined);
      }}
      onAnswered={(proposalId, outcome) => { props.dispatchAgent({ kind: "answered", proposalId, outcome }); }}
      {...(props.confirmDelayMs !== undefined ? { confirmDelayMs: props.confirmDelayMs } : {})}
    />
  );
}
