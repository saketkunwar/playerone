package com.example.capme.earcon

import com.example.capme.agent.wire.AgentWireEnvelope

/** One cue to hand to the Earcon_Engine, with the key it deduplicates on (design A15). */
data class AgentCue(val key: String, val cue: EarconCue)

/**
 * Which Earcon an agent wire message calls for (Req 15.6): PROMPT_HITL for a permission request, AGENT_DONE for a
 * turn that ends with END_TURN, AGENT_FAILED for FAILED, BACKEND_CRASHED or BACKEND_ERROR. Pure.
 *
 * OPEN POINTS (the spec is silent):
 * - A subscribe replays old events. An event older than [FRESH_MS] by its `received_at` plays no cue, so that opening
 *   a session with many finished turns is silent. This compares the backend clock with the phone clock.
 * - ALERT_CONFLICT for an Ungated_Action is not produced here.
 */
object AgentEarcons {
    const val FRESH_MS = 120_000L
    private val FAILED_STOPS = setOf("BACKEND_CRASHED", "BACKEND_ERROR")

    /** The cue of an in-order `agent.event`, or null. [nowMs] is the phone clock in epoch milliseconds. */
    fun forEvent(env: AgentWireEnvelope, nowMs: Long): AgentCue? {
        if (env.type != "agent.event") return null
        val session = env.payload["agent_session_id"] as? String
        if (session.isNullOrEmpty()) return null
        val event = env.payload["event"] as? Map<*, *> ?: return null
        val receivedAt = (event["received_at"] as? Number)?.toLong()
        if (receivedAt != null && nowMs - receivedAt > FRESH_MS) return null
        val body = event["payload"] as? Map<*, *>
        val cue = when (event["kind"]) {
            "TURN_END" -> when (val stop = body?.get("stop_reason")) {
                "END_TURN" -> EarconCue.AGENT_DONE
                else -> if (stop in FAILED_STOPS) EarconCue.AGENT_FAILED else null
            }
            "STATUS" -> if (body?.get("status") == "FAILED") EarconCue.AGENT_FAILED else null
            else -> null
        } ?: return null
        val turn = (event["turn_index"] as? Number)?.toInt() ?: 0
        return AgentCue(agentTurnDedupeKey(session, turn), cue)
    }

    /** The cue of a `hitl.request` that belongs to an Agent_Session: PROMPT_HITL keyed by the proposal id. */
    fun forRequest(env: AgentWireEnvelope): AgentCue? {
        if (env.type != "hitl.request") return null
        val session = env.payload["agent_session_id"] as? String
        val proposal = env.payload["proposal_id"] as? String
        if (session.isNullOrEmpty() || proposal.isNullOrEmpty()) return null
        return AgentCue(proposal, EarconCue.PROMPT_HITL)
    }
}
