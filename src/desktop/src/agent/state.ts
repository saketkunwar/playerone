/**
 * Agent state for the Desktop_Client: a pure reducer from wire envelopes (and three local actions)
 * to what the session screens show, and a selector that builds the Agent_View_Compiler input
 * (design A11, A12; Req 2.8, 4.6, 6, 8.1, 14.2, 16.3).
 *
 * Event order and gap repair are done before the reducer by `AgentFeed` (feed.ts), which uses the
 * existing `AgentEventApplier`. The reducer assumes ordered `agent.event`s.
 *
 * OPEN POINTS (the spec is silent):
 * - `agent.event` carries no turn number. A turn is the run of events up to a `TURN_END`, so the
 *   k-th `TURN_END` closes turn "k", which is the `turn_index` of `agent.facts`.
 * - An approval card is removed when this client answers it (the backend sends the withdrawal to
 *   the other clients only). A refused answer arrives as a `notice`.
 * - The prompt of a turn is known only to the client that sent it; a replayed turn shows no prompt.
 */
import type { CspView } from "../compiler";
import type { Envelope } from "../wire";
import { parseProject, parseProjectList } from "../projects/model";
import type { Project, ProjectSummary, SessionRow } from "../projects/model";
import type {
  AgentSurface,
  AgentViewInput,
  PendingApprovalInput,
  PresenterCspInput,
  TurnFactsInput,
  TurnSummary,
  UsageInput,
  ViewportInput,
} from "./model";
import type { SessionCapabilities } from "./sessionUi";

type Rec = Record<string, unknown>;
const isRec = (v: unknown): v is Rec => typeof v === "object" && v !== null && !Array.isArray(v);
const str = (v: unknown): string => (typeof v === "string" ? v : "");
const recs = (v: unknown): Rec[] => (Array.isArray(v) ? v.filter(isRec) : []);
const num = (v: unknown): number | null => (typeof v === "number" && Number.isFinite(v) ? v : null);

/** Backend capabilities as `agent.session` carries them (Req 2.8). */
export interface BackendCaps {
  tools: boolean;
  permissions: boolean;
  resume: boolean;
  modes: boolean;
  usage: boolean;
  available_modes: string[];
}

export function parseCaps(v: unknown): BackendCaps | null {
  if (!isRec(v)) return null;
  return {
    tools: v["tools"] === true,
    permissions: v["permissions"] === true,
    resume: v["resume"] === true,
    modes: v["modes"] === true,
    usage: v["usage"] === true,
    available_modes: Array.isArray(v["available_modes"]) ? v["available_modes"].filter((m): m is string => typeof m === "string") : [],
  };
}

/**
 * The controls a session may show. A capability the backend does not advertise is false, so its
 * control is hidden (Req 2.8). The wire has no compaction or run-check message, so those stay false.
 */
export function sessionCapabilities(caps: BackendCaps | null): SessionCapabilities {
  return {
    usage: caps?.usage === true,
    modes: caps?.modes === true,
    available_modes: caps?.modes === true ? caps.available_modes : [],
    compaction: false,
    runCheck: false,
    resume: caps?.resume === true,
  };
}

export interface FactsEntry extends TurnFactsInput {
  stop_reason: string;
  presenter_status: string;
  presenter_message_id: string | null;
}

export interface SessionEntry {
  row: SessionRow;
  mode: string | null;
  caps: BackendCaps | null;
  turns: TurnSummary[];
  /** Number of TURN_END events applied. */
  turnsEnded: number;
  /** True while the last element of `turns` is still receiving events. */
  turnOpen: boolean;
  approvals: PendingApprovalInput[];
  facts: Record<string, FactsEntry>;
  usage: UsageInput;
  raw: unknown[];
  /** Prompts sent while a turn runs; the next turn takes the first. */
  queued: string[];
}

export interface AgentState {
  projects: ProjectSummary[];
  /** Full Project records from `project.list` (the desktop receives all fields), by id. */
  details: Record<string, Project>;
  sessions: Record<string, SessionEntry>;
  /** Session ids in the order first seen. */
  order: string[];
  /** Presenter CSPs by `message_id`. */
  csp: Record<string, CspView>;
  deskOpen: { agent_session_id: string; turn_index: number } | null;
  notice: string | null;
}

