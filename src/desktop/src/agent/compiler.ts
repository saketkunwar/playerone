/** Agent_View_Compiler (design A12, Req 14). Pure: same input, same plan. */
import { ensureTapTargets } from "../viewport";
import type { Viewport } from "../viewport";
import { AGENT_TEXT_LABEL, CONTEXT_WARNING_PERCENT } from "./model";
import type {
  AgentRenderCell,
  AgentViewBlock,
  AgentViewInput,
  AgentViewPlan,
  Control,
  DiffMode,
  PendingApprovalInput,
  TurnSummary,
} from "./model";

const STATUS_TEXT: Readonly<Record<string, string>> = {
  IDLE: "Idle",
  RUNNING: "Working",
  AWAITING_APPROVAL: "Waiting for your approval",
  ERROR: "Error",
  CLOSED: "Closed",
};

export function statusText(status: string): string {
  return STATUS_TEXT[status] ?? status;
}

function isMobile(cell: AgentRenderCell): boolean {
  return cell.endsWith("_MOBILE");
}

function oldestFirst(approvals: readonly PendingApprovalInput[]): PendingApprovalInput[] {
  return [...approvals].sort((a, b) =>
    a.created_at < b.created_at ? -1 : a.created_at > b.created_at ? 1 : a.proposal_id < b.proposal_id ? -1 : a.proposal_id > b.proposal_id ? 1 : 0,
  );
}

function ungatedItems(input: AgentViewInput): string[] {
  return input.turns.flatMap((t) => input.facts_by_turn[t.turn_id]?.ungated ?? []);
}

function changedFiles(input: AgentViewInput): string[] {
  const seen = new Set<string>();
  for (const t of input.turns) for (const f of input.facts_by_turn[t.turn_id]?.files_changed ?? []) seen.add(f);
  return [...seen].sort();
}

function statusLabel(input: AgentViewInput): AgentViewBlock {
  return { type: "StatusLabel", status: input.session.status, text: statusText(input.session.status) };
}

function ungatedBanner(input: AgentViewInput): AgentViewBlock {
  const items = ungatedItems(input);
  return { type: "UngatedBanner", count: items.length, first: items[0] ?? null };
}

function headline(input: AgentViewInput): AgentViewBlock {
  for (let i = input.turns.length - 1; i >= 0; i--) {
    const turn = input.turns[i] as TurnSummary;
    const csp = input.csp_by_turn[turn.turn_id];
    if (csp === undefined) continue;
    if (csp.system_error) return { type: "Headline", text: "Presenter unavailable", derivation: null, turn_id: turn.turn_id };
    return { type: "Headline", text: csp.bluf_headline ?? "", derivation: csp.derivation ?? null, turn_id: turn.turn_id };
  }
  return { type: "Headline", text: "", derivation: null, turn_id: null };
}

function counters(input: AgentViewInput): AgentViewBlock {
  const count = (s: string): number => input.check_runs.filter((c) => c.status === s).length;
  return {
    type: "Counters",
    files_changed: changedFiles(input).length,
    pending_approvals: input.pending_approvals.length,
    ungated: ungatedItems(input).length,
    checks_pass: count("PASS"),
    checks_fail: count("FAIL"),
    checks_stale: count("STALE"),
  };
}

function approvalDock(input: AgentViewInput): AgentViewBlock | null {
  const target = oldestFirst(input.pending_approvals).find((a) => a.allowed_surfaces.includes("TAP"));
  if (target === undefined) return null;
  const vp: Viewport = input.viewport;
  const w = vp.widthPx;
  const h = vp.heightPx;
  const slot = (0.9 * w) / 3;
  const defs: Array<Pick<Control, "id" | "label">> = [
    { id: "approve", label: "Approve" },
    { id: "decline", label: "Decline" },
    { id: "pin", label: "Pin for Desk" },
  ];
  const raw = defs.map((d, i) => ({
    id: d.id,
    rect: {
      x: { start: 0.05 * w + i * slot, end: 0.05 * w + (i + 1) * slot },
      y: { start: 0.8 * h, end: 0.8 * h + 64 },
    },
  }));
  const placed = ensureTapTargets(raw, vp);
  const controls = defs.map((d, i) => ({ ...d, rect: (placed[i] ?? raw[i])!.rect }));
  return { type: "ApprovalDock", proposal_id: target.proposal_id, allowed_surfaces: [...target.allowed_surfaces], controls };
}

