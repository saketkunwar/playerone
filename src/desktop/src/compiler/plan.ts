// D-4 RenderPlan: pure (csp, renderCell, viewport, settings) -> plan, identical to the Kotlin port.
// `compile` below also dispatches to the existing (csp, mode, device, surfaces) cell compiler.
import { prune } from "../pruner";
import type { PrunedGraph, TopologyNode } from "../pruner";
import type { Viewport } from "../viewport";
import { compile as compileCells, buildKpiCards } from "./compile";
import type { RenderPlan } from "./compile";
import { DERIVATIONS } from "./csp";
import type { ComparativeMatrix, CspView, ProvenanceSpan, Surface } from "./csp";
import { approvalSurfaces, statusColour } from "./registry";
import type { CognitiveMode, DeviceClassName, RenderCell } from "./registry";

export interface CompilerSettings {
  allowedSurfaces?: readonly Surface[];
}

export interface ComponentSpec {
  kind: string;
  key: string;
  props: Record<string, unknown>;
}

export interface D4RenderPlan {
  cell: RenderCell;
  components: ComponentSpec[];
  pulseNodeId: string | null;
  camera: { dy: number };
}

/** Drops null and undefined object members, as the Kotlin serialiser does. */
function compact(value: unknown): unknown {
  if (Array.isArray(value)) return value.map(compact);
  if (value !== null && typeof value === "object") {
    const out: Record<string, unknown> = {};
    for (const [k, v] of Object.entries(value)) {
      if (v !== null && v !== undefined) out[k] = compact(v);
    }
    return out;
  }
  return value;
}

const spec = (kind: string, key: string, props: Record<string, unknown> = {}): ComponentSpec => ({
  kind,
  key,
  props: compact(props) as Record<string, unknown>,
});

function statusLabel(csp: CspView): string {
  if (csp.system_error) return "SYSTEM ERROR";
  if (csp.epistemic_summary.has_unresolved_conflict) return "CONFLICT";
  return (csp.epistemic_summary.dominant_derivation ?? "UNKNOWN").replace(/_/g, " ");
}

function nodeColours(nodes: readonly TopologyNode[]): Record<string, string> {
  const out: Record<string, string> = {};
  for (const n of nodes) out[n.id] = statusColour(n.epistemic_type);
  return out;
}

function hasEntities(m: ComparativeMatrix | null | undefined): m is ComparativeMatrix {
  return m !== null && m !== undefined && m.entities.length > 0;
}

/** Primary source: first span by byte_start among the first claim's cited spans, else the first span. */
function primarySpan(csp: CspView): ProvenanceSpan | undefined {
  const cited = csp.audit_claims?.[0]?.cited_span_ids ?? [];
  let best: ProvenanceSpan | undefined;
  for (const s of csp.provenance_ledger) {
    if (cited.includes(s.span_id) && (best === undefined || s.byte_start < best.byte_start)) best = s;
  }
  return best ?? csp.provenance_ledger[0];
}

function pruned(csp: CspView, device: DeviceClassName): PrunedGraph | null {
  return csp.visual_topology ? prune(csp.visual_topology, device) : null;
}

function heroCard(matrix: ComparativeMatrix): ComponentSpec | null {
  if (!hasEntities(matrix) || matrix.attributes.length === 0) return null;
  const entity = matrix.entities.find((e) => e.is_anomalous === true) ?? (matrix.entities[0] as (typeof matrix.entities)[number]);
  let attr = matrix.attributes[0] as (typeof matrix.attributes)[number];
  for (const a of matrix.attributes) if (a.priority_rank < attr.priority_rank) attr = a;
  const cell = (matrix.cells ?? []).find((c) => c.entity_id === entity.entity_id && c.attribute_id === attr.attribute_id);
  return spec("HeroKpiCard", "hero-kpi", {
    entityId: entity.entity_id,
    entityLabel: entity.label,
    attributeId: attr.attribute_id,
    attributeLabel: attr.label,
    unit: attr.unit,
    value: cell?.value,
  });
}