export const INITIAL_AGENT_STATE: AgentState = {
  projects: [],
  details: {},
  sessions: {},
  order: [],
  csp: {},
  deskOpen: null,
  notice: null,
};

export type AgentAction =
  | { kind: "env"; env: Envelope }
  | { kind: "prompt"; sessionId: string; text: string }
  | { kind: "answered"; proposalId: string; outcome: "APPROVED" | "DECLINED" }
  | { kind: "dismiss_desk_open" };

const RAW_LIMIT = 500;
const EMPTY_USAGE: UsageInput = { credits: 0, tokens: 0, context_percent: 0 };

function newEntry(row: SessionRow): SessionEntry {
  return {
    row,
    mode: null,
    caps: null,
    turns: [],
    turnsEnded: 0,
    turnOpen: false,
    approvals: [],
    facts: {},
    usage: EMPTY_USAGE,
    raw: [],
    queued: [],
  };
}

export function parseSessionRow(raw: unknown): SessionRow | null {
  if (!isRec(raw)) return null;
  const id = str(raw["agent_session_id"]);
  const project = str(raw["project_id"]);
  if (id === "" || project === "") return null;
  const title = str(raw["title"]);
  const verdict = raw["verdict"];
  return {
    agent_session_id: id,
    project_id: project,
    status: str(raw["status"]) || "IDLE",
    ...(title !== "" ? { title } : {}),
    ...(typeof verdict === "string" ? { verdict } : {}),
    ...(typeof raw["hold"] === "number" && raw["hold"] > 0 ? { hold: Math.floor(raw["hold"]) } : {}),
  };
}

function withSession(state: AgentState, id: string, fn: (e: SessionEntry) => SessionEntry): AgentState {
  const entry = state.sessions[id];
  if (entry === undefined) return state;
  return { ...state, sessions: { ...state.sessions, [id]: fn(entry) } };
}

function openTurn(e: SessionEntry): SessionEntry {
  if (e.turnOpen) return e;
  const [prompt = "", ...rest] = e.queued;
  const turn: TurnSummary = { turn_id: String(e.turnsEnded + 1), prompt, agent_text: "" };
  return { ...e, turns: [...e.turns, turn], turnOpen: true, queued: rest };
}

function editTurn(e: SessionEntry, fn: (t: TurnSummary) => TurnSummary): SessionEntry {
  const opened = openTurn(e);
  const turns = opened.turns.slice();
  const last = turns[turns.length - 1];
  if (last === undefined) return opened;
  turns[turns.length - 1] = fn(last);
  return { ...opened, turns };
}

function toolOutput(content: unknown): string {
  return recs(content)
    .map((c) => {
      const inner = c["content"];
      if (isRec(inner) && typeof inner["text"] === "string") return inner["text"];
      return typeof c["text"] === "string" ? c["text"] : "";
    })
    .filter((t) => t !== "")
    .join("\n");
}

