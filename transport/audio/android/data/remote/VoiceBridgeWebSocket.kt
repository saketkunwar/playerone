package com.example.data.remote

import android.util.Log
import com.example.data.model.AckPayload
import com.example.data.model.Envelope
import com.squareup.moshi.Moshi
import com.squareup.moshi.kotlin.reflect.KotlinJsonAdapterFactory
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharedFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asSharedFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import java.util.UUID
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean

enum class ConnectionStatus {
    DISCONNECTED,
    CONNECTING,
    CONNECTED,
    RECONNECTING
}

class VoiceBridgeWebSocket(
    private val scope: CoroutineScope,
    /** When false the caller acks (CAPME WireSession acks after validation, Req 3.4, 3.12). */
    private val autoAck: Boolean = true
) {
    private val tag = "VoiceBridgeWS"

    private val moshi = Moshi.Builder()
        .addLast(KotlinJsonAdapterFactory())
        .build()
    private val envelopeAdapter = moshi.adapter(Envelope::class.java)

    private val okHttpClient = OkHttpClient.Builder()
        .readTimeout(0, TimeUnit.MILLISECONDS) // Keep alive
        .pingInterval(15, TimeUnit.SECONDS)
        .build()

    private var webSocket: WebSocket? = null
    private val isRunning = AtomicBoolean(false)
    private val connecting = AtomicBoolean(false)
    private var reconnectJob: Job? = null
    private var backoffMs = 1000L
    private val maxBackoffMs = 30000L

    /** Outgoing envelopes that could not be sent yet; flushed (in order) once connected. */
    private val outbox = ArrayDeque<String>()
    private val maxOutbox = 200

    private var currentBaseUrl: String = ""
    private var currentToken: String = ""
    private var currentDevice: String = "android"
    private var currentName: String = ""

    private val _connectionStatus = MutableStateFlow(ConnectionStatus.DISCONNECTED)
    val connectionStatus: StateFlow<ConnectionStatus> = _connectionStatus.asStateFlow()

    private val _incomingMessages = MutableSharedFlow<Envelope>(extraBufferCapacity = 64)
    val incomingMessages: SharedFlow<Envelope> = _incomingMessages.asSharedFlow()

    private val _incomingRaw = MutableSharedFlow<String>(extraBufferCapacity = 256)
    /** Every received text frame, before Moshi parsing (Req 3.12). */
    val incomingRaw: SharedFlow<String> = _incomingRaw.asSharedFlow()

    fun connect(baseUrl: String, token: String, device: String = "", name: String = "") {
        val newDevice = device.ifBlank { "android" }
        // The preferences flow re-emits often; ignore repeats so we don't tear down a healthy socket.
        val unchanged = isRunning.get() && baseUrl == currentBaseUrl && token == currentToken &&
            newDevice == currentDevice && name == currentName
        currentBaseUrl = baseUrl
        currentToken = token
        currentDevice = newDevice
        currentName = name
        if (unchanged) return
        isRunning.set(true)
        reconnectJob?.cancel()
        backoffMs = 1000L
        establishConnection()
    }

    fun disconnect() {
        isRunning.set(false)
        reconnectJob?.cancel()
        connecting.set(false)
        webSocket?.close(1000, "Normal Closure")
        webSocket = null
        _connectionStatus.value = ConnectionStatus.DISCONNECTED
    }

    private fun establishConnection() {
        if (!isRunning.get()) return
        if (!connecting.compareAndSet(false, true)) return

        val wsUrl = convertToWsUrl(currentBaseUrl)
        Log.d(tag, "Connecting to WebSocket: $wsUrl")
        _connectionStatus.value = if (backoffMs > 1000L) ConnectionStatus.RECONNECTING else ConnectionStatus.CONNECTING

        val request = Request.Builder()
            .url(wsUrl)
            .addHeader("Authorization", "Bearer $currentToken")
            .build()

        val previous = webSocket
        webSocket = okHttpClient.newWebSocket(request, object : WebSocketListener() {
            override fun onOpen(webSocket: WebSocket, response: Response) {
                Log.i(tag, "WebSocket connected successfully!")
                connecting.set(false)
                _connectionStatus.value = ConnectionStatus.CONNECTED
                backoffMs = 1000L
                flushOutbox(webSocket)
            }

            override fun onMessage(webSocket: WebSocket, text: String) {
                handleIncomingRaw(text)
            }

            override fun onClosing(webSocket: WebSocket, code: Int, reason: String) {
                Log.w(tag, "WebSocket closing code=$code reason=$reason")
                webSocket.close(code, reason)
            }

            override fun onClosed(webSocket: WebSocket, code: Int, reason: String) {
                Log.w(tag, "WebSocket closed code=$code reason=$reason")
                connecting.set(false)
                _connectionStatus.value = ConnectionStatus.DISCONNECTED
                scheduleReconnect()
            }

            override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
                Log.e(tag, "WebSocket failure: ${t.message}", t)
                connecting.set(false)
                _connectionStatus.value = ConnectionStatus.DISCONNECTED
                scheduleReconnect()
            }
        })
        if (previous != null && previous !== webSocket) {
            runCatching { previous.cancel() }
        }
    }

    @Synchronized
    private fun flushOutbox(ws: WebSocket) {
        if (outbox.isEmpty()) return
        Log.i(tag, "Flushing ${outbox.size} queued message(s)")
        while (outbox.isNotEmpty()) {
            val json = outbox.first()
            if (ws.send(json)) outbox.removeFirst() else break
        }
    }

    private fun handleIncomingRaw(text: String) {
        _incomingRaw.tryEmit(text)
        try {
            val envelope = envelopeAdapter.fromJson(text)
            if (envelope != null) {
                // Send immediate ACK for received envelope as required by contract.
                // Never ack an ack (Req 3.4).
                if (autoAck && envelope.type != "ack") sendAck(envelope.id)
                scope.launch {
                    _incomingMessages.emit(envelope)
                }
            }
        } catch (e: Exception) {
            Log.e(tag, "Error parsing incoming envelope: $text", e)
        }
    }

    private fun scheduleReconnect() {
        if (!isRunning.get()) return
        reconnectJob?.cancel()
        reconnectJob = scope.launch(Dispatchers.IO) {
            Log.d(tag, "Reconnecting in ${backoffMs}ms...")
            _connectionStatus.value = ConnectionStatus.RECONNECTING
            delay(backoffMs)
            backoffMs = (backoffMs * 2).coerceAtMost(maxBackoffMs)
            establishConnection()
        }
    }

    fun sendEnvelope(type: String, payload: Map<String, Any?>): Boolean {
        val envelope = Envelope(
            v = 1,
            id = UUID.randomUUID().toString(),
            type = type,
            ts = System.currentTimeMillis(),
            payload = payload
        )
        return try {
            val json = envelopeAdapter.toJson(envelope)
            val sent = webSocket?.send(json) ?: false
            if (!sent) enqueue(json)
            sent
        } catch (e: Exception) {
            Log.e(tag, "Error encoding envelope: $type", e)
            false
        }
    }

    /**
     * Sends [envelope] with the caller's `id`. Unlike [sendEnvelope] it does not queue on
     * failure: the caller journals and replays (Req 3.5).
     */
    fun send(envelope: Envelope): Boolean {
        return try {
            webSocket?.send(envelopeAdapter.toJson(envelope)) ?: false
        } catch (e: Exception) {
            Log.e(tag, "Error encoding envelope: ${envelope.type}", e)
            false
        }
    }

    @Synchronized
    private fun enqueue(json: String) {
        if (outbox.size >= maxOutbox) outbox.removeFirst()
        outbox.addLast(json)
        Log.w(tag, "WS not connected; queued message (outbox=${outbox.size})")
    }

    fun sendAck(idToAck: String) {
        val payload = mapOf("id" to idToAck)
        sendEnvelope(type = "ack", payload = payload)
    }

    fun sendTextInput(text: String, attachmentIds: List<String> = emptyList(), clientMessageId: String? = null): Boolean {
        val payload = mutableMapOf<String, Any?>("text" to text)
        if (attachmentIds.isNotEmpty()) payload["attachment_ids"] = attachmentIds
        if (clientMessageId != null) payload["client_message_id"] = clientMessageId
        return sendEnvelope(type = "text.input", payload = payload)
    }

    fun sendDecisionAnswer(decisionId: String, optionId: String?, freeText: String?): Boolean {
        val payload = mutableMapOf<String, Any?>("decision_id" to decisionId)
        if (optionId != null) payload["option_id"] = optionId
        if (!freeText.isNullOrBlank()) payload["free_text"] = freeText
        return sendEnvelope(type = "decision.answer", payload = payload)
    }

    fun sendApprovalAnswer(approvalId: String, approved: Boolean): Boolean {
        val payload = mapOf<String, Any?>("approval_id" to approvalId, "approved" to approved)
        return sendEnvelope(type = "approval.answer", payload = payload)
    }

    fun sendControl(action: String, taskId: String?): Boolean {
        val payload = mutableMapOf<String, Any?>("action" to action)
        if (taskId != null) payload["task_id"] = taskId
        return sendEnvelope(type = "control", payload = payload)
    }

    fun sendDeviceState(inCall: Boolean, pushToTalk: Boolean, doNotDisturb: Boolean): Boolean {
        val payload = mapOf<String, Any?>(
            "in_call" to inCall,
            "push_to_talk" to pushToTalk,
            "do_not_disturb" to doNotDisturb
        )
        return sendEnvelope(type = "device.state", payload = payload)
    }

    private fun convertToWsUrl(baseUrl: String): String {
        val clean = baseUrl.trim().removeSuffix("/")
        val wsBase = when {
            clean.startsWith("https://") -> "wss://" + clean.substring(8)
            clean.startsWith("http://") -> "ws://" + clean.substring(7)
            clean.startsWith("wss://") || clean.startsWith("ws://") -> clean
            else -> "ws://$clean"
        }
        val q = "device=${java.net.URLEncoder.encode(currentDevice, "UTF-8")}" +
            "&name=${java.net.URLEncoder.encode(currentName.ifBlank { currentDevice }, "UTF-8")}"
        return "$wsBase/ws?$q"
    }
}
