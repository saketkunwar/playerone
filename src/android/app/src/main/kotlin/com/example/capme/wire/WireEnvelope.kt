package com.example.capme.wire

import com.example.data.model.Envelope
import com.squareup.moshi.Moshi

/** Wire_Protocol constants and envelope-shape validation (Req 3.1, 3.9 to 3.12). */
object WireProtocol {
    const val VERSION = 1

    private val UUID4 =
        Regex("^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$", RegexOption.IGNORE_CASE)

    fun isUuid4(value: Any?): Boolean = value is String && UUID4.matches(value)

    private val moshi = Moshi.Builder().build()
    private val anyAdapter = moshi.adapter(Any::class.java)

    private fun isInteger(value: Any?): Boolean =
        value is Number && value !is Float && value.toDouble().let { it.isFinite() && it == Math.rint(it) }

    /**
     * Parse a text frame. Returns null when it is not a JSON object with `v`, `id` (UUIDv4),
     * `type`, `ts` and a `payload` object; the receiver then discards it without an ack (Req 3.12).
     */
    fun parseEnvelope(raw: String): Envelope? {
        val data = try {
            anyAdapter.fromJson(raw)
        } catch (e: Exception) {
            return null
        }
        if (data !is Map<*, *>) return null
        val v = data["v"]
        val id = data["id"]
        val type = data["type"]
        val ts = data["ts"]
        val payload = data["payload"]
        if (!isInteger(v) || !isUuid4(id)) return null
        if (type !is String || type.isEmpty() || type.length > 64) return null
        if (!isInteger(ts) || payload !is Map<*, *>) return null
        if (payload.keys.any { it !is String }) return null
        @Suppress("UNCHECKED_CAST")
        return Envelope(
            v = (v as Number).toInt(),
            id = id as String,
            type = type,
            ts = (ts as Number).toLong(),
            payload = payload as Map<String, Any?>
        )
    }

    /** Backend-to-client event types the Android_App processes (Req 3.2). */
    val KNOWN_TYPES: Set<String> =
        setOf("csp.ready", "earcon.cue", "hitl.request", "ledger.update", "pkm.change", "notice")

    private val SURFACES = setOf("VOICE", "TAP", "DESKTOP_DIFF")
    private val CODE = Regex("^[A-Z][A-Z0-9]*(_[A-Z0-9]+)*$")

    /**
     * Shape check of a known type's payload (Req 3.11): required keys, JSON types, no extra keys.
     * Deep validation of the CSP itself belongs to the compiler, not the wire layer.
     */
    /**
     * `hitl.request`: engine fields plus optional `agent_session_id` and `action`. `message_id`
     * is null exactly when `agent_session_id` is present (agent proposals).
     */
    private fun hitlRequestValid(p: Map<String, Any?>): Boolean {
        val required = setOf("proposal_id", "risk_tier", "reversible", "summary", "allowed_surfaces")
        val allowed = required + setOf("message_id", "agent_session_id", "action")
        if (!p.keys.containsAll(required) || !allowed.containsAll(p.keys)) return false
        val agentId = p["agent_session_id"]
        val messageId = p["message_id"]
        val agentOk = if (p.containsKey("agent_session_id")) agentId is String && agentId.isNotEmpty() else true
        val hasAgent = p.containsKey("agent_session_id")
        val messageOk = if (hasAgent) messageId == null else isUuid4(messageId)
        val actionOk = !p.containsKey("action") || p["action"] is Map<*, *>
        return agentOk && messageOk && actionOk && isUuid4(p["proposal_id"]) &&
            p["risk_tier"] is String &&
            (p["reversible"] as? Number)?.toDouble()?.let { it in 0.0..1.0 } == true &&
            p["summary"] is String &&
            (p["allowed_surfaces"] as? List<*>)?.all { it in SURFACES } == true
    }

    fun payloadValid(type: String, p: Map<String, Any?>): Boolean {
        fun keys(vararg k: String) = p.keys == k.toSet()
        return when (type) {
            "csp.ready" -> keys("message_id", "csp", "render_cell") &&
                isUuid4(p["message_id"]) && p["csp"] is Map<*, *> && p["render_cell"] is Map<*, *>
            "earcon.cue" -> keys("message_id", "cue") && isUuid4(p["message_id"]) &&
                (p["cue"] as? String)?.isNotEmpty() == true
            "hitl.request" -> hitlRequestValid(p)
            "ledger.update" -> keys("entry") && p["entry"] is Map<*, *>
            "pkm.change" -> keys("change") && p["change"] is Map<*, *>
            "notice" -> keys("code", "text") &&
                (p["code"] as? String)?.let { CODE.matches(it) } == true && p["text"] is String
            else -> true
        }
    }
}
