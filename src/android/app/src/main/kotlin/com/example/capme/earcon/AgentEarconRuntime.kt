package com.example.capme.earcon

import android.content.Context
import android.os.SystemClock

/** One cue handed to the player: when [EarconSink.play] was called, when it returned, and when the track ended. */
data class EarconRecord(
    val messageId: String,
    val cue: EarconCue,
    val startNanos: Long,
    val returnedNanos: Long,
    val endedNanos: Long? = null,
)

/** The last cues the app played, newest last. Read by the instrumented tests (task 34.2); bounded. */
object EarconLog {
    private const val LIMIT = 200
    private val records = ArrayList<EarconRecord>()

    @Synchronized
    fun played(messageId: String, cue: EarconCue, startNanos: Long, returnedNanos: Long) {
        records += EarconRecord(messageId, cue, startNanos, returnedNanos)
        if (records.size > LIMIT) records.removeAt(0)
    }

    @Synchronized
    fun ended(messageId: String, nanos: Long) {
        val i = records.indexOfLast { it.messageId == messageId && it.endedNanos == null }
        if (i >= 0) records[i] = records[i].copy(endedNanos = nanos)
    }

    @Synchronized
    fun snapshot(): List<EarconRecord> = records.toList()

    @Synchronized
    fun clear() = records.clear()
}

/** Writes each cue the engine lets through to [EarconLog], with the time [inner] took. */
class RecordingSink(private val inner: EarconSink) : EarconSink {
    override fun play(messageId: String, cue: EarconCue) {
        val start = SystemClock.elapsedRealtimeNanos()
        inner.play(messageId, cue)
        EarconLog.played(messageId, cue, start, SystemClock.elapsedRealtimeNanos())
    }

    override fun stop(messageId: String) = inner.stop(messageId)
}

/**
 * The Earcon_Engine of the phone for agent cues (Req 15.6): gate and dedupe ([EarconEngine]), the
 * AudioTrack player ([AndroidEarconPlayer]) and the cue log. Create once per Activity, [release] on dispose.
 */
class AgentEarconRuntime(context: Context) {
    private val engine: EarconEngine
    private val player: AndroidEarconPlayer

    init {
        var created: EarconEngine? = null
        player = AndroidEarconPlayer(context, onEnded = { id ->
            EarconLog.ended(id, SystemClock.elapsedRealtimeNanos())
            created?.markEnded(id)
        })
        engine = EarconEngine(RecordingSink(player), AndroidEarconGate(context, EarconSettings()))
        created = engine
    }

    fun onCue(cue: AgentCue) = engine.onCue(cue.key, cue.cue)

    fun release() = player.release()
}
