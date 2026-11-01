package com.example.telecom

import android.Manifest
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Color
import android.media.AudioAttributes
import android.media.RingtoneManager
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.telecom.PhoneAccount
import android.telecom.PhoneAccountHandle
import android.telecom.TelecomManager
import android.util.Log
import androidx.core.app.ActivityCompat
import androidx.core.app.NotificationCompat
import androidx.core.app.Person
import com.example.MainActivity
import com.example.data.model.CallRingPayload
import com.example.ui.call.IncomingCallActivity
import com.example.voice.VoiceCallService
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow

enum class CallState {
    IDLE,
    RINGING,
    ACTIVE,
    ENDED
}

data class CurrentCallInfo(
    val headline: String = "",
    val reason: String = "response",
    val messageId: String? = null,
    val decisionId: String? = null,
    val durationSeconds: Int = 0,
    val isMuted: Boolean = false,
    val isPushToTalk: Boolean = false,
    val isTalking: Boolean = false
)

class VoiceBridgeCallManager(private val context: Context) {
    private val tag = "VoiceBridgeCallMgr"
    private val telecomManager = context.getSystemService(Context.TELECOM_SERVICE) as TelecomManager
    private val notificationManager = context.getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager

    val phoneAccountHandle = PhoneAccountHandle(
        ComponentName(context, VoiceBridgeConnectionService::class.java),
        "VoiceBridgeAccount"
    )

    private val _callState = MutableStateFlow(CallState.IDLE)
    val callState: StateFlow<CallState> = _callState.asStateFlow()

    private val _currentCallInfo = MutableStateFlow(CurrentCallInfo())
    val currentCallInfo: StateFlow<CurrentCallInfo> = _currentCallInfo.asStateFlow()

    companion object {
        const val CHANNEL_CALL_ID = "voice_bridge_call_channel"
        const val CHANNEL_QUIET_ID = "voice_bridge_quiet_channel"
        const val CHANNEL_ONGOING_ID = "voice_bridge_ongoing_channel"
        const val NOTIFICATION_ID_CALL = 1001
        const val NOTIFICATION_ID_MISSED = 1002

        const val ACTION_ANSWER = "com.example.voicebridge.ACTION_ANSWER"
        const val ACTION_DECLINE = "com.example.voicebridge.ACTION_DECLINE"
        const val ACTION_END_CALL = "com.example.voicebridge.ACTION_END_CALL"

        @Volatile
        var instance: VoiceBridgeCallManager? = null

        fun get(context: Context): VoiceBridgeCallManager {
            return instance ?: synchronized(this) {
                instance ?: VoiceBridgeCallManager(context.applicationContext).also { instance = it }
            }
        }
    }

    init {
        createNotificationChannels()
        registerPhoneAccount()
        setupConnectionCallbacks()
    }

