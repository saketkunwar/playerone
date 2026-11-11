package com.example.capme.compiler

import com.example.capme.pruner.PrunedGraph
import com.example.capme.pruner.TopologyNode
import com.example.capme.pruner.prune
import com.squareup.moshi.JsonClass

/** 3 x 2 Render_Cell registry (Req 6.1), active surfaces (Req 6.11), status colours (Req 6.10). */
object RenderCells {
    private val table: Map<String, Map<String, String>> = mapOf(
        "MODE_1_KINETIC" to mapOf("MOBILE_PORTRAIT_TOUCH" to "KINETIC_MOBILE", "DESKTOP_LANDSCAPE" to "KINETIC_DESKTOP"),
        "MODE_2_GLANCEABLE" to mapOf("MOBILE_PORTRAIT_TOUCH" to "GLANCEABLE_MOBILE", "DESKTOP_LANDSCAPE" to "GLANCEABLE_DESKTOP"),
        "MODE_3_DEEP_AUDIT" to mapOf("MOBILE_PORTRAIT_TOUCH" to "DEEP_AUDIT_MOBILE", "DESKTOP_LANDSCAPE" to "DEEP_AUDIT_DESKTOP"),
    )

    fun of(mode: String, device: String): String =
        table[mode]?.get(device) ?: throw IllegalArgumentException("unknown (mode, device): $mode, $device")
}

private val ACTIVE: Map<String, List<String>> = mapOf(
    "KINETIC_MOBILE" to listOf("VOICE"),
    "KINETIC_DESKTOP" to listOf("VOICE"),
    "GLANCEABLE_MOBILE" to listOf("VOICE", "TAP"),
    "GLANCEABLE_DESKTOP" to listOf("VOICE", "TAP"),
    "DEEP_AUDIT_MOBILE" to listOf("TAP"),
    "DEEP_AUDIT_DESKTOP" to listOf("DESKTOP_DIFF"),
)

fun activeSurfaces(cell: String): Array<String> = (ACTIVE[cell] ?: emptyList()).toTypedArray()

/** Active surfaces of the cell that are also in [allowed] (Req 6.11, 6.12). */
fun approvalSurfaces(cell: String, allowed: List<String>): List<String> =
    (ACTIVE[cell] ?: emptyList()).filter { it in allowed }

/** green, amber, red or grey (Req 6.10); null (SYSTEM_ERROR CSP) is grey. */
fun statusColour(derivation: String?): String = when (derivation) {
    "DIRECT_EXTRACTION" -> "green"
    "MULTI_HOP_INFERENCE", "SPECULATIVE_EXTRAPOLATION" -> "amber"
    "CONFLICT_DETECTED" -> "red"
    else -> "grey"
}

/** D-4 RenderPlan. Port of desktop/src/compiler/plan.ts; both ports produce identical canonical JSON. */
data class ComponentSpec(val kind: String, val key: String, val props: Map<String, Any?>)

data class Camera(val dy: Double)

/** Serialised by [RenderPlanJsonAdapter], which always writes `pulseNodeId` (null included). */
@JsonClass(generateAdapter = true)
data class RenderPlan(val cell: String, val components: List<ComponentSpec>, val pulseNodeId: String?, val camera: Camera)

private fun spec(kind: String, key: String, props: Map<String, Any?> = emptyMap()) = ComponentSpec(kind, key, props)

private fun statusLabel(csp: Csp): String = when {
    csp.systemError != null -> "SYSTEM ERROR"
    csp.epistemicSummary.hasUnresolvedConflict -> "CONFLICT"
    else -> (csp.epistemicSummary.dominantDerivation ?: "UNKNOWN").replace("_", " ")
}

private fun nodeColours(nodes: List<TopologyNode>): Map<String, String> {
    val out = LinkedHashMap<String, String>()
    for (n in nodes) out[n.id] = statusColour(n.epistemicType)
    return out
}

private fun hasEntities(m: ComparativeMatrix?): Boolean = m != null && m.entities.isNotEmpty()

private fun primarySpan(csp: Csp): ProvenanceSpan? {
    val cited = csp.auditClaims?.firstOrNull()?.citedSpanIds ?: emptyList()
    var best: ProvenanceSpan? = null
    for (s in csp.provenanceLedger) {
        if (s.spanId in cited && (best == null || s.byteStart < best.byteStart)) best = s
    }
    return best ?: csp.provenanceLedger.firstOrNull()
}

private fun cellValue(m: ComparativeMatrix, entityId: String, attributeId: String): Any? =
    m.cells?.firstOrNull { it.entityId == entityId && it.attributeId == attributeId }?.value

