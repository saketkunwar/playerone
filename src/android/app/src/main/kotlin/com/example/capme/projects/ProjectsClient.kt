package com.example.capme.projects

import com.example.capme.agent.wire.AgentWireEnvelope
import com.example.capme.connect.Connection
import com.example.data.remote.VoiceBridgeWebSocket
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch

/**
 * Owns the bridge socket of the Project screen. The backend sends `project.list` on connect; the client
 * folds `project.list` and `agent.session` frames into [state] and sends session commands.
 * Acks are on (`autoAck = true`): this socket has no WireSession journal.
 */
class ProjectsClient(private val scope: CoroutineScope) {
    private val socket = VoiceBridgeWebSocket(scope)
    private val _state = MutableStateFlow(ProjectsState())
    val state: StateFlow<ProjectsState> = _state.asStateFlow()

    fun start(connection: Connection) {
        scope.launch { socket.incomingRaw.collect { raw -> _state.value = _state.value.applyRaw(raw) } }
        socket.connect(connection.address, connection.token)
    }

    fun send(envelope: AgentWireEnvelope): Boolean = socket.sendEnvelope(envelope.type, envelope.payload)

    fun stop() = socket.disconnect()
}
