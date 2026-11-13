package com.example.capme.compiler

import com.example.capme.pruner.VisualTopology
import com.squareup.moshi.Json

/** Kotlin view of the CSP fields the Presentation_Compiler reads. Port of desktop/src/compiler/csp.ts. */
val DERIVATIONS: List<String> = listOf("DIRECT_EXTRACTION", "MULTI_HOP_INFERENCE", "CONFLICT_DETECTED", "SPECULATIVE_EXTRAPOLATION")

data class EpistemicSummary(
    @Json(name = "earcon_cue") val earconCue: String? = null,
    @Json(name = "dominant_derivation") val dominantDerivation: String? = null,
    @Json(name = "has_unresolved_conflict") val hasUnresolvedConflict: Boolean = false,
)

data class SpokenProjection(
    @Json(name = "bluf_headline") val blufHeadline: String,
    @Json(name = "voice_options_prompt") val voiceOptionsPrompt: String = "",
)

data class ProvenanceSpan(
    @Json(name = "span_id") val spanId: String,
    @Json(name = "source_title") val sourceTitle: String,
    @Json(name = "byte_start") val byteStart: Double,
)

/** CSP 1.1.0: what a Presenter claim says happened. [kind] is a FactKind name, kept as text. */
data class FactAssertion(val kind: String, val subject: String)

data class AuditClaim(
    @Json(name = "cited_span_ids") val citedSpanIds: List<String> = emptyList(),
    @Json(name = "fact_assertion") val factAssertion: FactAssertion? = null,
)

data class MatrixEntity(
    @Json(name = "entity_id") val entityId: String,
    val label: String,
    @Json(name = "is_anomalous") val isAnomalous: Boolean? = null,
)

data class MatrixAttribute(
    @Json(name = "attribute_id") val attributeId: String,
    val label: String,
    @Json(name = "priority_rank") val priorityRank: Double,
    val unit: String? = null,
)

data class MatrixCell(
    @Json(name = "entity_id") val entityId: String,
    @Json(name = "attribute_id") val attributeId: String,
    val value: Any? = null,
)

data class ComparativeMatrix(
    val entities: List<MatrixEntity> = emptyList(),
    val attributes: List<MatrixAttribute> = emptyList(),
    val cells: List<MatrixCell>? = null,
)

data class HitlProposal(@Json(name = "human_rationale") val humanRationale: String = "")

data class Csp(
    @Json(name = "epistemic_summary") val epistemicSummary: EpistemicSummary,
    @Json(name = "spoken_projection") val spokenProjection: SpokenProjection,
    @Json(name = "message_id") val messageId: String = "",
    @Json(name = "provenance_ledger") val provenanceLedger: List<ProvenanceSpan> = emptyList(),
    @Json(name = "audit_claims") val auditClaims: List<AuditClaim>? = null,
    @Json(name = "visual_topology") val visualTopology: VisualTopology? = null,
    @Json(name = "comparative_matrix") val comparativeMatrix: ComparativeMatrix? = null,
    @Json(name = "hitl_proposal") val hitlProposal: HitlProposal? = null,
    @Json(name = "system_error") val systemError: Map<String, Any?>? = null,
)

data class CompilerSettings(val allowedSurfaces: List<String> = emptyList())
