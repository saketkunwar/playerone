package com.example.capme.mode

/** Cognitive modes carried by `mode.state` (Req 5). */
enum class CognitiveMode { MODE_1_KINETIC, MODE_2_GLANCEABLE, MODE_3_DEEP_AUDIT }

/** Android activity-recognition state. UNKNOWN covers denied permission and no transition yet (Req 5.8). */
enum class ActivityState {
    STILL, WALKING, RUNNING, ON_BICYCLE, IN_VEHICLE, UNKNOWN;

    val isMoving: Boolean
        get() = this == WALKING || this == RUNNING || this == ON_BICYCLE || this == IN_VEHICLE
}

/** Inputs to the Android rules. [interactiveSinceMs] is meaningful only while [interactive]. */
data class ModeInputs(
    val interactive: Boolean,
    val interactiveSinceMs: Long,
    val headphones: Boolean,
    val activity: ActivityState,
)

/** Rules R5 to R7 (Req 5.5 to 5.7). The rules are mutually exclusive. */
object AndroidModeRules {
    const val SETTLE_MS = 20_000L

    /** Returns the target mode, or null when no rule applies (Req 5.9: the caller retains the mode). */
    fun evaluate(i: ModeInputs, nowMs: Long): CognitiveMode? {
        if (i.interactive) {
            val settled = nowMs - i.interactiveSinceMs >= SETTLE_MS
            if (i.activity.isMoving || !settled) return CognitiveMode.MODE_2_GLANCEABLE // R5
            if (i.activity == ActivityState.STILL) return CognitiveMode.MODE_3_DEEP_AUDIT // R7
            return null
        }
        if (i.headphones && i.activity.isMoving) return CognitiveMode.MODE_1_KINETIC // R6
        return null
    }
}