/** Top 2 entities (anomalous first, then input order) x top 2 metrics (lowest priority_rank first). */
private fun kpiCards(m: ComparativeMatrix): List<Map<String, Any?>> {
    val entities = m.entities.sortedByDescending { it.isAnomalous == true }.take(2)
    val attrs = m.attributes.sortedBy { it.priorityRank }.take(2)
    return entities.mapIndexed { idx, e ->
        val other = entities.getOrNull(1 - idx)
        mapOf(
            "entityId" to e.entityId,
            "label" to e.label,
            "anomalous" to (e.isAnomalous == true),
            "rows" to attrs.map { a ->
                val v = cellValue(m, e.entityId, a.attributeId)
                val o = if (other == null) null else cellValue(m, other.entityId, a.attributeId)
                mapOf(
                    "attributeId" to a.attributeId,
                    "label" to a.label,
                    "unit" to a.unit,
                    "value" to v,
                    "delta" to if (v is Number && o is Number) v.toDouble() - o.toDouble() else null,
                )
            },
        )
    }
}

private fun heroCard(m: ComparativeMatrix): ComponentSpec? {
    if (m.entities.isEmpty() || m.attributes.isEmpty()) return null
    val entity = m.entities.firstOrNull { it.isAnomalous == true } ?: m.entities[0]
    var attr = m.attributes[0]
    for (a in m.attributes) if (a.priorityRank < attr.priorityRank) attr = a
    return spec(
        "HeroKpiCard", "hero-kpi",
        mapOf(
            "entityId" to entity.entityId,
            "entityLabel" to entity.label,
            "attributeId" to attr.attributeId,
            "attributeLabel" to attr.label,
            "unit" to attr.unit,
            "value" to cellValue(m, entity.entityId, attr.attributeId),
        ),
    )
}

private class Parts(val components: List<ComponentSpec>, val graph: PrunedGraph?)

private fun pruned(csp: Csp, device: String): PrunedGraph? = csp.visualTopology?.let { prune(it, device) }

private fun glanceableMobile(csp: Csp, cell: String, allowed: List<String>): Parts {
    val out = ArrayList<ComponentSpec>()
    val approvals = approvalSurfaces(cell, allowed)
    out.add(spec("BannerPill", "banner", mapOf("label" to statusLabel(csp), "colour" to statusColour(csp.epistemicSummary.dominantDerivation))))
    out.add(spec("SubtitleBar", "subtitle", mapOf("text" to csp.spokenProjection.blufHeadline)))
    val graph = pruned(csp, "MOBILE_PORTRAIT_TOUCH")
    if (graph != null) out.add(spec("PrunedStackTD", "pruned-stack", mapOf("graph" to graph, "nodeColours" to nodeColours(graph.nodes))))
    csp.comparativeMatrix?.let { m -> heroCard(m)?.let { out.add(it) } }
    if (csp.provenanceLedger.isNotEmpty()) {
        out.add(spec("SourceCountBadge", "source-count", mapOf("text" to "[${csp.provenanceLedger.size} Sources Verified]")))
    }
    if (csp.hitlProposal != null) {
        out.add(
            spec(
                "ThumbDock", "thumb-dock",
                mapOf(
                    "band" to mapOf("start" to 0.75, "end" to 0.95),
                    "controls" to if ("TAP" in approvals) listOf("SwipeToApprove", "PinForDesk") else listOf("PinForDesk"),
                    "voicePrompt" to if ("VOICE" in approvals) csp.spokenProjection.voiceOptionsPrompt else null,
                ),
            ),
        )
    }
    return Parts(out, graph)
}

private fun glanceableDesktop(csp: Csp, cell: String, allowed: List<String>): Parts {
    val out = ArrayList<ComponentSpec>()
    val approvals = approvalSurfaces(cell, allowed)
    out.add(
        spec(
            "HudStatusBadge", "hud-badge",
            mapOf(
                "label" to statusLabel(csp),
                "colour" to statusColour(csp.epistemicSummary.dominantDerivation),
                "width" to 240, "height" to 64, "inset" to 16,
            ),
        ),
    )
    out.add(spec("HudCaption", "hud-caption", mapOf("text" to csp.spokenProjection.blufHeadline)))
    val graph = pruned(csp, "DESKTOP_LANDSCAPE")
    if (graph != null) out.add(spec("PrunedFlowLR", "pruned-flow", mapOf("graph" to graph, "nodeColours" to nodeColours(graph.nodes))))
    val matrix = csp.comparativeMatrix
    if (matrix != null && hasEntities(matrix)) out.add(spec("DualKpiDeltaCards", "kpi-cards", mapOf("cards" to kpiCards(matrix))))
    primarySpan(csp)?.let { out.add(spec("SourceTitleBadge", "source-title", mapOf("text" to it.sourceTitle))) }
    if (csp.hitlProposal != null) {
        val first = approvals.firstOrNull()
        out.add(
            spec(
                "HudActionBar", "action-bar",
                mapOf(
                    "approve" to if (first == null) null else mapOf("key" to "Space", "surface" to first),
                    "pin" to mapOf("key" to "P"),
                    "voicePrompt" to if ("VOICE" in approvals) csp.spokenProjection.voiceOptionsPrompt else null,
                ),
            ),
        )
    }
    return Parts(out, graph)
}

