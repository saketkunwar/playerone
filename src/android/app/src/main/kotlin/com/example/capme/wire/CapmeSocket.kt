package com.example.capme.wire

import android.content.Context
import android.util.Log
import com.example.data.model.Envelope
import com.example.data.remote.ConnectionStatus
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
import java.net.URLEncoder
import java.util.UUID
import java.util.concurrent.TimeUnit

/**
 * The URL of the CAPME backend `/ws` endpoint. The backend requires `client_id` (a UUID) and
 * `client_type`; it does not take the vendored `device` and `name` parameters.
 */
fun capmeWsUrl(baseUrl: String, clientId: String): String {
    val clean = baseUrl.trim().removeSuffix("/")
    val wsBase = when {
        clean.startsWith("https://") -> "wss://" + clean.substring(8)
        clean.startsWith("http://") -> "ws://" + clean.substring(7)
        clean.startsWith("wss://") || clean.startsWith("ws://") -> clean
        else -> "wss://$clean"
    }
    return "$wsBase/ws?client_id=${URLEncoder.encode(clientId, "UTF-8")}&client_type=android"
}

private val envelopeAdapter = Moshi.Builder().addLast(KotlinJsonAdapterFactory()).build()
    .adapter(Envelope::class.java)
    // The backend needs null payload fields present (for example `mode` on agent.control); Moshi omits them by default.
    .serializeNulls()

/** The JSON text sent for [envelope]; null payload values are written, not dropped. */
fun capmeEnvelopeJson(envelope: Envelope): String = envelopeAdapter.toJson(envelope)

/** A stable per-install client id, kept in app-private preferences. */
object ClientId {
    private const val FILE = "capme_client"
    private const val KEY = "client_id"

    fun get(context: Context): String {
        val prefs = context.applicationContext.getSharedPreferences(FILE, Context.MODE_PRIVATE)
        prefs.getString(KEY, null)?.let { return it }
        val fresh = UUID.randomUUID().toString()
        prefs.edit().putString(KEY, fresh).commit()
        return fresh
    }
}

/**
 * OkHttp WebSocket to the CAPME backend, with the bearer token in the `Authorization` header.
 * Reconnects with backoff. With [autoAck] true it acks every received envelope except acks
 * (Req 3.4); the WireSession passes false and acks itself after validation.
 */
class CapmeSocket(
    private val scope: CoroutineScope,
    private val clientId: String,
    private val autoAck: Boolean = true,
) {
    private val tag = "CapmeSocket"
    private val http = OkHttpClient.Builder()
        .readTimeout(0, TimeUnit.MILLISECONDS)
        .pingInterval(15, TimeUnit.SECONDS)
        .build()

    @Volatile private var webSocket: WebSocket? = null
    @Volatile private var running = false
    private var reconnectJob: Job? = null
    private var backoffMs = 1000L
    private var baseUrl = ""
    private var token = ""
    private val outbox = ArrayDeque<String>()

    private val _status = MutableStateFlow(ConnectionStatus.DISCONNECTED)
    val connectionStatus: StateFlow<ConnectionStatus> = _status.asStateFlow()

    private val _failure = MutableStateFlow<String?>(null)
    /** Why the last attempt failed, or null while connecting or connected. */
    val failure: StateFlow<String?> = _failure.asStateFlow()

    private val _incomingRaw = MutableSharedFlow<String>(extraBufferCapacity = 256)
    val incomingRaw: SharedFlow<String> = _incomingRaw.asSharedFlow()

    fun connect(baseUrl: String, token: String) {
        if (running && baseUrl == this.baseUrl && token == this.token) return
        this.baseUrl = baseUrl
        this.token = token
        running = true
        reconnectJob?.cancel()
        backoffMs = 1000L
        open()
    }

    fun disconnect() {
        running = false
        reconnectJob?.cancel()
        webSocket?.close(1000, "Normal Closure")
        webSocket = null
        _status.value = ConnectionStatus.DISCONNECTED
    }

    private fun open() {
        if (!running) return
        _status.value = if (backoffMs > 1000L) ConnectionStatus.RECONNECTING else ConnectionStatus.CONNECTING
        val request = Request.Builder()
            .url(capmeWsUrl(baseUrl, clientId).replaceFirst("wss://", "https://").replaceFirst("ws://", "http://"))
            .addHeader("Authorization", "Bearer $token")
            .build()
        val previous = webSocket
        webSocket = http.newWebSocket(request, object : WebSocketListener() {
            override fun onOpen(webSocket: WebSocket, response: Response) {
                backoffMs = 1000L
                _failure.value = null
                _status.value = ConnectionStatus.CONNECTED
                flush(webSocket)
            }

            override fun onMessage(webSocket: WebSocket, text: String) {
                _incomingRaw.tryEmit(text)
                if (autoAck) ackIfNeeded(text)
            }

            override fun onClosing(webSocket: WebSocket, code: Int, reason: String) {
                webSocket.close(code, reason)
            }

            override fun onClosed(webSocket: WebSocket, code: Int, reason: String) {
                _status.value = ConnectionStatus.DISCONNECTED
                _failure.value = "closed ($code)"
                scheduleReconnect()
            }

            override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
                Log.w(tag, "socket failure: ${t.message}")
                _status.value = ConnectionStatus.DISCONNECTED
                _failure.value = if (response != null) "HTTP ${response.code}" else (t.message ?: t.javaClass.simpleName)
                scheduleReconnect()
            }
        })
        if (previous != null && previous !== webSocket) runCatching { previous.cancel() }
    }

    private fun scheduleReconnect() {
        if (!running) return
        reconnectJob?.cancel()
        reconnectJob = scope.launch(Dispatchers.IO) {
            delay(backoffMs)
            backoffMs = (backoffMs * 2).coerceAtMost(30_000L)
            open()
        }
    }

    private fun ackIfNeeded(text: String) {
        val env = try { envelopeAdapter.fromJson(text) } catch (_: Exception) { null } ?: return
        if (env.type != "ack") sendEnvelope("ack", mapOf("id" to env.id))
    }

    @Synchronized
    private fun flush(ws: WebSocket) {
        while (outbox.isNotEmpty()) {
            if (ws.send(outbox.first())) outbox.removeFirst() else break
        }
    }

    /** Sends a new envelope; queues it (up to 200) when the socket is not open. */
    fun sendEnvelope(type: String, payload: Map<String, Any?>): Boolean {
        val envelope = Envelope(1, UUID.randomUUID().toString(), type, System.currentTimeMillis(), payload)
        val json = capmeEnvelopeJson(envelope)
        val sent = webSocket?.send(json) ?: false
        if (!sent) synchronized(this) {
            if (outbox.size >= 200) outbox.removeFirst()
            outbox.addLast(json)
        }
        return sent
    }

    /** Sends [envelope] with the caller's id; no queueing (the caller journals and replays, Req 3.5). */
    fun send(envelope: Envelope): Boolean = webSocket?.send(capmeEnvelopeJson(envelope)) ?: false
}
