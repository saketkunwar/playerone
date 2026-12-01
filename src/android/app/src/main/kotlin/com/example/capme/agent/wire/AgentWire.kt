package com.example.capme.agent.wire

import com.squareup.moshi.Moshi
import java.util.UUID

/** Agent events on the Wire_Protocol (Req 6): payload models, parser and per-session applier. */
data class AgentWireEnvelope(
    val v: Int,
    val id: String,
    val type: String,
    val payload: Map<String, Any?>,
    val ts: Long? = null,
)

private val moshi = Moshi.Builder().build()
private val anyAdapter = moshi.adapter(Any::class.java).serializeNulls()

private fun isStr(value: Any?): Boolean = value is String && value.isNotEmpty()

private fun isInt(value: Any?, min: Long): Boolean =
    value is Number && value !is Float && value.toDouble().let { it == Math.rint(it) && it >= min }

private val CONTROL_ACTIONS = setOf("start", "cancel", "cancel_and_clear", "resume", "close", "set_mode")

private fun controlValid(p: Map<String, Any?>): Boolean {
    val action = p["action"] as? String ?: return false
    if (action !in CONTROL_ACTIONS) return false
    val session = p["agent_session_id"]
    if (action == "start") return isStr(p["project_id"]) && session == null
    if (!isStr(session)) return false
    return action != "set_mode" || isStr(p["mode"])
}

/** Shape check of the agent payloads of Req 6.2 and 6.3. Unknown types pass through. */
fun agentPayloadValid(type: String, p: Map<String, Any?>, lenient: Boolean = false): Boolean = when (type) {
    "agent.session" -> p["session"] is Map<*, *>
    "agent.event" -> {
        val event = p["event"] as? Map<*, *>
        isStr(p["agent_session_id"]) && isInt(p["seq"], 1) && event != null &&
            isStr(event["kind"]) && event["payload"] is Map<*, *>
    }
    // lenient: the backend sends the facts of a turn as an object (rows, files_changed, ...), not a list.
    "agent.facts" -> isStr(p["agent_session_id"]) && isInt(p["turn_index"], 0) &&
        (p["facts"] is List<*> || (lenient && p["facts"] is Map<*, *>))
    "desk.open", "desk.open.request" -> isStr(p["agent_session_id"]) && isInt(p["turn_index"], 0)
    "agent.prompt" -> isStr(p["agent_session_id"]) && p["text"] is String &&
        (p["input"] == "TEXT" || p["input"] == "VOICE")
    "agent.subscribe" -> isStr(p["agent_session_id"]) && isInt(p["from_seq"], 1)
    "agent.control" -> controlValid(p)
    // Req 6.4: message_id may be null only for an agent request, which carries agent_session_id.
    "hitl.request" -> (p["agent_session_id"] == null || isStr(p["agent_session_id"])) &&
        (p["action"] == null || p["action"] is String || (lenient && p["action"] is Map<*, *>)) &&
        (!p.containsKey("message_id") || p["message_id"] != null || isStr(p["agent_session_id"]))
    "hitl.request.withdrawn" -> isStr(p["proposal_id"])
    else -> true
}

/** JSON numbers parse as Double; integral values return as Int or Long so models compare equal. */
private fun normalize(value: Any?): Any? = when (value) {
    is Map<*, *> -> value.entries.associate { (k, v) -> k as String to normalize(v) }
    is List<*> -> value.map { normalize(it) }
    is Double ->
        if (value == Math.rint(value) && !value.isInfinite()) {
            if (value >= Int.MIN_VALUE && value <= Int.MAX_VALUE) value.toInt() else value.toLong()
        } else value
    else -> value
}

fun serializeAgentEnvelope(envelope: AgentWireEnvelope): String {
    val m = linkedMapOf<String, Any?>(
        "v" to envelope.v, "id" to envelope.id, "type" to envelope.type,
    )
    envelope.ts?.let { m["ts"] = it }
    m["payload"] = envelope.payload
    return anyAdapter.toJson(m)
}

/** Parse and validate a frame. Throws IllegalArgumentException when it is not a valid envelope. */
fun parseAgentEnvelope(raw: String, lenient: Boolean = false): AgentWireEnvelope {
    val data = try {
        anyAdapter.fromJson(raw)
    } catch (e: Exception) {
        throw IllegalArgumentException("invalid JSON", e)
    }
    require(data is Map<*, *>) { "envelope must be an object" }
    require(isInt(data["v"], 0)) { "invalid v" }
    val id = data["id"]
    require(isStr(id)) { "invalid id" }
    val type = data["type"]
    require(type is String && type.length in 1..64) { "invalid type" }
    require(data["ts"] == null || isInt(data["ts"], 0)) { "invalid ts" }
    val payload = data["payload"]
    require(payload is Map<*, *> && payload.keys.all { it is String }) { "invalid payload" }
    @Suppress("UNCHECKED_CAST")
    val body = normalize(payload) as Map<String, Any?>
    require(agentPayloadValid(type as String, body, lenient)) { "invalid $type payload" }
    return AgentWireEnvelope(
        v = (data["v"] as Number).toInt(),
        id = id as String,
        type = type,
        payload = body,
        ts = (data["ts"] as Number?)?.toLong(),
    )
}

