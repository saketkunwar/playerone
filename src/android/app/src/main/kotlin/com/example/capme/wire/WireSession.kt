package com.example.capme.wire

import com.example.data.model.Envelope
import com.example.data.remote.ConnectionStatus
import com.example.data.remote.VoiceBridgeWebSocket
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import java.util.UUID

/** What the WireSession needs from the socket layer. */
interface WireLink {
    /** Every received text frame before parsing. */
    val incomingRaw: Flow<String>

    /** Emits true while the socket is open. */
    val connected: Flow<Boolean>

    /** Send without queueing; false when not sent. */
    fun send(envelope: Envelope): Boolean
}

class VoiceBridgeWireLink(private val socket: VoiceBridgeWebSocket) : WireLink {
    override val incomingRaw: Flow<String> get() = socket.incomingRaw
    override val connected: Flow<Boolean> get() = socket.connectionStatus.map { it == ConnectionStatus.CONNECTED }
    override fun send(envelope: Envelope): Boolean = socket.send(envelope)
}

/**
 * CAPME Wire_Protocol session over [WireLink] (design D-9; Req 3.4 to 3.12).
 *
 * The socket must be created with `autoAck = false`: this class acks after envelope validation.
 */
class WireSession(
    private val link: WireLink,
    private val store: WireStore,
    /** Called once for each new, valid, known-type envelope. */
    private val onEnvelope: suspend (Envelope) -> Unit,
    private val newId: () -> String = { UUID.randomUUID().toString() },
    private val now: () -> Long = { System.currentTimeMillis() },
) {
    /** Serializes sends, replay and inbound handling so order is preserved. */
    private val lock = Mutex()
    private var connected = false

    /** Start collecting from the link. */
    fun start(scope: CoroutineScope) {
        scope.launch { link.connected.collect { onConnectionChange(it) } }
        scope.launch { link.incomingRaw.collect { onRaw(it) } }
    }

    /** Journal [payload] as a new envelope, then send it if connected (Req 3.5). */
    suspend fun send(type: String, payload: Map<String, Any?>): Envelope {
        val env = Envelope(WireProtocol.VERSION, newId(), type, now(), payload)
        lock.withLock {
            store.append(env)
            if (connected) link.send(env)
        }
        return env
    }

    /** Connection state change. On connect, replay the journal in send order first (Req 3.7). */
    suspend fun onConnectionChange(isConnected: Boolean) {
        lock.withLock {
            connected = isConnected
            if (isConnected) {
                for (env in store.list()) {
                    if (!link.send(env)) break
                }
            }
        }
    }

    /** Handle one received text frame. */
    suspend fun onRaw(text: String) {
        // Req 3.12: not a valid envelope -> discard, no ack.
        val env = WireProtocol.parseEnvelope(text) ?: return
        lock.withLock {
            if (env.type == "ack") {
                // Acks are never acked or journaled (Req 3.4, 3.5).
                val id = env.payload["id"]
                if (WireProtocol.isUuid4(id)) store.remove(id as String)
                return
            }
            // Ack every non-ack envelope with a v4 id, rejected ones and duplicates included (Req 3.4, 3.8).
            sendAck(env.id)
            if (store.hasProcessed(env.id)) return
            if (env.v != WireProtocol.VERSION) return // Req 3.10
            if (env.type !in WireProtocol.KNOWN_TYPES) {
                store.markProcessed(env.id) // Req 3.9: acknowledge and ignore
                return
            }
            if (!WireProtocol.payloadValid(env.type, env.payload)) return // Req 3.11
            store.markProcessed(env.id)
        }
        onEnvelope(env)
    }

    private fun sendAck(id: String) {
        // Not journaled (Req 3.5); a lost ack is repaired by the sender's replay and our dedupe.
        link.send(Envelope(WireProtocol.VERSION, newId(), "ack", now(), mapOf("id" to id)))
    }
}