function glanceableMobile(csp: CspView, cell: RenderCell, allowed: readonly Surface[]): D4Parts {
  const out: ComponentSpec[] = [];
  const approvals = approvalSurfaces(cell, allowed);
  out.push(spec("BannerPill", "banner", { label: statusLabel(csp), colour: statusColour(csp.epistemic_summary.dominant_derivation) }));
  out.push(spec("SubtitleBar", "subtitle", { text: csp.spoken_projection.bluf_headline }));
  const graph = pruned(csp, "MOBILE_PORTRAIT_TOUCH");
  if (graph) out.push(spec("PrunedStackTD", "pruned-stack", { graph, nodeColours: nodeColours(graph.nodes) }));
  const hero = csp.comparative_matrix ? heroCard(csp.comparative_matrix) : null;
  if (hero) out.push(hero);
  if (csp.provenance_ledger.length > 0) {
    out.push(spec("SourceCountBadge", "source-count", { text: `[${csp.provenance_ledger.length} Sources Verified]` }));
  }
  if (csp.hitl_proposal) {
    out.push(
      spec("ThumbDock", "thumb-dock", {
        band: { start: 0.75, end: 0.95 },
        controls: approvals.includes("TAP") ? ["SwipeToApprove", "PinForDesk"] : ["PinForDesk"],
        voicePrompt: approvals.includes("VOICE") ? csp.spoken_projection.voice_options_prompt : null,
      }),
    );
  }
  return { components: out, graph };
}

function glanceableDesktop(csp: CspView, cell: RenderCell, allowed: readonly Surface[]): D4Parts {
  const out: ComponentSpec[] = [];
  const approvals = approvalSurfaces(cell, allowed);
  out.push(
    spec("HudStatusBadge", "hud-badge", {
      label: statusLabel(csp),
      colour: statusColour(csp.epistemic_summary.dominant_derivation),
      width: 240,
      height: 64,
      inset: 16,
    }),
  );
  out.push(spec("HudCaption", "hud-caption", { text: csp.spoken_projection.bluf_headline }));
  const graph = pruned(csp, "DESKTOP_LANDSCAPE");
  if (graph) out.push(spec("PrunedFlowLR", "pruned-flow", { graph, nodeColours: nodeColours(graph.nodes) }));
  if (hasEntities(csp.comparative_matrix)) {
    out.push(spec("DualKpiDeltaCards", "kpi-cards", { cards: buildKpiCards(csp.comparative_matrix) }));
  }
  const primary = primarySpan(csp);
  if (primary) out.push(spec("SourceTitleBadge", "source-title", { text: primary.source_title }));
  if (csp.hitl_proposal) {
    const first = approvals[0];
    out.push(
      spec("HudActionBar", "action-bar", {
        approve: first === undefined ? null : { key: "Space", surface: first },
        pin: { key: "P" },
        voicePrompt: approvals.includes("VOICE") ? csp.spoken_projection.voice_options_prompt : null,
      }),
    );
  }
  return { components: out, graph };
}

function deepAuditMobile(csp: CspView, cell: RenderCell, allowed: readonly Surface[]): D4Parts {
  const out: ComponentSpec[] = [];
  const approvals = approvalSurfaces(cell, allowed);
  out.push(spec("HeaderSummaryBar", "header-summary"));
  out.push(spec("CalloutBox", "callout", { text: csp.spoken_projection.bluf_headline }));
  if (csp.visual_topology) {
    const nodes = csp.visual_topology.nodes;
    const collapsed = (n: TopologyNode): boolean => n.status === "NOMINAL" && n.epistemic_type !== "CONFLICT_DETECTED";
    const nominal = nodes.filter(collapsed).length;
    out.push(
      spec("FoldedDagTD", "folded-dag", {
        nodes: nodes.filter((n) => !collapsed(n)).map((n) => ({ id: n.id, status: n.status, colour: statusColour(n.epistemic_type) })),
        nominalPill: nominal > 0 ? `[+${nominal} Nominal]` : null,
      }),
    );
  }
  // Req 6.13: an absent optional field omits its component.
  const ids = csp.comparative_matrix?.entities.map((e) => e.entity_id) ?? [];
  if (ids.length > 0) out.push(spec("EntityDeck", "entity-deck", { entityIds: ids }));
  out.push(spec("EpistemicChips", "epistemic-chips"));
  if (csp.hitl_proposal) {
    out.push(
      spec("InlineDiffCard", "inline-diff", {
        rationale: csp.hitl_proposal.human_rationale,
        approve: approvals.includes("TAP") ? "TAP" : null,
      }),
    );
  }
  if (csp.hitl_proposal && !approvals.includes("TAP")) out.push(spec("PinForDesk", "pin"));
  return { components: out, graph: null };
}