function applyEvent(e: SessionEntry, kind: string, p: Rec): SessionEntry {
  const raw = [...e.raw, { kind, payload: p }].slice(-RAW_LIMIT);
  const base = { ...e, raw };
  switch (kind) {
    case "MESSAGE_CHUNK":
      return editTurn(base, (t) => ({ ...t, agent_text: t.agent_text + str(p["text"]) }));
    case "PLAN":
      return editTurn(base, (t) => ({
        ...t,
        plan: recs(p["entries"]).map((x) => ({ text: str(x["content"]) || str(x["text"]), status: str(x["status"]) })),
      }));
    case "TOOL_CALL": {
      const id = str(p["toolCallId"]);
      return editTurn(base, (t) => ({
        ...t,
        tool_calls: [
          ...(t.tool_calls ?? []).filter((c) => c.id !== id),
          { id, title: str(p["title"]) || id, status: str(p["status"]) || "pending", output: toolOutput(p["content"]) },
        ],
      }));
    }
    case "TOOL_CALL_UPDATE": {
      const id = str(p["toolCallId"]);
      const output = toolOutput(p["content"]);
      return editTurn(base, (t) => ({
        ...t,
        tool_calls: (t.tool_calls ?? []).map((c) =>
          c.id !== id ? c : { ...c, status: str(p["status"]) || c.status, ...(output !== "" ? { output } : {}) },
        ),
      }));
    }
    case "STATUS": {
      const status = str(p["status"]);
      return status === "" ? base : { ...base, row: { ...base.row, status } };
    }
    case "USAGE": {
      const u = base.usage;
      const input = num(p["input_tokens"]);
      const output = num(p["output_tokens"]);
      return {
        ...base,
        usage: {
          credits: num(p["credits"]) ?? u.credits,
          tokens: input !== null || output !== null ? (input ?? 0) + (output ?? 0) : u.tokens,
          context_percent: num(p["context_percent"]) ?? u.context_percent,
        },
      };
    }
    case "TURN_END": {
      const closed = openTurn(base);
      return { ...closed, turnOpen: false, turnsEnded: closed.turnsEnded + 1 };
    }
    default:
      return base; // THOUGHT_CHUNK, PERMISSION_REQUEST (the card comes from hitl.request), BACKEND_ERROR, RAW
  }
}

const KNOWN_SURFACES: readonly string[] = ["VOICE", "TAP", "DESKTOP_DIFF"];

/** Pending approval from an agent `hitl.request`; null for a text-slice request. */
export function approvalFromRequest(env: Envelope): { sessionId: string; approval: PendingApprovalInput } | null {
  const p = env.payload;
  const sessionId = str(p["agent_session_id"]);
  const proposalId = str(p["proposal_id"]);
  if (sessionId === "" || proposalId === "") return null;
  const surfaces = (Array.isArray(p["allowed_surfaces"]) ? p["allowed_surfaces"] : []).filter(
    (s): s is AgentSurface => typeof s === "string" && KNOWN_SURFACES.includes(s),
  );
  const action = isRec(p["action"]) ? p["action"] : {};
  const view = isRec(action["view"]) ? action["view"] : {};
  const kind = str(view["kind"]) || str(action["kind"]);
  const lines = (Array.isArray(view["lines"]) ? view["lines"] : []).filter((l): l is string => typeof l === "string");
  const approval: PendingApprovalInput = {
    proposal_id: proposalId,
    created_at: String(env.ts).padStart(16, "0"),
    summary: str(p["summary"]),
    allowed_surfaces: surfaces,
    files: [],
  };
  if (kind === "FILE_WRITE" && lines.length > 0) {
    // Req 9.12: a FILE_WRITE view is the target path followed by the unified diff of before and after.
    approval.files = [{ path: lines[0] ?? "", diff: lines.slice(1).join("\n") }];
  } else {
    approval.action_kind = kind;
    approval.lines = lines;
  }
  return { sessionId, approval };
}

function factsEntry(p: Rec): FactsEntry | null {
  const f = p["facts"];
  if (!isRec(f)) return null;
  return {
    rows: recs(f["rows"]).map((r) => ({ label: str(r["label"]), value: str(r["value"]) })),
    files_changed: (Array.isArray(f["files_changed"]) ? f["files_changed"] : []).filter((x): x is string => typeof x === "string"),
    ungated: (Array.isArray(f["ungated"]) ? f["ungated"] : []).filter((x): x is string => typeof x === "string"),
    stop_reason: str(f["stop_reason"]),
    presenter_status: str(f["presenter_status"]) || "PENDING",
    presenter_message_id: typeof f["presenter_message_id"] === "string" ? f["presenter_message_id"] : null,
  };
}

function isCspView(v: unknown): v is CspView {
  return isRec(v) && typeof v["message_id"] === "string" && isRec(v["epistemic_summary"]) && isRec(v["spoken_projection"]);
}

