package com.example.capme.call

import android.content.Context
import android.hardware.Sensor
import android.hardware.SensorEvent
import android.hardware.SensorEventListener
import android.hardware.SensorManager
import com.example.capme.affect.AffectEstimator
import com.example.capme.mode.ActivityRecognitionSource
import com.example.capme.mode.ActivityState
import com.example.capme.mode.AndroidHeadphoneStateSource
import com.example.capme.mode.AndroidScreenStateSource
import com.example.capme.mode.HeadphoneStateSource
import com.example.capme.mode.ModeDetector
import com.example.capme.mode.ModeScheduler
import com.example.capme.mode.PlayServicesActivityRecognitionSource
import com.example.capme.mode.ScreenStateSource
import com.example.capme.mode.SingleThreadModeScheduler
import com.example.capme.mode.WireModeStateSender
import com.example.capme.wire.MemoryWireStore
import com.example.capme.wire.VoiceBridgeWireLink
import com.example.capme.wire.WireLink
import com.example.capme.wire.WireSession
import com.example.capme.wire.WireStore
import com.example.data.model.Envelope
import com.example.data.remote.VoiceBridgeWebSocket
import com.example.voice.BridgeRtcClient
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.launch

/** Voice side of a call: `BridgeRtcClient.join` against the backend `/api/offer` routes (Req 4.5). */
interface VoiceJoiner {
    suspend fun join(baseUrl: String, token: String): Boolean
    fun leave()
}

class BridgeRtcVoiceJoiner(private val client: BridgeRtcClient) : VoiceJoiner {
    override suspend fun join(baseUrl: String, token: String): Boolean = client.join(baseUrl, token)
    override fun leave() = client.leave()
}

/** Wire socket connect/disconnect, behind an interface so tests need no network. */
interface WireConnector {
    fun connect(baseUrl: String, token: String)
    fun disconnect()
}

class VoiceBridgeWireConnector(private val socket: VoiceBridgeWebSocket) : WireConnector {
    override fun connect(baseUrl: String, token: String) = socket.connect(baseUrl, token, "android", "CAPME")
    override fun disconnect() = socket.disconnect()
}

/**
 * Forwards activity changes to the [AffectEstimator] as well as to the [ModeDetector] (Req 16).
 * Raw telemetry stays inside the estimator (Req 16.4).
 */
class AffectActivitySource(
    private val inner: ActivityRecognitionSource,
    private val estimator: AffectEstimator,
) : ActivityRecognitionSource {
    override val current: ActivityState get() = inner.current
    override fun setListener(listener: (ActivityState) -> Unit) = inner.setListener {
        estimator.setActivity(it)
        listener(it)
    }
    override fun start() {
        estimator.setActivity(inner.current)
        inner.start()
    }
    override fun stop() = inner.stop()
}

/**
 * Starts and stops the CAPME pieces together with the call (task 25.7):
 * voice join, [WireSession], [ModeDetector] and [AffectEstimator]. The Mode_Detector sends its
 * `mode.state` through the WireSession once the wire link connects (Req 5.13).
 */
class CapmeCallSession(
    private val voice: VoiceJoiner,
    private val wireConnector: WireConnector,
    private val wire: WireSession,
    private val detector: ModeDetector,
    val affect: AffectEstimator,
    private val connected: Flow<Boolean>,
    private val sensors: AccelFeed? = null,
) {
    /** Starts accelerometer sampling into the estimator. */
    fun interface AccelFeed {
        fun start(sink: (tMs: Long, x: Double, y: Double, z: Double) -> Unit): Cancel
        fun interface Cancel { fun cancel() }
    }

    private var feed: AccelFeed.Cancel? = null
    var active = false
        private set

    /** Start everything. Returns the result of the voice join; on failure nothing stays running. */
    suspend fun start(scope: CoroutineScope, baseUrl: String, token: String): Boolean {
        if (active) return true
        active = true
        wire.start(scope)
        feed = sensors?.start { t, x, y, z -> affect.addAccelSample(t, x, y, z) }
        wireConnector.connect(baseUrl, token)
        scope.launch {
            connected.first { it }
            detector.onConnect()
        }
        val ok = voice.join(baseUrl, token)
        if (!ok) stop()
        return ok
    }

    /** Stop everything started by [start]. */
    fun stop() {
        if (!active) return
        active = false
        feed?.cancel(); feed = null
        detector.stop()
        voice.leave()
        wireConnector.disconnect()
    }

    companion object {
        /** Real-object wiring for the Android_App. [onEnvelope] receives validated envelopes. */
        fun create(
            context: Context,
            scope: CoroutineScope,
            onEnvelope: suspend (Envelope) -> Unit,
            store: WireStore = MemoryWireStore(),
            now: () -> Long = { System.currentTimeMillis() },
        ): CapmeCallSession {
            val socket = VoiceBridgeWebSocket(scope, autoAck = false)
            val link = VoiceBridgeWireLink(socket)
            return assemble(
                voice = BridgeRtcVoiceJoiner(BridgeRtcClient(context, scope)),
                connector = VoiceBridgeWireConnector(socket),
                link = link,
                store = store,
                onEnvelope = onEnvelope,
                screen = AndroidScreenStateSource(context),
                headphones = AndroidHeadphoneStateSource(context),
                activity = PlayServicesActivityRecognitionSource(context),
                scheduler = SingleThreadModeScheduler(),
                scope = scope,
                now = now,
                sensors = SensorAccelFeed(context),
            )
        }

        fun assemble(
            voice: VoiceJoiner,
            connector: WireConnector,
            link: WireLink,
            store: WireStore,
            onEnvelope: suspend (Envelope) -> Unit,
            screen: ScreenStateSource,
            headphones: HeadphoneStateSource,
            activity: ActivityRecognitionSource,
            scheduler: ModeScheduler,
            scope: CoroutineScope,
            now: () -> Long,
            sensors: AccelFeed? = null,
        ): CapmeCallSession {
            val estimator = AffectEstimator(now())
            val wire = WireSession(link, store, onEnvelope, now = now)
            val detector = ModeDetector(
                screen = screen,
                headphones = headphones,
                activity = AffectActivitySource(activity, estimator),
                scheduler = scheduler,
                send = WireModeStateSender(wire, scope),
                now = now,
                affect = { estimator.estimate(now())?.toPayload() },
            )
            return CapmeCallSession(voice, connector, wire, detector, estimator, link.connected, sensors)
        }
    }
}

/** `TYPE_LINEAR_ACCELERATION` samples for the estimator. */
class SensorAccelFeed(context: Context) : CapmeCallSession.AccelFeed {
    private val manager = context.getSystemService(Context.SENSOR_SERVICE) as SensorManager

    override fun start(sink: (Long, Double, Double, Double) -> Unit): CapmeCallSession.AccelFeed.Cancel {
        val sensor = manager.getDefaultSensor(Sensor.TYPE_LINEAR_ACCELERATION)
            ?: return CapmeCallSession.AccelFeed.Cancel { }
        val l = object : SensorEventListener {
            override fun onSensorChanged(e: SensorEvent) {
                sink(System.currentTimeMillis(), e.values[0].toDouble(), e.values[1].toDouble(), e.values[2].toDouble())
            }
            override fun onAccuracyChanged(s: Sensor?, accuracy: Int) {}
        }
        manager.registerListener(l, sensor, SensorManager.SENSOR_DELAY_GAME)
        return CapmeCallSession.AccelFeed.Cancel { manager.unregisterListener(l) }
    }
}
