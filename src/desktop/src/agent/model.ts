/** Agent_View_Compiler input and output types (design A12). Output blocks are tagged by `type`. */
import type { Rect } from "../viewport";

export type AgentRenderCell =
  | "DEEP_AUDIT_DESKTOP"
  | "DEEP_AUDIT_MOBILE"
  | "GLANCEABLE_DESKTOP"
  | "GLANCEABLE_MOBILE"
  | "KINETIC_DESKTOP"
  | "KINETIC_MOBILE";

export type AgentSurface = "VOICE" | "TAP" | "DESKTOP_DIFF";

export interface AgentSessionState {
  status: string;
  title?: string;
  /** Unresolved Ungated_Actions; shown by the view, not part of the compiled plan. */
  hold?: number;
}

export interface PlanEntryInput {
  text: string;
  status: string;
}

export interface ToolCallInput {
  id: string;
  title: string;
  status: string;
  output?: string;
}

export interface DecisionInput {
  proposal_id: string;
  outcome: string;
}

export interface TurnSummary {
  turn_id: string;
  prompt: string;
  agent_text: string;
  plan?: PlanEntryInput[];
  tool_calls?: ToolCallInput[];
  decisions?: DecisionInput[];
}

export interface ApprovalFileInput {
  path: string;
  diff: string;
}

export interface PendingApprovalInput {
  proposal_id: string;
  created_at: string;
  summary: string;
  allowed_surfaces: AgentSurface[];
  files: ApprovalFileInput[];
  /** Approval view of an action that is not a file write (Req 9.12): kind and the lines to show. */
  action_kind?: string;
  lines?: string[];
}

export interface FactRowInput {
  label: string;
  value: string;
}

export interface TurnFactsInput {
  rows: FactRowInput[];
  files_changed: string[];
  ungated: string[];
}

export interface PresenterCspInput {
  system_error: boolean;
  bluf_headline?: string;
  derivation?: string | null;
  csp?: unknown;
}

export interface CheckRunInput {
  command: string;
  status: "PASS" | "FAIL" | "STALE";
}

export interface UsageInput {
  credits: number;
  tokens: number;
  context_percent: number;
}

export interface ViewportInput {
  widthPx: number;
  heightPx: number;
  density: number;
}

export interface AgentViewInput {
  session: AgentSessionState;
  turns: TurnSummary[];
  pending_approvals: PendingApprovalInput[];
  facts_by_turn: Record<string, TurnFactsInput>;
  csp_by_turn: Record<string, PresenterCspInput>;
  check_runs: CheckRunInput[];
  usage: UsageInput;
  raw_events?: unknown[];
  render_cell: AgentRenderCell;
  viewport: ViewportInput;
}

export const AGENT_TEXT_LABEL = "Agent says (unverified)";
export const CONTEXT_WARNING_PERCENT = 80;

export interface Control {
  id: "approve" | "decline" | "pin";
  label: "Approve" | "Decline" | "Pin for Desk";
  rect: Rect;
}

export type DiffMode = "SIDE_BY_SIDE" | "UNIFIED";

export type AgentViewBlock = { type: string; [field: string]: unknown };
export type AgentViewPlan = AgentViewBlock[];
