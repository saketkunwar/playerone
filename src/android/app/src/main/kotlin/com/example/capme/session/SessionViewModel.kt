package com.example.capme.session

import com.example.capme.agent.wire.AgentWireEnvelope
import java.util.UUID

/** Wire messages of the session views (Req 16.3). */
object DeskCommands {
    /** `desk.open.request`: asks every connected Desktop_Client to open [sessionId] at [turnIndex] in DEEP_AUDIT_DESKTOP. */
    fun openOnDesk(sessionId: String, turnIndex: Int, id: String = UUID.randomUUID().toString()): AgentWireEnvelope =
        AgentWireEnvelope(
            v = 1,
            id = id,
            type = "desk.open.request",
            payload = mapOf("agent_session_id" to sessionId, "turn_index" to maxOf(0, turnIndex)),
        )
}

/** Typed reading of the glance plan blocks produced by AgentViewCompiler (Req 14.4). Pure. */
data class GlanceModel(
    val statusText: String,
    val headline: String,
    val filesChanged: Int,
    val pendingApprovals: Int,
    val ungated: Int,
    val checksPass: Int,
    val checksFail: Int,
    val checksStale: Int,
    /** Proposal id of the oldest TAP-capable pending approval, or null when there is no dock. */
    val dockProposalId: String?,
) {
    /** The counters as label to count, in display order. */
    fun counters(): List<Pair<String, Int>> = listOf(
        "Files changed" to filesChanged,
        "Pending approvals" to pendingApprovals,
        "Ungated actions" to ungated,
        "Checks passing" to checksPass,
        "Checks failing" to checksFail,
        "Checks stale" to checksStale,
    )

    companion object {
        fun from(plan: List<Map<String, Any?>>): GlanceModel {
            fun first(type: String) = plan.firstOrNull { it["type"] == type }
            fun int(b: Map<String, Any?>?, k: String) = (b?.get(k) as? Number)?.toInt() ?: 0
            val counters = first("Counters")
            return GlanceModel(
                statusText = first("StatusLabel")?.get("text") as? String ?: "",
                headline = first("Headline")?.get("text") as? String ?: "",
                filesChanged = int(counters, "files_changed"),
                pendingApprovals = int(counters, "pending_approvals"),
                ungated = int(counters, "ungated"),
                checksPass = int(counters, "checks_pass"),
                checksFail = int(counters, "checks_fail"),
                checksStale = int(counters, "checks_stale"),
                dockProposalId = first("ApprovalDock")?.get("proposal_id") as? String,
            )
        }
    }
}

/** One line of a unified diff, classified for colouring. Text is shown as plain text only (Req 14.7). */
enum class DiffLineKind { ADDED, REMOVED, HUNK, CONTEXT }

data class DiffLine(val kind: DiffLineKind, val text: String)

object UnifiedDiff {
    fun classify(diff: String): List<DiffLine> = if (diff.isEmpty()) emptyList() else diff.split("\n").map {
        val kind = when {
            it.startsWith("+++") || it.startsWith("---") || it.startsWith("@@") -> DiffLineKind.HUNK
            it.startsWith("+") -> DiffLineKind.ADDED
            it.startsWith("-") -> DiffLineKind.REMOVED
            else -> DiffLineKind.CONTEXT
        }
        DiffLine(kind, it)
    }
}
