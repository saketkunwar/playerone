package com.example.capme.projects

import com.example.capme.agent.wire.AgentWireEnvelope
import java.util.UUID

/** Backend choices for a new session (`Backend` in the Python Projects module). */
enum class BackendChoice(val wire: String) {
    KIRO_ACP("KIRO_ACP"),
    DIRECT("DIRECT");

    companion object {
        fun fromWire(value: Any?): BackendChoice? = entries.firstOrNull { it.wire == value }
    }
}

/** The fields of a Project the phone shows. Create and edit do not exist on Android (Req 1.6). */
data class ProjectSummary(
    val projectId: String,
    val name: String,
    val root: String,
    val defaultBackend: BackendChoice,
)

/** Builds the Project list from a `project.list` payload (Req 1.6). */
object ProjectListModel {
    /**
     * Returns the non-archived Projects in payload order. The backend already filters for Android; archived
     * entries are dropped again here. Entries without a project id or a name are skipped.
     */
    fun fromPayload(payload: Map<String, Any?>): List<ProjectSummary> {
        val items = payload["projects"] as? List<*> ?: return emptyList()
        return items.mapNotNull { item ->
            val p = item as? Map<*, *> ?: return@mapNotNull null
            if (p["archived"] == true) return@mapNotNull null
            val id = p["project_id"] as? String
            val name = p["name"] as? String
            if (id.isNullOrEmpty() || name.isNullOrEmpty()) return@mapNotNull null
            ProjectSummary(
                projectId = id,
                name = name,
                root = p["root"] as? String ?: "",
                defaultBackend = BackendChoice.fromWire(p["default_backend"]) ?: BackendChoice.KIRO_ACP,
            )
        }
    }
}

/** Wire messages for starting and opening sessions (Req 6.3). */
object SessionCommands {
    /** `agent.control` with action `start`; `backend` is the chosen backend, `mode` stays null. */
    fun start(project: ProjectSummary, backend: BackendChoice, id: String = UUID.randomUUID().toString()): AgentWireEnvelope =
        AgentWireEnvelope(
            v = 1,
            id = id,
            type = "agent.control",
            payload = mapOf(
                "action" to "start",
                "agent_session_id" to null,
                "project_id" to project.projectId,
                "backend" to backend.wire,
                "mode" to null,
            ),
        )

    /** `agent.subscribe` to open a session, replaying from [fromSeq] (1 for a full replay). */
    fun open(sessionId: String, fromSeq: Int = 1, id: String = UUID.randomUUID().toString()): AgentWireEnvelope =
        AgentWireEnvelope(
            v = 1,
            id = id,
            type = "agent.subscribe",
            payload = mapOf("agent_session_id" to sessionId, "from_seq" to fromSeq),
        )
}

/** What the Project screen shows: the loaded Projects (null until the first `project.list`) and open sessions. */
data class ProjectsState(
    val projects: List<ProjectSummary>? = null,
    /** Running session id per project id, from `agent.session` events. */
    val sessions: Map<String, String> = emptyMap(),
) {
    fun apply(envelope: AgentWireEnvelope): ProjectsState = when (envelope.type) {
        "project.list" -> copy(projects = ProjectListModel.fromPayload(envelope.payload))
        "agent.session" -> applySession(envelope.payload["session"] as? Map<*, *>)
        else -> this
    }

    private fun applySession(session: Map<*, *>?): ProjectsState {
        val sessionId = session?.get("agent_session_id") as? String
        val projectId = session?.get("project_id") as? String
        if (sessionId.isNullOrEmpty() || projectId.isNullOrEmpty()) return this
        return if (session["status"] in ENDED) {
            if (sessions[projectId] == sessionId) copy(sessions = sessions - projectId) else this
        } else {
            copy(sessions = sessions + (projectId to sessionId))
        }
    }

    private companion object {
        val ENDED = setOf("CLOSED", "FAILED")
    }
}

/** Frame handling for the Project screen: parses a received frame and folds it into [state]. */
fun ProjectsState.applyRaw(raw: String): ProjectsState = try {
    apply(com.example.capme.agent.wire.parseAgentEnvelope(raw))
} catch (e: IllegalArgumentException) {
    this
}
