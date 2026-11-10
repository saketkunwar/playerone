package com.example.capme.affect

import com.example.capme.mode.ActivityState
import kotlin.math.max
import kotlin.math.min
import kotlin.math.pow
import kotlin.math.sqrt

/** Phone part of the AffectEstimate (Req 16.1). All components and [confidence] are in [0, 1]. */
data class AffectEstimate(
    val arousalPhys: Double,
    val frustrationUi: Double,
    val urgencyTask: Double,
    val fatigueCog: Double,
    val confidence: Double,
    val updatedAt: Long,
) {
    /**
     * Wire form for `mode.state.affect`. Only the six Property 33 keys; no raw sample, latency,
     * count or session length (Req 16.4).
     */
    fun toPayload(): Map<String, Any?> = mapOf(
        "arousal_phys" to arousalPhys,
        "frustration_ui" to frustrationUi,
        "urgency_task" to urgencyTask,
        "fatigue_cog" to fatigueCog,
        "confidence" to confidence,
        "updated_at" to updatedAt,
    )
}

fun sat(x: Double): Double = min(1.0, max(0.0, x))

/** Req 16.14: w_skip = max(0, 1 - arousal^1.5); 1 when there is no latest affect. */
fun skipWeight(arousalPhys: Double?): Double =
    if (arousalPhys == null) 1.0 else max(0.0, 1.0 - arousalPhys.pow(1.5))

/**
 * Deterministic on-device affect estimator (design component 15). No classifier, no network.
 * Raw telemetry (accelerometer samples, latencies, counts) is held in memory here and never leaves
 * this class except through [AffectEstimate.toPayload]. Thread-safe.
 */
class AffectEstimator(private val sessionStartMs: Long) {
    companion object {
        const val WINDOW_MS = 10_000L
        const val EXPECTED_SAMPLES = 500
        const val COVERAGE_MIN = 0.8
        const val COUNT_WINDOW_MS = 120_000L
        const val TURN_WINDOW_MS = 60_000L
        const val RETRY_GAP_MS = 15_000L
        const val CONFIDENCE_FLOOR = 0.40
        const val DEFAULT_L_BASE_S = 1.5
        const val SIGMA_SCALE = 4.0

        fun activityPrior(a: ActivityState): Double = when (a) {
            ActivityState.STILL -> 0.0
            ActivityState.IN_VEHICLE -> 0.15
            ActivityState.WALKING -> 0.35
            ActivityState.ON_BICYCLE -> 0.60
            ActivityState.RUNNING -> 0.85
            ActivityState.UNKNOWN -> 0.0
        }

        internal fun median(v: List<Double>): Double {
            val s = v.sorted()
            val n = s.size
            return if (n % 2 == 1) s[n / 2] else (s[n / 2 - 1] + s[n / 2]) / 2.0
        }
    }

    private val lock = Any()
    private val times = ArrayDeque<Long>()
    private val mags = ArrayDeque<Double>()
    private var activity = ActivityState.UNKNOWN

    private val latenciesS = ArrayList<Double>() // seconds, in order
    private var speechEndedAt: Long? = null
    private var cspReadyAt: Long? = null
    private var speaking = false // between SPEECH_STARTED and SPEECH_ENDED

    private val retryTimes = ArrayDeque<Long>()
    private val bargeInTimes = ArrayDeque<Long>()
    private val turnTimes = ArrayDeque<Long>()
    private var turnsInSession = 0
    private var lastTextInputAt: Long? = null
    private var cspReadySinceLastText = false

    /** One `TYPE_LINEAR_ACCELERATION` sample; stored as m = |a|. */
    fun addAccelSample(tMs: Long, x: Double, y: Double, z: Double) = synchronized(lock) {
        times.addLast(tMs)
        mags.addLast(sqrt(x * x + y * y + z * z))
        while (times.isNotEmpty() && tMs - times.first() >= WINDOW_MS) {
            times.removeFirst(); mags.removeFirst()
        }
    }

    fun setActivity(a: ActivityState) = synchronized(lock) { activity = a }

    /** `notice(SPEECH_STARTED)` received. */
    fun onSpeechStarted() = synchronized(lock) { speaking = true }

    /** `notice(SPEECH_ENDED)` received. */
    fun onSpeechEnded(nowMs: Long) = synchronized(lock) {
        speaking = false
        speechEndedAt = nowMs
    }

