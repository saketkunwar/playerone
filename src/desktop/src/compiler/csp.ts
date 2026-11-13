// TypeScript view of the CSP fields the Presentation_Compiler reads (mirrors src/capme/csp/models.py).
import type { VisualTopology } from "../pruner";

export type Derivation =
  | "DIRECT_EXTRACTION"
  | "MULTI_HOP_INFERENCE"
  | "CONFLICT_DETECTED"
  | "SPECULATIVE_EXTRAPOLATION";

export const DERIVATIONS: readonly Derivation[] = [
  "DIRECT_EXTRACTION",
  "MULTI_HOP_INFERENCE",
  "CONFLICT_DETECTED",
  "SPECULATIVE_EXTRAPOLATION",
];

export type Surface = "VOICE" | "TAP" | "DESKTOP_DIFF";

export interface EpistemicSummary {
  earcon_cue: string | null;
  dominant_derivation: Derivation | null;
  has_unresolved_conflict: boolean;
}

export interface SpokenProjection {
  bluf_headline: string;
  voice_options_prompt: string;
  grammar_triggers: Array<{ phrase: string; mapped_action_id: string }>;
}

export interface ProvenanceSpan {
  span_id: string;
  source_title: string;
  byte_start: number;
  byte_end: number;
  text?: string | null;
}

export interface MatrixEntity {
  entity_id: string;
  label: string;
  is_anomalous?: boolean;
}
export interface MatrixAttribute {
  attribute_id: string;
  label: string;
  priority_rank: number;
  unit?: string | null;
}
export interface MatrixCell {
  entity_id: string;
  attribute_id: string;
  value: string | number | null;
  provenance_span_ids?: string[];
}
export interface ComparativeMatrix {
  entities: MatrixEntity[];
  attributes: MatrixAttribute[];
  cells?: MatrixCell[];
}

export interface HitlProposal {
  proposal_id?: string | null;
  target_resource: string;
  target_scope: string;
  state_before: unknown;
  state_after: unknown;
  human_rationale: string;
}

export type FactKind =
  | "FILE_CHANGED"
  | "FILE_UNCHANGED"
  | "COMMAND_RAN"
  | "COMMAND_SUCCEEDED"
  | "COMMAND_FAILED"
  | "CHECK_PASSED"
  | "CHECK_FAILED"
  | "ACTION_APPROVED"
  | "ACTION_DECLINED";

/** CSP 1.1.0: what a Presenter claim says happened. */
export interface FactAssertion {
  kind: FactKind;
  subject: string;
}

export interface AuditClaimView {
  cited_span_ids: string[];
  /** CSP 1.1.0; absent on 1.0.0 payloads. */
  fact_assertion?: FactAssertion | null;
}

export interface CspView {
  epistemic_summary: EpistemicSummary;
  spoken_projection: SpokenProjection;
  message_id: string;
  provenance_ledger: ProvenanceSpan[];
  audit_claims?: AuditClaimView[];
  visual_topology?: VisualTopology | null;
  comparative_matrix?: ComparativeMatrix | null;
  hitl_proposal?: HitlProposal | null;
  system_error?: { kind: string; reason: string } | null;
}