function reduceEnv(state: AgentState, env: Envelope): AgentState {
  const p = env.payload;
  switch (env.type) {
    case "project.list":
    {
      const details: Record<string, Project> = {};
      for (const raw of Array.isArray(p["projects"]) ? p["projects"] : []) {
        const project = parseProject(raw);
        if (project !== null) details[project.project_id] = project;
      }
      return { ...state, projects: parseProjectList(p), details };
    }
    case "agent.session": {
      const s = p["session"];
      const row = parseSessionRow(s);
      if (row === null || !isRec(s)) return state;
      const known = state.sessions[row.agent_session_id];
      const entry = known ?? newEntry(row);
      const mode = typeof s["mode"] === "string" ? s["mode"] : entry.mode;
      const next: SessionEntry = { ...entry, row: { ...entry.row, ...row }, mode, caps: parseCaps(s["capabilities"]) ?? entry.caps };
      return {
        ...state,
        sessions: { ...state.sessions, [row.agent_session_id]: next },
        order: known === undefined ? [...state.order, row.agent_session_id] : state.order,
      };
    }
    case "agent.event": {
      const event = p["event"];
      if (!isRec(event) || !isRec(event["payload"])) return state;
      return withSession(state, str(p["agent_session_id"]), (e) => applyEvent(e, str(event["kind"]), event["payload"] as Rec));
    }
    case "agent.facts": {
      const facts = factsEntry(p);
      const turn = num(p["turn_index"]);
      if (facts === null || turn === null) return state;
      return withSession(state, str(p["agent_session_id"]), (e) => ({ ...e, facts: { ...e.facts, [String(turn)]: facts } }));
    }
    case "hitl.request": {
      const found = approvalFromRequest(env);
      if (found === null) return state;
      return withSession(state, found.sessionId, (e) => ({
        ...e,
        approvals: [...e.approvals.filter((a) => a.proposal_id !== found.approval.proposal_id), found.approval],
      }));
    }
    case "hitl.request.withdrawn":
      return dropApproval(state, str(p["proposal_id"]));
    case "csp.ready": {
      const csp = p["csp"];
      return isCspView(csp) ? { ...state, csp: { ...state.csp, [csp.message_id]: csp } } : state;
    }
    case "desk.open": {
      const id = str(p["agent_session_id"]);
      const turn = num(p["turn_index"]);
      return id === "" || turn === null ? state : { ...state, deskOpen: { agent_session_id: id, turn_index: turn } };
    }
    case "notice": {
      const code = str(p["code"]);
      return code === "" || TIMING.has(code) ? state : { ...state, notice: code };
    }
    default:
      return state;
  }
}

const TIMING: ReadonlySet<string> = new Set(["SPEECH_STARTED", "SPEECH_ENDED", "USER_TURN_STARTED"]);

function dropApproval(state: AgentState, proposalId: string, outcome?: string): AgentState {
  const owner = state.order.find((id) => state.sessions[id]?.approvals.some((a) => a.proposal_id === proposalId));
  if (owner === undefined) return state;
  return withSession(state, owner, (e) => {
    const next = { ...e, approvals: e.approvals.filter((a) => a.proposal_id !== proposalId) };
    if (outcome === undefined) return next;
    // The decision belongs to the turn that is running (the agent waits inside it).
    return editTurn(next, (t) => ({ ...t, decisions: [...(t.decisions ?? []), { proposal_id: proposalId, outcome }] }));
  });
}

export function reduceAgent(state: AgentState, action: AgentAction): AgentState {
  switch (action.kind) {
    case "env":
      return reduceEnv(state, action.env);
    case "prompt":
      return withSession(state, action.sessionId, (e) => {
        if (e.turnOpen) return { ...e, queued: [...e.queued, action.text] };
        return openTurn({ ...e, queued: [action.text, ...e.queued] });
      });
    case "answered":
      return dropApproval(state, action.proposalId, action.outcome);
    case "dismiss_desk_open":
      return { ...state, deskOpen: null };
  }
}

/** One approval waiting for the person, with where it is and what it is in plain words. */
export interface WaitingApproval {
  sessionId: string;
  projectId: string;
  proposalId: string;
  /** The approval CSP's headline when the backend sent one, else the request's own summary. */
  gist: string;
  prompt: string;
}

