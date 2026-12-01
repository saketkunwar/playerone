package com.example.capme.session

import com.example.capme.ui.UiText
import com.example.capme.agent.wire.AgentEventApplier
import com.example.capme.earcon.AgentCue
import com.example.capme.earcon.AgentEarcons
import com.example.capme.agent.wire.AgentWireEnvelope

/**
 * Session state of the phone: a pure fold from wire envelopes to what the session screens show and to the
 * Agent_View_Compiler input (design A11, A12; Req 2.8, 6, 8.1, 14.2, 16.3). Same field mapping as
 * src/desktop/src/agent/state.ts.
 *
 * OPEN POINTS (the spec is silent):
 * - `agent.event` carries no turn number. A turn is the run of events up to a TURN_END, so the k-th TURN_END
 *   closes turn "k", which is the `turn_index` of `agent.facts`.
 * - An approval is removed when this client answers it; a refused answer arrives as a `notice`.
 * - The prompt of a turn is known only to the client that sent it; a replayed turn shows no prompt.
 */

/** Backend capabilities as `agent.session` carries them. A capability that is not advertised hides its control (Req 2.8). */
data class SessionCaps(
    val tools: Boolean = false,
    val permissions: Boolean = false,
    val resume: Boolean = false,
    val modes: Boolean = false,
    val usage: Boolean = false,
    val availableModes: List<String> = emptyList(),
) {
    companion object {
        fun parse(v: Any?): SessionCaps? {
            val m = v as? Map<*, *> ?: return null
            return SessionCaps(
                tools = m["tools"] == true,
                permissions = m["permissions"] == true,
                resume = m["resume"] == true,
                modes = m["modes"] == true,
                usage = m["usage"] == true,
                availableModes = (m["available_modes"] as? List<*>).orEmpty().filterIsInstance<String>(),
            )
        }
    }
}

data class FactsEntry(
    val rows: List<Map<String, Any?>>,
    val filesChanged: List<String>,
    val ungated: List<String>,
    val presenterMessageId: String?,
)

data class UsageEntry(val credits: Double = 0.0, val tokens: Double = 0.0, val contextPercent: Double = 0.0)

data class SessionEntry(
    val id: String,
    val projectId: String,
    val status: String,
    val title: String? = null,
    /** Unresolved ungated actions: while above 0 the session accepts no new prompt. */
    val hold: Int = 0,
    val caps: SessionCaps? = null,
    val turns: List<Map<String, Any?>> = emptyList(),
    val turnsEnded: Int = 0,
    val turnOpen: Boolean = false,
    val approvals: List<Map<String, Any?>> = emptyList(),
    val facts: Map<Int, FactsEntry> = emptyMap(),
    val usage: UsageEntry = UsageEntry(),
    val raw: List<Any?> = emptyList(),
    val queued: List<String> = emptyList(),
) {
    /** Stop is offered only while the session runs (Req 2.8). */
    val running: Boolean get() = status == "RUNNING" || status == "AWAITING_APPROVAL"

    /** A closed or failed session takes no prompt. */
    val accepting: Boolean get() = status != "CLOSED" && status != "FAILED"
}

/**
 * The spoken projection of an approval CSP: what the agent wants in a few plain words, and what can be said
 * about it. Text is always shown; [spoken] is what voice output reads.
 */
data class ApprovalGist(val messageId: String, val proposalId: String, val headline: String, val prompt: String) {
    val spoken: String get() = listOf(headline, prompt).filter { it.isNotBlank() }.joinToString(" ")
}