function approvalCard(a: PendingApprovalInput, mode: DiffMode): AgentViewBlock {
  return {
    type: "ApprovalCard",
    proposal_id: a.proposal_id,
    summary: a.summary,
    diff_mode: mode,
    allowed_surfaces: [...a.allowed_surfaces],
    files: a.files.map((f) => ({ path: f.path, diff: f.diff })),
  };
}

function timeline(input: AgentViewInput, collapsed: boolean): AgentViewBlock {
  const items: AgentViewBlock[] = [];
  for (const t of input.turns) {
    items.push({ type: "Prompt", turn_id: t.turn_id, text: t.prompt });
    for (const p of t.plan ?? []) items.push({ type: "Plan", turn_id: t.turn_id, text: p.text, status: p.status });
    for (const c of t.tool_calls ?? []) {
      items.push({
        type: "ToolCall",
        turn_id: t.turn_id,
        id: c.id,
        title: c.title,
        status: c.status,
        output: c.output ?? "",
        output_collapsed: collapsed,
      });
    }
    items.push({ type: "AgentText", turn_id: t.turn_id, label: AGENT_TEXT_LABEL, text: t.agent_text });
    for (const d of t.decisions ?? []) items.push({ type: "Decision", turn_id: t.turn_id, proposal_id: d.proposal_id, outcome: d.outcome });
  }
  return { type: "Timeline", items };
}

function factsPanel(input: AgentViewInput): AgentViewBlock {
  return {
    type: "FactsPanel",
    turns: input.turns.map((t) => ({
      turn_id: t.turn_id,
      rows: (input.facts_by_turn[t.turn_id]?.rows ?? []).map((r) => ({ label: r.label, value: r.value })),
    })),
  };
}

function cspPanel(input: AgentViewInput, cell: AgentRenderCell): AgentViewBlock {
  return {
    type: "CspPanel",
    engine_cell: cell,
    layout: isMobile(cell) ? "BOTTOM_SHEET_50" : "FULL",
    turns: input.turns.map((t) => {
      const csp = input.csp_by_turn[t.turn_id];
      if (csp === undefined || csp.system_error) {
        return {
          turn_id: t.turn_id,
          state: "UNVERIFIED",
          facts: (input.facts_by_turn[t.turn_id]?.rows ?? []).map((r) => ({ label: r.label, value: r.value })),
          final_message: { label: AGENT_TEXT_LABEL, text: t.agent_text },
        };
      }
      return { turn_id: t.turn_id, state: "VERIFIED", csp: csp.csp ?? null };
    }),
  };
}

function checksPanel(input: AgentViewInput): AgentViewBlock {
  return {
    type: "ChecksPanel",
    runs: input.check_runs.map((c) => ({ command: c.command, status: c.status, stale: c.status === "STALE" })),
  };
}

function usageBar(input: AgentViewInput): AgentViewBlock {
  const u = input.usage;
  return {
    type: "UsageBar",
    credits: u.credits,
    tokens: u.tokens,
    context_percent: u.context_percent,
    warning: u.context_percent >= CONTEXT_WARNING_PERCENT,
  };
}

function rawPanel(input: AgentViewInput): AgentViewBlock {
  return { type: "RawPanel", collapsed: true, events: (input.raw_events ?? []).map((e) => JSON.stringify(e)) };
}

export function compileAgentView(input: AgentViewInput): AgentViewPlan {
  const cell = input.render_cell;
  const plan: AgentViewPlan = [statusLabel(input)];
  if (cell.startsWith("KINETIC")) return plan;

  if (cell.startsWith("GLANCEABLE")) {
    plan.push(headline(input), counters(input), ungatedBanner(input));
    const dock = approvalDock(input);
    if (dock !== null) plan.push(dock);
    return plan;
  }

  const mobile = isMobile(cell);
  plan.push(ungatedBanner(input));
  for (const a of oldestFirst(input.pending_approvals)) plan.push(approvalCard(a, mobile ? "UNIFIED" : "SIDE_BY_SIDE"));
  plan.push(
    timeline(input, mobile),
    factsPanel(input),
    cspPanel(input, cell),
    checksPanel(input),
    usageBar(input),
    rawPanel(input),
  );
  return plan;
}

export const compileAgentViewPlan = compileAgentView;