private fun deepAuditMobile(csp: Csp, cell: String, allowed: List<String>): Parts {
    val out = ArrayList<ComponentSpec>()
    val approvals = approvalSurfaces(cell, allowed)
    out.add(spec("HeaderSummaryBar", "header-summary"))
    out.add(spec("CalloutBox", "callout", mapOf("text" to csp.spokenProjection.blufHeadline)))
    csp.visualTopology?.let { topo ->
        fun collapsed(n: TopologyNode) = n.status == "NOMINAL" && n.epistemicType != "CONFLICT_DETECTED"
        val nominal = topo.nodes.count { collapsed(it) }
        out.add(
            spec(
                "FoldedDagTD", "folded-dag",
                mapOf(
                    "nodes" to topo.nodes.filter { !collapsed(it) }.map {
                        mapOf("id" to it.id, "status" to it.status, "colour" to statusColour(it.epistemicType))
                    },
                    "nominalPill" to if (nominal > 0) "[+$nominal Nominal]" else null,
                ),
            ),
        )
    }
    // Req 6.13: an absent optional field omits its component.
    val ids = csp.comparativeMatrix?.entities?.map { it.entityId } ?: emptyList()
    if (ids.isNotEmpty()) out.add(spec("EntityDeck", "entity-deck", mapOf("entityIds" to ids)))
    out.add(spec("EpistemicChips", "epistemic-chips"))
    csp.hitlProposal?.let { proposal ->
        out.add(
            spec(
                "InlineDiffCard", "inline-diff",
                mapOf(
                    "rationale" to proposal.humanRationale,
                    "approve" to if ("TAP" in approvals) "TAP" else null,
                ),
            ),
        )
    }
    if (csp.hitlProposal != null && "TAP" !in approvals) out.add(spec("PinForDesk", "pin"))
    return Parts(out, null)
}

private fun deepAuditDesktop(csp: Csp, cell: String, allowed: List<String>): Parts {
    val out = ArrayList<ComponentSpec>()
    val approvals = approvalSurfaces(cell, allowed)
    val dominant = csp.epistemicSummary.dominantDerivation
    val present = DERIVATIONS.filter { d -> dominant == d || csp.visualTopology?.nodes?.any { it.epistemicType == d } == true }
    out.add(spec("TelemetryHeader", "telemetry-header", mapOf("colour" to statusColour(dominant), "dominant" to dominant, "toggles" to present)))
    out.add(spec("ExecutiveBanner", "banner", mapOf("text" to csp.spokenProjection.blufHeadline)))
    csp.visualTopology?.let { topo ->
        out.add(
            spec(
                "InteractiveCanvasLR", "canvas",
                mapOf("nodeCount" to topo.nodes.size, "edgeCount" to topo.edges.size, "nodeColours" to nodeColours(topo.nodes)),
            ),
        )
    }
    val matrix = csp.comparativeMatrix
    if (matrix != null && hasEntities(matrix)) {
        out.add(spec("SortableMatrix", "matrix", mapOf("entityCount" to matrix.entities.size, "attributeCount" to matrix.attributes.size)))
    }
    if (csp.provenanceLedger.isNotEmpty()) {
        out.add(spec("SplitInspector", "inspector", mapOf("spanIds" to csp.provenanceLedger.map { it.spanId })))
    }
    if (csp.hitlProposal != null) {
        val approve = approvals.firstOrNull()
        out.add(spec("SplitDiffModal", "diff-modal", mapOf("rationale" to csp.hitlProposal.humanRationale, "approve" to approve)))
        if (approve == null) out.add(spec("PinForDesk", "pin"))
    }
    return Parts(out, null)
}

/** D-4 compile: pure `(csp, renderCell, viewport, settings) -> RenderPlan`. No camera shift is derived without layout rects. */
fun compile(csp: Csp, cell: String, vp: com.example.capme.viewport.Viewport, settings: CompilerSettings): RenderPlan {
    val allowed = settings.allowedSurfaces
    val parts = when (cell) {
        "GLANCEABLE_MOBILE" -> glanceableMobile(csp, cell, allowed)
        "GLANCEABLE_DESKTOP" -> glanceableDesktop(csp, cell, allowed)
        "DEEP_AUDIT_MOBILE" -> deepAuditMobile(csp, cell, allowed)
        "DEEP_AUDIT_DESKTOP" -> deepAuditDesktop(csp, cell, allowed)
        else -> Parts(emptyList(), null)
    }
    val glance = cell == "GLANCEABLE_MOBILE" || cell == "GLANCEABLE_DESKTOP"
    val pulse = if (glance) parts.graph?.nodes?.firstOrNull()?.id else null
    return RenderPlan(cell, parts.components, pulse, Camera(0.0))
}