data class SessionsState(
    val sessions: Map<String, SessionEntry> = emptyMap(),
    val order: List<String> = emptyList(),
    /** Presenter CSPs by message_id. */
    val csp: Map<String, Map<String, Any?>> = emptyMap(),
    val notice: String? = null,
    /** The backend's explanation for [notice], when it sent one. */
    val noticeText: String? = null,
    val deskOpen: Pair<String, Int>? = null,
) {
    fun apply(env: AgentWireEnvelope): SessionsState {
        val p = env.payload
        return when (env.type) {
            "agent.session" -> applySession(p["session"] as? Map<*, *>)
            "agent.event" -> {
                val event = p["event"] as? Map<*, *> ?: return this
                val body = event["payload"] as? Map<*, *> ?: return this
                edit(p["agent_session_id"] as? String) { applyEvent(it, event["kind"] as? String ?: "", body) }
            }
            "agent.facts" -> applyFacts(p)
            "hitl.request" -> applyRequest(env)
            "hitl.request.withdrawn" -> dropApproval(p["proposal_id"] as? String ?: "", null)
            "csp.ready" -> {
                val csp = p["csp"] as? Map<*, *>
                val id = csp?.get("message_id") as? String
                @Suppress("UNCHECKED_CAST")
                if (id != null && csp["epistemic_summary"] is Map<*, *> && csp["spoken_projection"] is Map<*, *>) {
                    copy(csp = this.csp + (id to (csp as Map<String, Any?>)))
                } else this
            }
            "desk.open" -> {
                val id = p["agent_session_id"] as? String
                val turn = (p["turn_index"] as? Number)?.toInt()
                if (id.isNullOrEmpty() || turn == null) this else copy(deskOpen = id to turn)
            }
            "notice" -> {
                val code = p["code"] as? String ?: ""
                if (code.isEmpty() || code in TIMING) this else copy(notice = code, noticeText = (p["text"] as? String)?.takeIf { it.isNotEmpty() })
            }
            else -> this
        }
    }

    /** The user typed a prompt: queue it for the next turn, or open the turn now. */
    fun prompted(sessionId: String, text: String): SessionsState = edit(sessionId) { e ->
        if (e.turnOpen) e.copy(queued = e.queued + text) else openTurn(e.copy(queued = listOf(text) + e.queued))
    }

    /** This client answered [proposalId]: drop the approval and record the decision on the running turn. */
    fun answered(proposalId: String, approved: Boolean): SessionsState =
        dropApproval(proposalId, if (approved) "APPROVED" else "DECLINED")

    fun clearNotice(): SessionsState = copy(notice = null, noticeText = null)

    /** The approval CSP that carries [proposalId] as its `hitl_proposal`, or null (an older backend sends none). */
    fun approvalGist(proposalId: String): ApprovalGist? =
        csp.entries.lastOrNull { (it.value["hitl_proposal"] as? Map<*, *>)?.get("proposal_id") == proposalId }?.let { gistOf(it.key, it.value) }

    /** The most recently released approval CSP, or null. */
    fun latestApprovalGist(): ApprovalGist? =
        csp.entries.lastOrNull { it.value["hitl_proposal"] is Map<*, *> }?.let { gistOf(it.key, it.value) }

    private fun gistOf(messageId: String, csp: Map<String, Any?>): ApprovalGist? {
        val spoken = csp["spoken_projection"] as? Map<*, *> ?: return null
        val headline = (spoken["bluf_headline"] as? String).orEmpty().trim()
        if (headline.isEmpty()) return null
        val pid = (csp["hitl_proposal"] as? Map<*, *>)?.get("proposal_id") as? String ?: return null
        return ApprovalGist(messageId, pid, headline, (spoken["voice_options_prompt"] as? String).orEmpty().trim())
    }

    fun clearDeskOpen(): SessionsState = copy(deskOpen = null)

    /** The Agent_View_Compiler input of one session for [renderCell] (GLANCEABLE_MOBILE or DEEP_AUDIT_MOBILE). */
    fun viewInput(sessionId: String, renderCell: String, widthPx: Double, heightPx: Double, density: Double): Map<String, Any?>? {
        val e = sessions[sessionId] ?: return null
        val factsByTurn = LinkedHashMap<String, Any?>()
        val cspByTurn = LinkedHashMap<String, Any?>()
        // Ungated actions stay in the facts of their turn after they are reviewed. Count only as many, newest first,
        // as the session still has open (`hold`), so a reviewed action does not show as a red 5.
        var openLeft = e.hold
        val ungatedOpen = HashMap<Int, List<Any?>>()
        for (turn in e.facts.keys.sortedDescending()) {
            val all = e.facts[turn]?.ungated.orEmpty()
            val take = minOf(openLeft, all.size)
            ungatedOpen[turn] = all.takeLast(take)
            openLeft -= take
        }
        val newest = e.facts.keys.maxOrNull()
        for ((turn, f) in e.facts) {
            factsByTurn[turn.toString()] = mapOf("rows" to f.rows, "files_changed" to f.filesChanged, "ungated" to (ungatedOpen[turn] ?: emptyList()))
            // At a glance, an older turn's answer is stale once a newer turn has none; show the newest turn only.
            if (renderCell == "GLANCEABLE_MOBILE" && turn != newest) continue
            val csp = f.presenterMessageId?.let { csp[it] }
            if (csp != null) cspByTurn[turn.toString()] = presenterInput(csp)
        }
        return linkedMapOf(
            "session" to buildMap { put("status", e.status); e.title?.let { put("title", it) } },
            "turns" to e.turns,
            "pending_approvals" to e.approvals,
            "facts_by_turn" to factsByTurn,
            "csp_by_turn" to cspByTurn,
            "check_runs" to emptyList<Any?>(),
            "usage" to mapOf("credits" to e.usage.credits, "tokens" to e.usage.tokens, "context_percent" to e.usage.contextPercent),
            "raw_events" to e.raw,
            "render_cell" to renderCell,
            "viewport" to mapOf("widthPx" to widthPx, "heightPx" to heightPx, "density" to density),
        )
    }

    private fun edit(id: String?, fn: (SessionEntry) -> SessionEntry): SessionsState {
        val e = id?.let { sessions[it] } ?: return this
        return copy(sessions = sessions + (e.id to fn(e)))
    }

    private fun applySession(s: Map<*, *>?): SessionsState {
        val id = s?.get("agent_session_id") as? String
        val project = s?.get("project_id") as? String
        if (id.isNullOrEmpty() || project.isNullOrEmpty()) return this
        val known = sessions[id]
        val status = (s["status"] as? String)?.ifEmpty { null } ?: known?.status ?: "IDLE"
        val title = (s["title"] as? String)?.ifEmpty { null } ?: known?.title
        val caps = SessionCaps.parse(s["capabilities"]) ?: known?.caps
        val hold = (s["hold"] as? Number)?.toInt()?.coerceAtLeast(0) ?: 0
        val entry = (known ?: SessionEntry(id, project, status)).copy(projectId = project, status = status, title = title, hold = hold, caps = caps)
        return copy(sessions = sessions + (id to entry), order = if (known == null) order + id else order)
    }

    private fun applyFacts(p: Map<String, Any?>): SessionsState {
        val f = p["facts"] as? Map<*, *> ?: return this
        val turn = (p["turn_index"] as? Number)?.toInt() ?: return this
        val rows = (f["rows"] as? List<*>).orEmpty().mapNotNull { r ->
            val m = r as? Map<*, *> ?: return@mapNotNull null
            linkedMapOf<String, Any?>("label" to (m["label"] as? String ?: ""), "value" to (m["value"] as? String ?: ""))
        }
        val entry = FactsEntry(
            rows = rows,
            filesChanged = (f["files_changed"] as? List<*>).orEmpty().filterIsInstance<String>(),
            ungated = (f["ungated"] as? List<*>).orEmpty().filterIsInstance<String>(),
            presenterMessageId = f["presenter_message_id"] as? String,
        )
        return edit(p["agent_session_id"] as? String) { it.copy(facts = it.facts + (turn to entry)) }
    }

    private fun applyRequest(env: AgentWireEnvelope): SessionsState {
        val p = env.payload
        val sid = p["agent_session_id"] as? String
        val proposal = p["proposal_id"] as? String
        if (sid.isNullOrEmpty() || proposal.isNullOrEmpty()) return this
        val action = p["action"] as? Map<*, *>
        val view = action?.get("view") as? Map<*, *>
        val kind = (view?.get("kind") as? String)?.ifEmpty { null } ?: action?.get("kind") as? String ?: ""
        val lines = (view?.get("lines") as? List<*>).orEmpty().filterIsInstance<String>()
        val surfaces = (p["allowed_surfaces"] as? List<*>).orEmpty().filterIsInstance<String>().filter { it in SURFACES }
        val approval = linkedMapOf<String, Any?>(
            "proposal_id" to proposal,
            "created_at" to (env.ts ?: 0L).toString().padStart(16, '0'),
            "summary" to (p["summary"] as? String ?: ""),
            "allowed_surfaces" to surfaces,
        )
        if (kind == "FILE_WRITE" && lines.isNotEmpty()) {
            // Req 9.12: a FILE_WRITE view is the target path followed by the unified diff.
            approval["files"] = listOf(mapOf("path" to lines[0], "diff" to lines.drop(1).joinToString("\n")))
        } else {
            approval["files"] = emptyList<Any?>()
            approval["action_kind"] = kind
            approval["lines"] = lines
        }
        return edit(sid) { e -> e.copy(approvals = e.approvals.filter { it["proposal_id"] != proposal } + approval) }
    }

    private fun dropApproval(proposalId: String, outcome: String?): SessionsState {
        val owner = order.firstOrNull { id -> sessions[id]?.approvals?.any { it["proposal_id"] == proposalId } == true } ?: return this
        return edit(owner) { e ->
            val next = e.copy(approvals = e.approvals.filter { it["proposal_id"] != proposalId })
            if (outcome == null) next
            else editTurn(next) { t ->
                t + ("decisions" to (listOfMaps(t["decisions"]) + mapOf("proposal_id" to proposalId, "outcome" to outcome)))
            }
        }
    }

    private companion object {
        val TIMING = setOf("SPEECH_STARTED", "SPEECH_ENDED", "USER_TURN_STARTED")
        val SURFACES = setOf("VOICE", "TAP", "DESKTOP_DIFF")
        const val RAW_LIMIT = 500

        @Suppress("UNCHECKED_CAST")
        fun listOfMaps(v: Any?): List<Map<String, Any?>> = (v as? List<Any?>).orEmpty().mapNotNull { it as? Map<String, Any?> }

        fun openTurn(e: SessionEntry): SessionEntry {
            if (e.turnOpen) return e
            val prompt = e.queued.firstOrNull() ?: ""
            val turn = linkedMapOf<String, Any?>("turn_id" to (e.turnsEnded + 1).toString(), "prompt" to prompt, "agent_text" to "")
            return e.copy(turns = e.turns + turn, turnOpen = true, queued = e.queued.drop(1))
        }

        fun editTurn(e: SessionEntry, fn: (Map<String, Any?>) -> Map<String, Any?>): SessionEntry {
            val opened = openTurn(e)
            val last = opened.turns.lastOrNull() ?: return opened
            return opened.copy(turns = opened.turns.dropLast(1) + fn(last))
        }

        fun toolOutput(content: Any?): String = listOfMaps(content).map { c ->
            val inner = c["content"] as? Map<*, *>
            (inner?.get("text") as? String) ?: (c["text"] as? String) ?: ""
        }.filter { it.isNotEmpty() }.joinToString("\n")

        fun num(v: Any?): Double? = (v as? Number)?.toDouble()?.takeIf { it.isFinite() }

        fun applyEvent(e: SessionEntry, kind: String, p: Map<*, *>): SessionEntry {
            val raw = (e.raw + mapOf("kind" to kind, "payload" to p)).takeLast(RAW_LIMIT)
            val base = e.copy(raw = raw)
            return when (kind) {
                "MESSAGE_CHUNK" -> editTurn(base) { t -> t + ("agent_text" to ((t["agent_text"] as? String ?: "") + (p["text"] as? String ?: ""))) }
                "PLAN" -> editTurn(base) { t ->
                    t + ("plan" to listOfMaps(p["entries"]).map {
                        mapOf("text" to ((it["content"] as? String)?.ifEmpty { null } ?: it["text"] as? String ?: ""), "status" to (it["status"] as? String ?: ""))
                    })
                }
                "TOOL_CALL" -> {
                    val id = p["toolCallId"] as? String ?: ""
                    editTurn(base) { t ->
                        val call = linkedMapOf<String, Any?>(
                            "id" to id,
                            "title" to ((p["title"] as? String)?.ifEmpty { null } ?: id),
                            "status" to ((p["status"] as? String)?.ifEmpty { null } ?: "pending"),
                            "output" to toolOutput(p["content"]),
                        )
                        t + ("tool_calls" to (listOfMaps(t["tool_calls"]).filter { it["id"] != id } + call))
                    }
                }
                "TOOL_CALL_UPDATE" -> {
                    val id = p["toolCallId"] as? String ?: ""
                    val output = toolOutput(p["content"])
                    editTurn(base) { t ->
                        t + ("tool_calls" to listOfMaps(t["tool_calls"]).map { c ->
                            if (c["id"] != id) c
                            else c + mapOf("status" to ((p["status"] as? String)?.ifEmpty { null } ?: c["status"])) +
                                (if (output.isNotEmpty()) mapOf("output" to output) else emptyMap())
                        })
                    }
                }
                "STATUS" -> (p["status"] as? String)?.ifEmpty { null }?.let { base.copy(status = it) } ?: base
                "USAGE" -> {
                    val u = base.usage
                    val input = num(p["input_tokens"])
                    val output = num(p["output_tokens"])
                    base.copy(
                        usage = UsageEntry(
                            credits = num(p["credits"]) ?: u.credits,
                            tokens = if (input != null || output != null) (input ?: 0.0) + (output ?: 0.0) else u.tokens,
                            contextPercent = num(p["context_percent"]) ?: u.contextPercent,
                        ),
                    )
                }
                "TURN_END" -> {
                    val closed = openTurn(base)
                    closed.copy(turnOpen = false, turnsEnded = closed.turnsEnded + 1)
                }
                else -> base
            }
        }

        fun presenterInput(csp: Map<String, Any?>): Map<String, Any?> {
            if (csp["system_error"] == true) return mapOf("system_error" to true)
            val spoken = csp["spoken_projection"] as? Map<*, *>
            val epistemic = csp["epistemic_summary"] as? Map<*, *>
            return mapOf(
                "system_error" to false,
                "bluf_headline" to spoken?.get("bluf_headline"),
                "derivation" to epistemic?.get("dominant_derivation"),
                "csp" to csp,
            )
        }
    }
}

