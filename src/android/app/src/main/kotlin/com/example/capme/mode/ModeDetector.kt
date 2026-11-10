package com.example.capme.mode

import com.example.capme.wire.WireSession
import java.util.concurrent.Executors
import java.util.concurrent.ScheduledExecutorService
import java.util.concurrent.TimeUnit
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.launch

/** The only fields of `mode.state.affect` (Property 33, Req 16.4). */
val MODE_STATE_AFFECT_KEYS: List<String> = listOf(
    "arousal_phys", "frustration_ui", "urgency_task", "fatigue_cog", "confidence", "updated_at",
)

/** Req 16.6: below this confidence, `affect` is sent as null. */
const val MODE_STATE_AFFECT_MIN_CONFIDENCE = 0.40

/**
 * Privacy perimeter for `mode.state.affect`: null for a null, low-confidence or incomplete
 * summary; otherwise a copy holding only the six permitted keys, whatever else [affect] carries.
 */
fun sanitizedAffect(affect: Map<String, Any?>?): Map<String, Any?>? {
    if (affect == null) return null
    val confidence = (affect["confidence"] as? Number)?.toDouble() ?: return null
    if (confidence.isNaN() || confidence < MODE_STATE_AFFECT_MIN_CONFIDENCE) return null
    if (MODE_STATE_AFFECT_KEYS.any { !affect.containsKey(it) }) return null
    return MODE_STATE_AFFECT_KEYS.associateWith { affect[it] }
}

/** Outbound `mode.state` payload; keys follow Req 3.3 and Property 33 (no raw sensor values). */
fun modeStatePayload(
    mode: CognitiveMode,
    manualOverride: Boolean,
    activity: ActivityState,
    affect: Map<String, Any?>? = null,
): Map<String, Any?> = mapOf(
    "cognitive_mode" to mode.name,
    "device_class" to "MOBILE_PORTRAIT_TOUCH",
    "manual_override" to manualOverride,
    "affect" to sanitizedAffect(affect),
    "activity_state" to activity.name,
)

/** Sends `mode.state` through the [WireSession] journal (Req 3.5). */
class WireModeStateSender(private val session: WireSession, private val scope: CoroutineScope) :
    (Map<String, Any?>) -> Unit {
    override fun invoke(payload: Map<String, Any?>) {
        scope.launch { session.send("mode.state", payload) }
    }
}

class SingleThreadModeScheduler(
    private val executor: ScheduledExecutorService = Executors.newSingleThreadScheduledExecutor { r ->
        Thread(r, "capme-mode").apply { isDaemon = true }
    },
) : ModeScheduler {
    override fun schedule(delayMs: Long, action: () -> Unit): Cancellable {
        val f = executor.schedule(action, delayMs.coerceAtLeast(0), TimeUnit.MILLISECONDS)
        return Cancellable { f.cancel(false) }
    }
}

/**
 * Android Mode_Detector (design component 5; Req 5.1 to 5.3, 5.5 to 5.13).
 *
 * Automatic changes are spaced [SPACING_MS] apart (Req 5.12). A connect evaluation counts as an
 * automatic change for spacing. Manual selections and the evaluation after clearing the override
 * are exempt (Req 5.3, 5.12). A `mode.state` is sent synchronously with each mode change, so the
 * 500 ms bound (Req 5.11, 5.13) is the sender's latency.
 */