    /** `notice(USER_TURN_STARTED)` received. */
    fun onUserTurnStarted(nowMs: Long) = synchronized(lock) {
        if (speaking) bargeInTimes.addLast(nowMs)
        speechEndedAt?.let { latenciesS.add((nowMs - it) / 1000.0) }
        speechEndedAt = null
        recordTurn(nowMs)
    }

    /** `notice(CLARIFICATION)` received. */
    fun onClarification(nowMs: Long) = synchronized(lock) { retryTimes.addLast(nowMs) }

    /** `csp.ready` received. */
    fun onCspReady(nowMs: Long) = synchronized(lock) {
        cspReadyAt = nowMs
        cspReadySinceLastText = true
    }

    /** `text.input` sent. */
    fun onTextInputSent(nowMs: Long) = synchronized(lock) {
        cspReadyAt?.let { latenciesS.add((nowMs - it) / 1000.0) }
        cspReadyAt = null
        val prev = lastTextInputAt
        if (prev != null && nowMs - prev <= RETRY_GAP_MS && !cspReadySinceLastText) retryTimes.addLast(nowMs)
        lastTextInputAt = nowMs
        cspReadySinceLastText = false
        recordTurn(nowMs)
    }

    private fun recordTurn(nowMs: Long) {
        turnsInSession++
        turnTimes.addLast(nowMs)
    }

    /** Estimate regardless of confidence. */
    fun compute(nowMs: Long): AffectEstimate = synchronized(lock) {
        prune(nowMs)
        val sigma = stddev(nowMs)
        val aMotion = sat(sigma / SIGMA_SCALE)
        val arousal = if (activity == ActivityState.UNKNOWN) aMotion
        else 0.6 * aMotion + 0.4 * activityPrior(activity)

        val tMin = max(0.0, (nowMs - sessionStartMs) / 60_000.0)
        val latTerm = if (latenciesS.size < 2) 0.0 else {
            val lMed = median(latenciesS.takeLast(5))
            val lBase = if (latenciesS.size >= 5) median(latenciesS.take(5)) else DEFAULT_L_BASE_S
            sat((lMed - lBase) / 3.0)
        }
        val fatigue = sat(0.5 * sat(tMin / 120.0) + 0.5 * latTerm)

        val frustration = sat(0.2 * retryTimes.size + 0.25 * min(1, bargeInTimes.size))

        val lastLatency = latenciesS.lastOrNull()
        val urgLat = if (lastLatency == null) 0.0 else sat((2.0 - lastLatency) / 1.5)
        val urgency = sat(0.6 * urgLat + 0.4 * sat(turnTimes.size / 6.0))

        val covered = times.size >= COVERAGE_MIN * EXPECTED_SAMPLES
        val confidence = 0.4 * (if (covered) 1.0 else 0.0) +
            0.3 * (if (activity != ActivityState.UNKNOWN) 1.0 else 0.0) +
            0.3 * sat(turnsInSession / 3.0)
        AffectEstimate(sat(arousal), frustration, urgency, fatigue, sat(confidence), nowMs)
    }

    /** Estimate for `mode.state`; null when confidence < 0.40 (Req 16.6). */
    fun estimate(nowMs: Long): AffectEstimate? =
        compute(nowMs).takeIf { it.confidence >= CONFIDENCE_FLOOR }

    private fun stddev(nowMs: Long): Double {
        val idx = times.indices.filter { nowMs - times[it] < WINDOW_MS }
        if (idx.isEmpty()) return 0.0
        val vals = idx.map { mags[it] }
        val mean = vals.sum() / vals.size
        return sqrt(vals.sumOf { (it - mean) * (it - mean) } / vals.size)
    }

    private fun prune(nowMs: Long) {
        while (times.isNotEmpty() && nowMs - times.first() >= WINDOW_MS) {
            times.removeFirst(); mags.removeFirst()
        }
        while (retryTimes.isNotEmpty() && nowMs - retryTimes.first() > COUNT_WINDOW_MS) retryTimes.removeFirst()
        while (bargeInTimes.isNotEmpty() && nowMs - bargeInTimes.first() > COUNT_WINDOW_MS) bargeInTimes.removeFirst()
        while (turnTimes.isNotEmpty() && nowMs - turnTimes.first() > TURN_WINDOW_MS) turnTimes.removeFirst()
    }
}