/** Every pending approval of every session, oldest first. The approval CSP carries its proposal, so it names the gist. */
export function approvalGists(state: AgentState): Map<string, { headline: string; prompt: string }> {
  const gists = new Map<string, { headline: string; prompt: string }>();
  for (const csp of Object.values(state.csp)) {
    const proposal = (csp as unknown as Record<string, unknown>)["hitl_proposal"];
    const pid = isRec(proposal) ? proposal["proposal_id"] : undefined;
    const spoken = csp.spoken_projection as unknown as Record<string, unknown>;
    if (typeof pid === "string" && typeof spoken["bluf_headline"] === "string") {
      gists.set(pid, { headline: spoken["bluf_headline"], prompt: typeof spoken["voice_options_prompt"] === "string" ? spoken["voice_options_prompt"] : "" });
    }
  }
  return gists;
}

export function waitingApprovals(state: AgentState): WaitingApproval[] {
  const gists = approvalGists(state);
  const out: Array<WaitingApproval & { created: string }> = [];
  for (const id of state.order) {
    const e = state.sessions[id];
    if (e === undefined) continue;
    for (const a of e.approvals) {
      const g = gists.get(a.proposal_id);
      out.push({ sessionId: id, projectId: e.row.project_id, proposalId: a.proposal_id, gist: g?.headline ?? a.summary, prompt: g?.prompt ?? "", created: a.created_at });
    }
  }
  return out.sort((x, y) => (x.created < y.created ? -1 : x.created > y.created ? 1 : 0)).map(({ created: _c, ...w }) => w);
}

/** Number of pending approvals per Project (Req 14.8). */
export function pendingByProject(state: AgentState): Record<string, number> {
  const out: Record<string, number> = {};
  for (const id of state.order) {
    const e = state.sessions[id];
    if (e !== undefined) out[e.row.project_id] = (out[e.row.project_id] ?? 0) + e.approvals.length;
  }
  return out;
}

export function sessionRows(state: AgentState): SessionRow[] {
  return state.order.flatMap((id) => {
    const e = state.sessions[id];
    return e === undefined ? [] : [e.row];
  });
}

function presenterInput(csp: CspView): PresenterCspInput {
  if (csp.system_error) return { system_error: true };
  return {
    system_error: false,
    bluf_headline: csp.spoken_projection.bluf_headline,
    derivation: csp.epistemic_summary.dominant_derivation,
    csp,
  };
}

/** The Agent_View_Compiler input of one session. `render_cell` is set by the caller's view. */
export function agentViewInput(state: AgentState, sessionId: string, viewport: ViewportInput): AgentViewInput | null {
  const e = state.sessions[sessionId];
  if (e === undefined) return null;
  const gistsOf = approvalGists(state);
  const facts_by_turn: Record<string, TurnFactsInput> = {};
  const csp_by_turn: Record<string, PresenterCspInput> = {};
  for (const [turn, f] of Object.entries(e.facts)) {
    facts_by_turn[turn] = { rows: f.rows, files_changed: f.files_changed, ungated: f.ungated };
    const csp = f.presenter_message_id === null ? undefined : state.csp[f.presenter_message_id];
    if (csp !== undefined) csp_by_turn[turn] = presenterInput(csp);
  }
  return {
    session: {
      status: e.row.status,
      ...(e.row.title !== undefined ? { title: e.row.title } : {}),
      ...(e.row.hold !== undefined ? { hold: e.row.hold } : {}),
    },
    turns: e.turns,
    // The card's title is the approval CSP's plain headline when there is one; its diff or command is below it.
    pending_approvals: e.approvals.map((a) => ({ ...a, summary: gistsOf.get(a.proposal_id)?.headline ?? a.summary })),
    facts_by_turn,
    csp_by_turn,
    check_runs: [],
    usage: e.usage,
    raw_events: e.raw,
    render_cell: "DEEP_AUDIT_DESKTOP",
    viewport,
  };
}
