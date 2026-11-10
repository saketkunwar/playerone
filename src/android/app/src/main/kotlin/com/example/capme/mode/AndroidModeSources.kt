package com.example.capme.mode

import android.annotation.SuppressLint
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.media.AudioDeviceCallback
import android.media.AudioDeviceInfo
import android.media.AudioManager
import android.os.PowerManager
import com.google.android.gms.location.ActivityRecognition
import com.google.android.gms.location.ActivityTransition
import com.google.android.gms.location.ActivityTransitionEvent
import com.google.android.gms.location.ActivityTransitionRequest
import com.google.android.gms.location.ActivityTransitionResult
import com.google.android.gms.location.DetectedActivity

class AndroidScreenStateSource(private val context: Context) : ScreenStateSource {
    private val pm = context.getSystemService(Context.POWER_SERVICE) as PowerManager
    override val isInteractive: Boolean get() = pm.isInteractive

    override fun setListener(listener: (Boolean) -> Unit) {
        val filter = IntentFilter().apply {
            addAction(Intent.ACTION_SCREEN_ON)
            addAction(Intent.ACTION_SCREEN_OFF)
        }
        val receiver = object : BroadcastReceiver() {
            override fun onReceive(c: Context, intent: Intent) {
                listener(intent.action == Intent.ACTION_SCREEN_ON)
            }
        }
        context.registerReceiver(receiver, filter, Context.RECEIVER_NOT_EXPORTED)
    }
}

class AndroidHeadphoneStateSource(context: Context) : HeadphoneStateSource {
    private val am = context.getSystemService(Context.AUDIO_SERVICE) as AudioManager

    companion object {
        val HEADPHONE_TYPES = setOf(
            AudioDeviceInfo.TYPE_WIRED_HEADSET,
            AudioDeviceInfo.TYPE_WIRED_HEADPHONES,
            AudioDeviceInfo.TYPE_BLUETOOTH_A2DP,
            AudioDeviceInfo.TYPE_BLUETOOTH_SCO,
            AudioDeviceInfo.TYPE_USB_HEADSET,
            AudioDeviceInfo.TYPE_BLE_HEADSET,
        )
    }

    override val isConnected: Boolean
        get() = am.getDevices(AudioManager.GET_DEVICES_OUTPUTS).any { it.type in HEADPHONE_TYPES }

    override fun setListener(listener: (Boolean) -> Unit) {
        am.registerAudioDeviceCallback(object : AudioDeviceCallback() {
            override fun onAudioDevicesAdded(added: Array<out AudioDeviceInfo>) = listener(isConnected)
            override fun onAudioDevicesRemoved(removed: Array<out AudioDeviceInfo>) = listener(isConnected)
        }, null)
    }
}

/** Play Services Activity Recognition Transition API. UNKNOWN until a transition arrives (Req 5.8). */
class PlayServicesActivityRecognitionSource(private val context: Context) : ActivityRecognitionSource {
    @Volatile override var current: ActivityState = ActivityState.UNKNOWN
        private set
    private var listener: ((ActivityState) -> Unit)? = null
    private var pendingIntent: PendingIntent? = null
    private var receiver: BroadcastReceiver? = null

    private val action = "ai.capme.android.ACTIVITY_TRANSITION"

    override fun setListener(listener: (ActivityState) -> Unit) { this.listener = listener }

    @SuppressLint("MissingPermission")
    override fun start() {
        val types = listOf(
            DetectedActivity.STILL, DetectedActivity.WALKING, DetectedActivity.RUNNING,
            DetectedActivity.ON_BICYCLE, DetectedActivity.IN_VEHICLE,
        )
        val transitions = types.map {
            ActivityTransition.Builder()
                .setActivityType(it)
                .setActivityTransition(ActivityTransition.ACTIVITY_TRANSITION_ENTER)
                .build()
        }
        val intent = Intent(action).setPackage(context.packageName)
        val pi = PendingIntent.getBroadcast(
            context, 0, intent, PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_MUTABLE,
        )
        pendingIntent = pi
        val r = object : BroadcastReceiver() {
            override fun onReceive(c: Context, i: Intent) {
                if (!ActivityTransitionResult.hasResult(i)) return
                val events = ActivityTransitionResult.extractResult(i)?.transitionEvents ?: return
                val last: ActivityTransitionEvent = events.lastOrNull {
                    it.transitionType == ActivityTransition.ACTIVITY_TRANSITION_ENTER
                } ?: return
                publish(map(last.activityType))
            }
        }
        receiver = r
        context.registerReceiver(r, IntentFilter(action), Context.RECEIVER_NOT_EXPORTED)
        // Permission denied or service failure leaves the state UNKNOWN (Req 5.8).
        try {
            ActivityRecognition.getClient(context)
                .requestActivityTransitionUpdates(ActivityTransitionRequest(transitions), pi)
                .addOnFailureListener { publish(ActivityState.UNKNOWN) }
        } catch (e: SecurityException) {
            publish(ActivityState.UNKNOWN)
        }
    }

    override fun stop() {
        pendingIntent?.let { ActivityRecognition.getClient(context).removeActivityTransitionUpdates(it) }
        receiver?.let { context.unregisterReceiver(it) }
        receiver = null
        pendingIntent = null
    }

    private fun publish(s: ActivityState) {
        current = s
        listener?.invoke(s)
    }

    private fun map(type: Int): ActivityState = when (type) {
        DetectedActivity.STILL -> ActivityState.STILL
        DetectedActivity.WALKING -> ActivityState.WALKING
        DetectedActivity.RUNNING -> ActivityState.RUNNING
        DetectedActivity.ON_BICYCLE -> ActivityState.ON_BICYCLE
        DetectedActivity.IN_VEHICLE -> ActivityState.IN_VEHICLE
        else -> ActivityState.UNKNOWN
    }
}
