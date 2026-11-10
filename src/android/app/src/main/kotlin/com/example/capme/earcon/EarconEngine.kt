package com.example.capme.earcon

/** Earcon gating and deduplication on (message_id, cue) (Req 1.5, 9.10, 9.12, 9.13). Port of desktop/src/earcon/index.ts. */

interface EarconSink {
    fun play(messageId: String, cue: EarconCue)
    fun stop(messageId: String)
}

/** Live gating inputs, read at the moment each cue arrives. */
interface EarconGate {
    val muteToggle: Boolean
    /** Client audio output volume; 0 discards the cue. */
    val outputVolume: Float
    val dndActive: Boolean
    /** Current Cognitive_Mode name, e.g. "MODE_3_DEEP_AUDIT". */
    val mode: String?
    /** Deep Audit Earcons setting; off by default (Req 9.13). */
    val deepAuditEarcons: Boolean
}

/** Mutable gate with the defaults of the desktop settings. */
class EarconSettings(
    @Volatile override var muteToggle: Boolean = false,
    @Volatile override var outputVolume: Float = 1f,
    @Volatile override var dndActive: Boolean = false,
    @Volatile override var mode: String? = null,
    @Volatile override var deepAuditEarcons: Boolean = false,
) : EarconGate

const val MODE_3_DEEP_AUDIT = "MODE_3_DEEP_AUDIT"

class EarconEngine(private val sink: EarconSink, private val gate: EarconGate) {
    private val lastCue = HashMap<String, EarconCue>()
    private val playing = HashSet<String>()

    /** [systemError] true means the CSP carries a system_error, which plays no cue. */
    @Synchronized
    fun onCue(messageId: String, cue: EarconCue, systemError: Boolean = false) {
        if (systemError) return
        if (gate.muteToggle || gate.outputVolume == 0f || gate.dndActive) return
        if (gate.mode == MODE_3_DEEP_AUDIT && !gate.deepAuditEarcons) return
        val prev = lastCue[messageId]
        if (prev == cue) return
        if (prev != null && messageId in playing) sink.stop(messageId)
        sink.play(messageId, cue)
        lastCue[messageId] = cue
        playing.add(messageId)
    }

    /** Call when the cue for [messageId] finishes, so a later cue need not stop it. */
    @Synchronized
    fun markEnded(messageId: String) {
        playing.remove(messageId)
    }
}
