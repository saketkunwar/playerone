// Presentation_Compiler: a pure projection of one CSP onto one Render_Cell (Req 6, 10.4).
import { nodeOrder, prune } from "../pruner";
import type { PrunedGraph, VisualTopology } from "../pruner";
import type { ComparativeMatrix, CspView, Derivation, HitlProposal, ProvenanceSpan, Surface } from "./csp";
import { DERIVATIONS } from "./csp";
import { approvalSurfaces, derivationColour, lookupRenderCell } from "./registry";
import type { CognitiveMode, DeviceClassName, RenderCell } from "./registry";

export interface KpiRow {
  attributeId: string;
  label: string;
  unit: string | null;
  value: string | number | null;
  delta: number | null;
}
export interface KpiCard {
  entityId: string;
  label: string;
  anomalous: boolean;
  rows: KpiRow[];
}
export interface ActionBar {
  approve: { key: "Space"; surface: Surface } | null;
  pin: { key: "P" };
}

export type Component =
  | { kind: "STATUS_BADGE"; label: string; colour: string }
  | { kind: "CAPTION"; text: string }
  | { kind: "PRUNED_FLOW"; graph: PrunedGraph; pulseNodeId: string | null }
  | { kind: "KPI_CARDS"; cards: KpiCard[] }
  | { kind: "SOURCE_BADGE"; sourceTitle: string }
  | { kind: "ACTION_BAR"; bar: ActionBar }
  | { kind: "TELEMETRY_HEADER"; colour: string; dominant: Derivation | null; toggles: Derivation[] }
  | { kind: "BLUF_BANNER"; text: string }
  | { kind: "CANVAS"; topology: VisualTopology }
  | { kind: "MATRIX"; matrix: ComparativeMatrix }
  | { kind: "INSPECTOR"; spans: ProvenanceSpan[] }
  | { kind: "DIFF_MODAL"; proposal: HitlProposal; approve: Surface | null }
  | { kind: "PIN_CONTROL" };

export interface RenderPlan {
  cell: RenderCell;
  mode: CognitiveMode;
  device: DeviceClassName;
  messageId: string;
  /** Visual components in render order. Empty for cells that render none. */
  components: Component[];
}

const ZERO_VISUAL: ReadonlySet<RenderCell> = new Set<RenderCell>(["KINETIC_MOBILE", "KINETIC_DESKTOP"]);

/** The node to pulse while the headline is spoken: first kept node in CONFLICT-first, weight, id order (Req 10.5). */
export function primaryNodeId(graph: PrunedGraph): string | null {
  const first = [...graph.nodes].sort(nodeOrder)[0];
  return first === undefined ? null : first.id;
}

function statusLabel(csp: CspView): string {
  if (csp.system_error) return "SYSTEM ERROR";
  if (csp.epistemic_summary.has_unresolved_conflict) return "CONFLICT";
  return (csp.epistemic_summary.dominant_derivation ?? "UNKNOWN").replace(/_/g, " ");
}

/** Top 2 entities (anomalous first, then input order) x top 2 metrics (lowest priority_rank first). */
export function buildKpiCards(matrix: ComparativeMatrix): KpiCard[] {
  const entities = matrix.entities
    .map((e, i) => ({ e, i }))
    .sort((a, b) => Number(b.e.is_anomalous === true) - Number(a.e.is_anomalous === true) || a.i - b.i)
    .slice(0, 2)
    .map((x) => x.e);
  const attrs = matrix.attributes
    .map((a, i) => ({ a, i }))
    .sort((x, y) => x.a.priority_rank - y.a.priority_rank || x.i - y.i)
    .slice(0, 2)
    .map((x) => x.a);
  const value = (entityId: string, attributeId: string): string | number | null =>
    (matrix.cells ?? []).find((c) => c.entity_id === entityId && c.attribute_id === attributeId)?.value ?? null;
  return entities.map((e, idx) => {
    const other = entities[1 - idx];
    return {
      entityId: e.entity_id,
      label: e.label,
      anomalous: e.is_anomalous === true,
      rows: attrs.map((a) => {
        const v = value(e.entity_id, a.attribute_id);
        const o = other === undefined ? null : value(other.entity_id, a.attribute_id);
        return {
          attributeId: a.attribute_id,
          label: a.label,
          unit: a.unit ?? null,
          value: v,
          delta: typeof v === "number" && typeof o === "number" ? v - o : null,
        };
      }),
    };
  });
}

function glanceableDesktop(csp: CspView, approve: Surface | null): Component[] {
  const out: Component[] = [];
  out.push({ kind: "STATUS_BADGE", label: statusLabel(csp), colour: derivationColour(csp.epistemic_summary.dominant_derivation) });
  out.push({ kind: "CAPTION", text: csp.spoken_projection.bluf_headline });
  if (csp.visual_topology) {
    const graph: PrunedGraph = { ...prune(csp.visual_topology, "DESKTOP_LANDSCAPE"), layout: "LR" };
    out.push({ kind: "PRUNED_FLOW", graph, pulseNodeId: primaryNodeId(graph) });
  }
  if (csp.comparative_matrix) out.push({ kind: "KPI_CARDS", cards: buildKpiCards(csp.comparative_matrix) });
  const primary = csp.provenance_ledger[0];
  if (primary) out.push({ kind: "SOURCE_BADGE", sourceTitle: primary.source_title });
  out.push({ kind: "ACTION_BAR", bar: { approve: approve === null ? null : { key: "Space", surface: approve }, pin: { key: "P" } } });
  return out;
}

function deepAuditDesktop(csp: CspView, approve: Surface | null): Component[] {
  const out: Component[] = [];
  const dominant = csp.epistemic_summary.dominant_derivation;
  const present = DERIVATIONS.filter(
    (d) => dominant === d || csp.visual_topology?.nodes.some((n) => n.epistemic_type === d) === true,
  );
  out.push({ kind: "TELEMETRY_HEADER", colour: derivationColour(dominant), dominant, toggles: present });
  out.push({ kind: "BLUF_BANNER", text: csp.spoken_projection.bluf_headline });
  if (csp.visual_topology) out.push({ kind: "CANVAS", topology: csp.visual_topology });
  if (csp.comparative_matrix) out.push({ kind: "MATRIX", matrix: csp.comparative_matrix });
  if (csp.provenance_ledger.length > 0) out.push({ kind: "INSPECTOR", spans: csp.provenance_ledger });
  if (csp.hitl_proposal) {
    out.push({ kind: "DIFF_MODAL", proposal: csp.hitl_proposal, approve });
    if (approve === null) out.push({ kind: "PIN_CONTROL" });
  }
  return out;
}

/**
 * Compile one CSP. The mode and device are captured by value in the returned plan, so later
 * `mode.state` changes cannot alter the render of this CSP (Req 6.2).
 */
export function compile(
  csp: CspView,
  mode: CognitiveMode,
  device: DeviceClassName,
  allowedSurfaces?: readonly Surface[],
): RenderPlan {
  const cell = lookupRenderCell(mode, device);
  const base = { cell, mode, device, messageId: csp.message_id };
  const approveSurfaces = csp.hitl_proposal ? approvalSurfaces(cell, allowedSurfaces) : [];
  const approve = approveSurfaces[0] ?? null;
  let components: Component[] = [];
  if (!ZERO_VISUAL.has(cell)) {
    if (cell === "GLANCEABLE_DESKTOP") components = glanceableDesktop(csp, approve);
    else if (cell === "DEEP_AUDIT_DESKTOP") components = deepAuditDesktop(csp, approve);
  }
  return { ...base, components };
}
