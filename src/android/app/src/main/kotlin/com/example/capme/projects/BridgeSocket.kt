package com.example.capme.projects

import com.example.capme.wire.CapmeSocket
import com.example.data.remote.ConnectionStatus
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.combine

/** What the Project list shows about the socket. */
sealed interface LinkState {
    data object Connecting : LinkState
    data object Connected : LinkState
    data class Failed(val reason: String) : LinkState
}

/** The part of the bridge socket the Project and session screens use; a JVM test drives a fake. */
interface BridgeSocket {
    /** Every received text frame. */
    val incomingRaw: Flow<String>

    /** The link state; a fake without a real link stays [LinkState.Connected]. */
    val link: Flow<LinkState> get() = MutableStateFlow(LinkState.Connected)

    fun connect(address: String, token: String)

    fun disconnect()

    /** Sends one envelope; false when it could not be sent now (the transport may queue it). */
    fun send(type: String, payload: Map<String, Any?>): Boolean
}

/** [BridgeSocket] over [CapmeSocket], the OkHttp socket for the CAPME `/ws` endpoint. */
class CapmeBridgeSocket(private val socket: CapmeSocket) : BridgeSocket {
    override val incomingRaw: Flow<String> get() = socket.incomingRaw

    override val link: Flow<LinkState> get() = combine(socket.connectionStatus, socket.failure) { status, failure ->
        when {
            status == ConnectionStatus.CONNECTED -> LinkState.Connected
            failure != null -> LinkState.Failed(failure)
            else -> LinkState.Connecting
        }
    }

    override fun connect(address: String, token: String) = socket.connect(address, token)

    override fun disconnect() = socket.disconnect()

    override fun send(type: String, payload: Map<String, Any?>): Boolean = socket.sendEnvelope(type, payload)
}
