// Application state for the text slice: a pure reducer over inbound Wire_Protocol envelopes
// (Req 6.3, 22.3, 22.5). Rendering uses the backend's `render_cell`, never a local guess.
import { compile, RENDER_CELL_REGISTRY } from "../compiler";
import type { CognitiveMode, CspView, HitlProposal, DeviceClassName, RenderCell, RenderPlan, Surface } from "../compiler";
import type { Envelope } from "../wire";
import { applyLedgerUpdate, type LedgerEntryView } from "../ledger";
import type { AwaitingProposal } from "../mode";

export interface AppState {
  connected: boolean;
  csp: CspView | null;
  plan: RenderPlan | null;
  awaiting: AwaitingProposal | null;
  ledger: LedgerEntryView[];
  notice: string | null;
  /** `message_id` whose speech is playing (between SPEECH_STARTED and SPEECH_ENDED), else null. */
  speakingMessageId: string | null;
}

export const INITIAL_STATE: AppState = {
  connected: false,
  csp: null,
  plan: null,
  awaiting: null,
  ledger: [],
  notice: null,
  speakingMessageId: null,
};

const CELLS = new Map<string, { mode: CognitiveMode; device: DeviceClassName }>();
for (const [mode, devices] of Object.entries(RENDER_CELL_REGISTRY)) {
  for (const [device, cell] of Object.entries(devices)) {
    CELLS.set(cell, { mode: mode as CognitiveMode, device: device as DeviceClassName });
  }
}

/** The mode and device a Render_Cell identifier stands for; null for an unknown identifier. */
export function cellParts(cell: unknown): { mode: CognitiveMode; device: DeviceClassName } | null {
  return typeof cell === "string" ? (CELLS.get(cell) ?? null) : null;
}

function isRecord(v: unknown): v is Record<string, unknown> {
  return typeof v === "object" && v !== null && !Array.isArray(v);
}

function isCspView(v: unknown): v is CspView {
  return isRecord(v) && typeof v["message_id"] === "string" && isRecord(v["epistemic_summary"]);
}

export function setConnected(state: AppState, connected: boolean): AppState {
  return connected ? { ...state, connected } : { ...state, connected, speakingMessageId: null };
}

/** D-12 timing notices: they drive the pulse and are not shown as alerts. */
const TIMING_CODES: ReadonlySet<string> = new Set(["SPEECH_STARTED", "SPEECH_ENDED", "USER_TURN_STARTED"]);

/** Stop pulsing at once: local barge-in or a `control` stop (design, Glanceable constraints). */
export function stopSpeaking(state: AppState): AppState {
  return state.speakingMessageId === null ? state : { ...state, speakingMessageId: null };
}

function timing(state: AppState, code: string, text: unknown): AppState {
  if (code === "SPEECH_STARTED") {
    return typeof text === "string" && text !== "" ? { ...state, speakingMessageId: text } : state;
  }
  if (code === "SPEECH_ENDED") {
    return state.speakingMessageId === text ? { ...state, speakingMessageId: null } : state;
  }
  return stopSpeaking(state); // USER_TURN_STARTED while speaking is a barge-in
}

/** Fold one inbound envelope into the state. Unknown or malformed payloads leave it unchanged. */
export function reduce(state: AppState, env: Envelope): AppState {
  const p = env.payload;
  switch (env.type) {
    case "csp.ready": {
      const parts = cellParts(p["render_cell"]);
      const csp = p["csp"];
      if (parts === null || !isCspView(csp)) return state;
      const plan = compile(csp, parts.mode, parts.device);
      return { ...state, csp, plan, awaiting: null, notice: null, speakingMessageId: null };
    }
    case "hitl.request": {
      if (typeof p["agent_session_id"] === "string") return state; // an agent approval belongs to the session view
      const id = p["proposal_id"];
      const tier = p["risk_tier"];
      if (typeof id !== "string" || typeof tier !== "string") return state;
      const surfaces = Array.isArray(p["allowed_surfaces"]) ? (p["allowed_surfaces"] as Surface[]) : undefined;
      const awaiting: AwaitingProposal = { proposalId: id, riskTier: tier };
      let plan = state.plan;
      if (state.csp !== null && plan !== null && state.csp.message_id === p["message_id"]) {
        plan = compile(state.csp, plan.mode, plan.device, surfaces);
      }
      return { ...state, awaiting, plan };
    }
    case "ledger.update":
      return { ...state, ledger: applyLedgerUpdate(state.ledger, p["entry"]) };
    case "notice": {
      const code = p["code"];
      if (typeof code !== "string") return state;
      return TIMING_CODES.has(code) ? timing(state, code, p["text"]) : { ...state, notice: code };
    }
    default:
      return state;
  }
}

/** The CSP's proposal with the id from `hitl.request`, for the diff modal. */
export function diffProposal(state: AppState): HitlProposal | null {
  const proposal = state.csp?.hitl_proposal;
  if (!proposal || state.awaiting === null) return null;
  return { ...proposal, proposal_id: state.awaiting.proposalId };
}

export function isCell(state: AppState, cell: RenderCell): boolean {
  return state.plan?.cell === cell;
}