function deepAuditDesktop(csp: CspView, cell: RenderCell, allowed: readonly Surface[]): D4Parts {
  const out: ComponentSpec[] = [];
  const approvals = approvalSurfaces(cell, allowed);
  const dominant = csp.epistemic_summary.dominant_derivation;
  const present = DERIVATIONS.filter(
    (d) => dominant === d || csp.visual_topology?.nodes.some((n) => n.epistemic_type === d) === true,
  );
  out.push(spec("TelemetryHeader", "telemetry-header", { colour: statusColour(dominant), dominant, toggles: present }));
  out.push(spec("ExecutiveBanner", "banner", { text: csp.spoken_projection.bluf_headline }));
  if (csp.visual_topology) {
    out.push(
      spec("InteractiveCanvasLR", "canvas", {
        nodeCount: csp.visual_topology.nodes.length,
        edgeCount: csp.visual_topology.edges.length,
        nodeColours: nodeColours(csp.visual_topology.nodes),
      }),
    );
  }
  if (hasEntities(csp.comparative_matrix)) {
    out.push(
      spec("SortableMatrix", "matrix", {
        entityCount: csp.comparative_matrix.entities.length,
        attributeCount: csp.comparative_matrix.attributes.length,
      }),
    );
  }
  if (csp.provenance_ledger.length > 0) {
    out.push(spec("SplitInspector", "inspector", { spanIds: csp.provenance_ledger.map((s) => s.span_id) }));
  }
  if (csp.hitl_proposal) {
    const approve = approvals[0];
    out.push(spec("SplitDiffModal", "diff-modal", { rationale: csp.hitl_proposal.human_rationale, approve }));
    if (approve === undefined) out.push(spec("PinForDesk", "pin"));
  }
  return { components: out, graph: null };
}

interface D4Parts {
  components: ComponentSpec[];
  graph: PrunedGraph | null;
}

function build(csp: CspView, cell: RenderCell, allowed: readonly Surface[]): D4Parts {
  switch (cell) {
    case "GLANCEABLE_MOBILE":
      return glanceableMobile(csp, cell, allowed);
    case "GLANCEABLE_DESKTOP":
      return glanceableDesktop(csp, cell, allowed);
    case "DEEP_AUDIT_MOBILE":
      return deepAuditMobile(csp, cell, allowed);
    case "DEEP_AUDIT_DESKTOP":
      return deepAuditDesktop(csp, cell, allowed);
    default:
      return { components: [], graph: null };
  }
}

/** D-4 compile. The viewport is accepted for interface parity; no camera shift is derived without layout rects. */
function compileD4(csp: CspView, cell: RenderCell, _vp: Viewport, settings: CompilerSettings): D4RenderPlan {
  const parts = build(csp, cell, settings.allowedSurfaces ?? []);
  const glance = cell === "GLANCEABLE_MOBILE" || cell === "GLANCEABLE_DESKTOP";
  const first = glance ? parts.graph?.nodes[0] : undefined;
  return { cell, components: parts.components, pulseNodeId: first === undefined ? null : first.id, camera: { dy: 0 } };
}

export function compile(csp: CspView, cell: RenderCell, vp: Viewport, settings: CompilerSettings): D4RenderPlan;
export function compile(
  csp: CspView,
  mode: CognitiveMode,
  device: DeviceClassName,
  allowedSurfaces?: readonly Surface[],
): RenderPlan;
export function compile(
  csp: CspView,
  a: RenderCell | CognitiveMode,
  b: Viewport | DeviceClassName,
  c?: CompilerSettings | readonly Surface[],
): D4RenderPlan | RenderPlan {
  if (typeof b === "object") return compileD4(csp, a as RenderCell, b, (c ?? {}) as CompilerSettings);
  return compileCells(csp, a as CognitiveMode, b, c as readonly Surface[] | undefined);
}
