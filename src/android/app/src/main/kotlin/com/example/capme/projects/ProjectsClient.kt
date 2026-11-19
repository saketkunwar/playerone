package com.example.capme.projects

import com.example.capme.agent.wire.AgentCommands
import com.example.capme.agent.wire.AgentWireEnvelope
import com.example.capme.agent.wire.parseAgentEnvelope
import com.example.capme.connect.Connection
import com.example.capme.earcon.AgentCue
import com.example.capme.session.DeskCommands
import com.example.capme.session.SessionTracker
import com.example.capme.session.SessionsState
import com.example.capme.wire.CapmeSocket
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.CoroutineStart
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch

/**
 * Owns the bridge socket of the Project and session screens. The backend sends `project.list` on connect;
 * the client folds `project.list` into [state] and `agent.session`, `agent.event`, `hitl.request`,
 * `agent.facts` and `csp.ready` into [sessions], and sends session commands.
 * Acks are on (`autoAck = true`): this socket has no WireSession journal.
 * One collector runs between `start` and `stop`; a restart replaces it, it never adds a second one.
 */
class ProjectsClient(
    private val scope: CoroutineScope,
    private val socket: BridgeSocket,
    /** Called for each Earcon an agent event or permission request calls for (Req 15.6). */
    private val onCue: (AgentCue) -> Unit = {},
) {
    constructor(scope: CoroutineScope, clientId: String, onCue: (AgentCue) -> Unit = {}) :
        this(scope, CapmeBridgeSocket(CapmeSocket(scope, clientId)), onCue)

    /** Connecting, connected, or why the last attempt failed. */
    val link: Flow<LinkState> get() = socket.link

    private val _state = MutableStateFlow(ProjectsState())
    val state: StateFlow<ProjectsState> = _state.asStateFlow()
    private val tracker = SessionTracker()
    private val _sessions = MutableStateFlow(SessionsState())
    val sessions: StateFlow<SessionsState> = _sessions.asStateFlow()
    private var collector: Job? = null

    fun start(connection: Connection) {
        collector?.cancel()
        // UNDISPATCHED: the collector must be subscribed before the socket can deliver its first frame.
        collector = scope.launch(start = CoroutineStart.UNDISPATCHED) { socket.incomingRaw.collect { onFrame(it) } }
        socket.connect(connection.address, connection.token)
    }

    fun stop() {
        collector?.cancel()
        collector = null
        socket.disconnect()
    }

    private fun onFrame(raw: String) {
        val env = try {
            parseAgentEnvelope(raw, lenient = true)
        } catch (e: IllegalArgumentException) {
            return
        }
        _state.value = _state.value.apply(env)
        tracker.apply(env).forEach { send(it) }
        _sessions.value = tracker.state
        tracker.takeCues().forEach(onCue)
    }

    fun send(envelope: AgentWireEnvelope): Boolean = socket.send(envelope.type, envelope.payload)

    /** Opens [sessionId]: subscribes from the first event this client has not applied. */
    fun open(sessionId: String): Boolean = send(tracker.open(sessionId))

    fun prompt(sessionId: String, text: String): Boolean {
        val sent = send(AgentCommands.prompt(sessionId, text))
        // A frame that could not be sent now is queued by the transport, so it is recorded either way.
        tracker.prompted(sessionId, text)
        _sessions.value = tracker.state
        return sent
    }

    fun answer(proposalId: String, approve: Boolean): Boolean {
        val sent = send(AgentCommands.answer(proposalId, approve))
        tracker.answered(proposalId, approve)
        _sessions.value = tracker.state
        return sent
    }

    fun voiceTranscript(text: String): Boolean = send(AgentCommands.voiceTranscript(text))

    fun cancel(sessionId: String): Boolean = send(AgentCommands.cancel(sessionId))

    fun setMode(sessionId: String, mode: String): Boolean = send(AgentCommands.setMode(sessionId, mode))

    fun deskOpen(sessionId: String, turnIndex: Int): Boolean = send(DeskCommands.openOnDesk(sessionId, turnIndex))

    fun clearNotice() {
        tracker.clearNotice()
        _sessions.value = tracker.state
    }
}