/**
 * Mutable holder around [SessionsState]: orders `agent.event`s per session through [AgentEventApplier]
 * and returns the messages to send (a gap sends one `agent.subscribe`, Req 6.6). Not thread-safe: call it
 * from one dispatcher.
 */
class SessionTracker(private val clock: () -> Long = System::currentTimeMillis) {
    var state: SessionsState = SessionsState()
        private set
    private val outgoing = mutableListOf<AgentWireEnvelope>()
    private val cues = mutableListOf<AgentCue>()
    private val opened = linkedSetOf<String>()
    private val applier = AgentEventApplier(
        onEvent = {
            state = state.apply(it)
            AgentEarcons.forEvent(it, clock())?.let { cue -> cues += cue }
        },
        onSubscribe = { outgoing += it },
        onApprovalWithdrawn = { },
    )

    /** Folds [env] and returns the messages that must be sent because of it. */
    fun apply(env: AgentWireEnvelope): List<AgentWireEnvelope> {
        outgoing.clear()
        when (env.type) {
            "agent.event", "hitl.request" -> applier.apply(env)
            "hitl.request.withdrawn" -> {
                applier.apply(env)
                state = state.apply(env)
            }
            "project.list" -> outgoing += resubscribe()
            else -> state = state.apply(env)
        }
        // hitl.request goes through the applier (pending set) and the state.
        if (env.type == "hitl.request") {
            state = state.apply(env)
            AgentEarcons.forRequest(env)?.let { cues += it }
        }
        return outgoing.toList()
    }