    private fun createNotificationChannels() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            // Call Channel: High priority, ringtone, vibration
            val callChannel = NotificationChannel(
                CHANNEL_CALL_ID,
                "BhasmasurCall Alerts",
                NotificationManager.IMPORTANCE_HIGH
            ).apply {
                description = "Incoming voice calls and blocker alerts from coding agent"
                enableLights(true)
                lightColor = Color.CYAN
                enableVibration(true)
                vibrationPattern = longArrayOf(0, 800, 400, 800, 400, 1000)
                val defaultRingtone = RingtoneManager.getDefaultUri(RingtoneManager.TYPE_RINGTONE)
                setSound(
                    defaultRingtone,
                    AudioAttributes.Builder()
                        .setUsage(AudioAttributes.USAGE_NOTIFICATION_RINGTONE)
                        .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION)
                        .build()
                )
            }

            // Quiet Channel: Normal priority for notices and non-ringing updates
            val quietChannel = NotificationChannel(
                CHANNEL_QUIET_ID,
                "BhasmasurCall Notices",
                NotificationManager.IMPORTANCE_DEFAULT
            ).apply {
                description = "General agent notices and missed call logs"
            }

            // Ongoing Call Channel: Low priority persistent status
            val ongoingChannel = NotificationChannel(
                CHANNEL_ONGOING_ID,
                "BhasmasurCall Active Session",
                NotificationManager.IMPORTANCE_LOW
            ).apply {
                description = "Ongoing live voice session status"
            }

            notificationManager.createNotificationChannel(callChannel)
            notificationManager.createNotificationChannel(quietChannel)
            notificationManager.createNotificationChannel(ongoingChannel)
        }
    }

    private fun registerPhoneAccount() {
        try {
            val phoneAccount = PhoneAccount.builder(phoneAccountHandle, "BhasmasurCall")
                .setCapabilities(PhoneAccount.CAPABILITY_SELF_MANAGED)
                .setHighlightColor(0xFF58A6FF.toInt())
                .setShortDescription("BhasmasurCall Autonomous Agent Client")
                .build()
            telecomManager.registerPhoneAccount(phoneAccount)
            Log.i(tag, "PhoneAccount registered with CAPABILITY_SELF_MANAGED")
        } catch (e: Exception) {
            Log.e(tag, "Failed to register PhoneAccount", e)
        }
    }

    private fun setupConnectionCallbacks() {
        VoiceBridgeConnectionService.onCallAnsweredListener = {
            answerCall()
        }
        VoiceBridgeConnectionService.onCallRejectedListener = {
            declineCall()
        }
        VoiceBridgeConnectionService.onCallDisconnectedListener = {
            endCall()
        }
    }

    fun startIncomingCall(payload: CallRingPayload) {
        Log.i(tag, "startIncomingCall: ${payload.headline} reason=${payload.reason}")
        _currentCallInfo.value = CurrentCallInfo(
            headline = payload.headline,
            reason = payload.reason,
            messageId = payload.messageId,
            decisionId = payload.decisionId
        )
        _callState.value = CallState.RINGING

        // 1. Try TelecomManager.addNewIncomingCall if permitted
        try {
            val extras = Bundle().apply {
                putString("headline", payload.headline)
                putString("reason", payload.reason)
                payload.messageId?.let { putString("message_id", it) }
                payload.decisionId?.let { putString("decision_id", it) }
            }
            if (ActivityCompat.checkSelfPermission(context, Manifest.permission.MANAGE_OWN_CALLS) == PackageManager.PERMISSION_GRANTED) {
                telecomManager.addNewIncomingCall(phoneAccountHandle, extras)
            }
        } catch (e: Exception) {
            Log.w(tag, "TelecomManager.addNewIncomingCall fallback to Notification CallStyle: ${e.message}")
        }

        // 2. Post CallStyle notification with Full Screen Intent (works even if screen is off / locked)
        showIncomingCallNotification(payload)
    }

    private fun showIncomingCallNotification(payload: CallRingPayload) {
        val fullScreenIntent = Intent(context, IncomingCallActivity::class.java).apply {
            flags = Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP
            putExtra("headline", payload.headline)
            putExtra("reason", payload.reason)
        }
        val fullScreenPendingIntent = PendingIntent.getActivity(
            context,
            101,
            fullScreenIntent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )

        // Answer action
        val answerIntent = Intent(context, VoiceCallReceiver::class.java).apply {
            action = ACTION_ANSWER
        }
        val answerPendingIntent = PendingIntent.getBroadcast(
            context,
            102,
            answerIntent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )

        // Decline action
        val declineIntent = Intent(context, VoiceCallReceiver::class.java).apply {
            action = ACTION_DECLINE
        }
        val declinePendingIntent = PendingIntent.getBroadcast(
            context,
            103,
            declineIntent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )

        val caller = Person.Builder()
            .setName("BhasmasurCall")
            .setImportant(true)
            .build()

        val notificationBuilder = NotificationCompat.Builder(context, CHANNEL_CALL_ID)
            .setSmallIcon(android.R.drawable.sym_call_incoming)
            .setContentTitle("BhasmasurCall: ${payload.reason.replaceFirstChar { it.uppercase() }}")
            .setContentText(payload.headline)
            .setPriority(NotificationCompat.PRIORITY_MAX)
            .setCategory(NotificationCompat.CATEGORY_CALL)
            .setVisibility(NotificationCompat.VISIBILITY_PUBLIC)
            .setAutoCancel(true)
            .setFullScreenIntent(fullScreenPendingIntent, true)
            .setStyle(
                NotificationCompat.CallStyle.forIncomingCall(
                    caller,
                    declinePendingIntent,
                    answerPendingIntent
                )
            )

        notificationManager.notify(NOTIFICATION_ID_CALL, notificationBuilder.build())
    }

    fun answerCall() {
        Log.i(tag, "Answering call...")
        notificationManager.cancel(NOTIFICATION_ID_CALL)
        _callState.value = CallState.ACTIVE

        // Start Foreground Service with Microphone
        val serviceIntent = Intent(context, VoiceCallService::class.java).apply {
            action = VoiceCallService.ACTION_START_CALL
            putExtra("headline", _currentCallInfo.value.headline)
        }
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            context.startForegroundService(serviceIntent)
        } else {
            context.startService(serviceIntent)
        }

        // Open main app or call screen
        val openIntent = Intent(context, MainActivity::class.java).apply {
            flags = Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP
            putExtra("open_call", true)
        }
        context.startActivity(openIntent)
    }

    fun declineCall() {
        Log.i(tag, "Declining call...")
        notificationManager.cancel(NOTIFICATION_ID_CALL)
        val wasRinging = _callState.value == CallState.RINGING
        _callState.value = CallState.ENDED

        VoiceBridgeConnectionService.activeConnection?.apply {
            setDisconnected(android.telecom.DisconnectCause(android.telecom.DisconnectCause.REJECTED))
            destroy()
        }
        VoiceBridgeConnectionService.activeConnection = null

        if (wasRinging) {
            postMissedCallNotice(_currentCallInfo.value)
        }

        _callState.value = CallState.IDLE
    }

    fun endCall() {
        Log.i(tag, "Ending active call...")
        notificationManager.cancel(NOTIFICATION_ID_CALL)
        _callState.value = CallState.ENDED

        val serviceIntent = Intent(context, VoiceCallService::class.java).apply {
            action = VoiceCallService.ACTION_STOP_CALL
        }
        context.startService(serviceIntent)

        VoiceBridgeConnectionService.activeConnection?.apply {
            setDisconnected(android.telecom.DisconnectCause(android.telecom.DisconnectCause.LOCAL))
            destroy()
        }
        VoiceBridgeConnectionService.activeConnection = null

        _callState.value = CallState.IDLE
    }

    private fun postMissedCallNotice(info: CurrentCallInfo) {
        val openAppIntent = Intent(context, MainActivity::class.java).apply {
            flags = Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP
        }
        val pendingIntent = PendingIntent.getActivity(
            context,
            201,
            openAppIntent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )

        val notification = NotificationCompat.Builder(context, CHANNEL_QUIET_ID)
            .setSmallIcon(android.R.drawable.sym_call_missed)
            .setContentTitle("Missed Call: BhasmasurCall")
            .setContentText("The message or open decision is waiting in the chat.")
            .setStyle(NotificationCompat.BigTextStyle().bigText("Missed call for: ${info.headline}. Your coding agent's full response or open decision is waiting on screen."))
            .setPriority(NotificationCompat.PRIORITY_DEFAULT)
            .setAutoCancel(true)
            .setContentIntent(pendingIntent)
            .build()

        notificationManager.notify(NOTIFICATION_ID_MISSED, notification)
    }
}