class ModeDetector(
    private val screen: ScreenStateSource,
    private val headphones: HeadphoneStateSource,
    private val activity: ActivityRecognitionSource,
    private val scheduler: ModeScheduler,
    private val send: (Map<String, Any?>) -> Unit,
    private val now: () -> Long = { System.currentTimeMillis() },
    private val affect: () -> Map<String, Any?>? = { null },
) {
    companion object {
        const val SPACING_MS = 10_000L
    }

    private val lock = Any()
    private var mode: CognitiveMode? = null
    private var manualOverride = false
    private var lastAutoChangeAt: Long? = null
    private var interactiveSince = 0L
    private var lastActivity = ActivityState.UNKNOWN
    private var pending: Cancellable? = null
    private var started = false

    val currentMode: CognitiveMode? get() = synchronized(lock) { mode }
    val isManualOverride: Boolean get() = synchronized(lock) { manualOverride }

    /**
     * Client connected (Req 5.11). Keeps a mode from earlier in the same session; otherwise sets
     * manual_override=false, evaluates the rules and defaults to MODE_2_GLANCEABLE.
     */
    fun onConnect() = synchronized(lock) {
        val t = now()
        if (!started) {
            started = true
            interactiveSince = t
            lastActivity = activity.current
            screen.setListener { onScreen(it) }
            headphones.setListener { onHeadphones(it) }
            activity.setListener { onActivity(it) }
            activity.start()
        }
        if (mode == null) {
            manualOverride = false
            mode = rules(t) ?: CognitiveMode.MODE_2_GLANCEABLE
            lastAutoChangeAt = t
        }
        emit()
        reschedule(t)
    }

    fun stop() = synchronized(lock) {
        pending?.cancel(); pending = null
        activity.stop()
        started = false
    }

    /** Manual selection from the UI toggle or voice SET_MODE (Req 5.1, 5.2). */
    fun selectManual(m: CognitiveMode) = synchronized(lock) {
        val changed = mode != m || !manualOverride
        mode = m
        manualOverride = true
        pending?.cancel(); pending = null
        if (changed) emit()
    }

    /** Clear the override and evaluate at once, exempt from spacing (Req 5.3). */
    fun clearManualOverride() = synchronized(lock) {
        val t = now()
        val was = manualOverride
        manualOverride = false
        val target = rules(t)
        var changed = was
        if (target != null && target != mode) {
            mode = target
            lastAutoChangeAt = t
            changed = true
        }
        if (changed) emit()
        reschedule(t)
    }

    private fun onScreen(interactive: Boolean) = synchronized(lock) {
        val t = now()
        if (interactive) interactiveSince = t
        evaluateAuto(t)
    }

    private fun onHeadphones(@Suppress("UNUSED_PARAMETER") connected: Boolean) = synchronized(lock) {
        evaluateAuto(now())
    }

    private fun onActivity(a: ActivityState) = synchronized(lock) {
        val t = now()
        val prev = lastActivity
        lastActivity = a
        val before = mode
        evaluateAuto(t)
        // activity_state is part of mode.state (Req 17.8); send when it changed and no change was sent.
        if (mode == before && prev != a && mode != null) emit()
    }

    private fun rules(t: Long): CognitiveMode? = AndroidModeRules.evaluate(
        ModeInputs(screen.isInteractive, interactiveSince, headphones.isConnected, activity.current),
        t,
    )

    private fun evaluateAuto(t: Long) {
        if (mode == null || manualOverride) return
        val target = rules(t)
        if (target != null && target != mode) {
            val last = lastAutoChangeAt
            if (last == null || t - last >= SPACING_MS) {
                mode = target
                lastAutoChangeAt = t
                emit()
            }
        }
        reschedule(t)
    }

    /** Wake at the end of the spacing interval and at interactiveSince + 20 s (design: R7 timer). */
    private fun reschedule(t: Long) {
        pending?.cancel(); pending = null
        if (mode == null || manualOverride) return
        var wakeAt: Long? = null
        val target = rules(t)
        val last = lastAutoChangeAt
        if (target != null && target != mode && last != null && t - last < SPACING_MS) {
            wakeAt = last + SPACING_MS
        }
        if (screen.isInteractive) {
            val settle = interactiveSince + AndroidModeRules.SETTLE_MS
            if (t < settle) wakeAt = minOf(wakeAt ?: settle, settle)
        }
        val at = wakeAt ?: return
        pending = scheduler.schedule(at - t) { synchronized(lock) { evaluateAuto(now()) } }
    }

    private fun emit() {
        val m = mode ?: return
        send(modeStatePayload(m, manualOverride, lastActivity, affect()))
    }
}