    /** The Earcons the envelopes folded so far call for (Req 15.6), oldest first. Each is returned once. */
    fun takeCues(): List<AgentCue> = cues.toList().also { cues.clear() }

    /** `agent.subscribe` that opens [sessionId], replaying what this client has not applied yet. */
    fun open(sessionId: String): AgentWireEnvelope {
        opened += sessionId
        return com.example.capme.projects.SessionCommands.open(sessionId, applier.lastApplied(sessionId) + 1)
    }

    /** After a reconnect the backend has dropped the subscriptions: ask again for every session this client follows. */
    private fun resubscribe(): List<AgentWireEnvelope> =
        state.order.filter { it in opened || applier.lastApplied(it) > 0 }.map { open(it) }

    fun prompted(sessionId: String, text: String) {
        state = state.prompted(sessionId, text)
    }

    fun answered(proposalId: String, approved: Boolean) {
        applier.resolve(proposalId)
        state = state.answered(proposalId, approved)
    }

    fun clearNotice() {
        state = state.clearNotice()
    }

    fun clearDeskOpen() {
        state = state.clearDeskOpen()
    }
}

/** The text shown for a backend notice: friendly wording for the desk codes, else "CODE: text". */
fun describeNotice(code: String, text: String?): String = when (code) {
    "DESK_OPENED" -> "Sent to desk"
    "NO_DESK_CONNECTED" -> "No desk connected"
    "RUN_FINISHED" -> "The agent finished its run."
    "RUN_NEEDS_YOU" -> "The agent needs you."
    "UNGATED_ACTION" -> "The agent ran something without your approval. Review it on the desk."
    // What the backend says back to a spoken answer (a read-back, "Say again?"): the words, without the code.
    "VOICE_CONFIRM", "VOICE_SAY" -> text?.takeIf { it.isNotEmpty() } ?: code
    // The backend's text is written for people; the code is shown only when there is no text.
    else -> text?.takeIf { it.isNotEmpty() } ?: UiText.humanize(code)
}