/** Applies agent.event envelopes in per-session order; a gap triggers agent.subscribe (Req 6.6). */
class AgentEventApplier(
    private val onEvent: (AgentWireEnvelope) -> Unit,
    private val onSubscribe: (AgentWireEnvelope) -> Unit,
    private val onApprovalWithdrawn: (String) -> Unit,
) {
    private val cursors = mutableMapOf<String, Int>()
    private val pending = linkedSetOf<String>()

    /** Per session: the `from_seq` already requested for the current gap, and the seqs seen past it. */
    private class Gap(val from: Int, val seen: MutableSet<Int>)
    private val gaps = mutableMapOf<String, Gap>()

    fun lastApplied(sessionId: String): Int = cursors[sessionId] ?: 0

    fun pendingApprovals(): List<String> = pending.toList()

    /** Remove an approval that this client answered itself. */
    fun resolve(proposalId: String) {
        pending.remove(proposalId)
    }

    fun apply(envelope: AgentWireEnvelope) {
        val p = envelope.payload
        when (envelope.type) {
            "agent.event" -> applyEvent(envelope)
            "hitl.request" -> {
                val proposal = p["proposal_id"]
                if (isStr(p["agent_session_id"]) && proposal is String && proposal.isNotEmpty()) {
                    pending.add(proposal)
                }
            }
            "hitl.request.withdrawn" -> {
                val proposal = p["proposal_id"]
                if (proposal is String && proposal.isNotEmpty()) {
                    pending.remove(proposal)
                    onApprovalWithdrawn(proposal)
                }
            }
        }
    }

    private fun applyEvent(envelope: AgentWireEnvelope) {
        val p = envelope.payload
        if (!agentPayloadValid("agent.event", p)) return
        val session = p["agent_session_id"] as String
        val seq = (p["seq"] as Number).toInt()
        val event = p["event"] as Map<*, *>
        val last = lastApplied(session)
        if (seq <= last) return
        if (seq > last + 1) {
            val gap = gaps[session]
            if (gap == null || gap.from != last + 1) {
                // Ask once per gap; later events past the same gap wait for that replay.
                gaps[session] = Gap(last + 1, mutableSetOf(seq))
                onSubscribe(
                    AgentWireEnvelope(
                        v = envelope.v,
                        id = UUID.randomUUID().toString(),
                        type = "agent.subscribe",
                        payload = mapOf("agent_session_id" to session, "from_seq" to last + 1),
                    ),
                )
                return
            }
            if (gap.seen.add(seq)) return
            // The replay sent this event again without the missing ones: the backend has no
            // record of them, so step over the hole instead of asking again forever.
        }
        gaps.remove(session)
        val body = event["payload"] as Map<*, *>
        val merged = body["merged_seq_to"]
        cursors[session] = if (isInt(merged, seq.toLong())) (merged as Number).toInt() else seq
        val proposal = body["proposal_id"]
        if (event["kind"] == "PERMISSION_REQUEST" && proposal is String && proposal.isNotEmpty()) {
            pending.add(proposal)
        }
        onEvent(envelope)
    }
}

/** Builders for the messages a session screen sends (Req 6.3, 16.3). */
object AgentCommands {
    fun prompt(sessionId: String, text: String, id: String = UUID.randomUUID().toString()): AgentWireEnvelope =
        AgentWireEnvelope(1, id, "agent.prompt", mapOf("agent_session_id" to sessionId, "text" to text, "input" to "TEXT"))

    /** `hitl.answer`: a tap is surface TAP, confirmation step 1 (the backend refuses TAP for HIGH_CRITICAL with a notice). */
    fun answer(proposalId: String, approve: Boolean, id: String = UUID.randomUUID().toString()): AgentWireEnvelope =
        AgentWireEnvelope(
            1,
            id,
            "hitl.answer",
            mapOf(
                "proposal_id" to proposalId,
                "decision" to if (approve) "APPROVE" else "DECLINE",
                "surface" to "TAP",
                "confirmation_step" to 1,
            ),
        )

    /** `agent.control` cancel: stops the running turn. */
    /**
     * `voice.transcript`: what the person said, recognised on the phone. The backend's Voice_Intent_Resolver decides
     * what it means (an approve, a decline, a new request); the phone decides nothing.
     */
    fun voiceTranscript(text: String, id: String = UUID.randomUUID().toString()): AgentWireEnvelope =
        AgentWireEnvelope(1, id, "voice.transcript", mapOf("text" to text))

    fun cancel(sessionId: String, id: String = UUID.randomUUID().toString()): AgentWireEnvelope =
        AgentWireEnvelope(
            1,
            id,
            "agent.control",
            mapOf("action" to "cancel", "agent_session_id" to sessionId, "project_id" to null, "mode" to null),
        )

    fun setMode(sessionId: String, mode: String, id: String = UUID.randomUUID().toString()): AgentWireEnvelope =
        AgentWireEnvelope(
            1,
            id,
            "agent.control",
            mapOf("action" to "set_mode", "agent_session_id" to sessionId, "project_id" to null, "mode" to mode),
        )
}
