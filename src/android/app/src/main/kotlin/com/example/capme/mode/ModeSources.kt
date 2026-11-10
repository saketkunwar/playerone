package com.example.capme.mode

/** Cancels a scheduled action. */
fun interface Cancellable { fun cancel() }

/** Delayed execution, injectable so tests can drive time. */
interface ModeScheduler {
    fun schedule(delayMs: Long, action: () -> Unit): Cancellable
}

/** Screen interactive state (PowerManager.isInteractive, ACTION_SCREEN_ON/OFF). */
interface ScreenStateSource {
    val isInteractive: Boolean
    fun setListener(listener: (Boolean) -> Unit)
}

/** Whether a headphone-type output device is connected. */
interface HeadphoneStateSource {
    val isConnected: Boolean
    fun setListener(listener: (Boolean) -> Unit)
}

/**
 * Activity Recognition behind an interface. [current] is UNKNOWN when permission is denied or
 * no transition has been received (Req 5.8).
 */
interface ActivityRecognitionSource {
    val current: ActivityState
    fun setListener(listener: (ActivityState) -> Unit)
    fun start()
    fun stop()
}
