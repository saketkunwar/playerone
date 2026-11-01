package com.example.voice

import android.app.Notification
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.media.AudioAttributes
import android.media.AudioFocusRequest
import android.media.AudioManager
import android.os.Build
import android.os.IBinder
import android.util.Log
import androidx.core.app.NotificationCompat
import com.example.MainActivity
import com.example.telecom.VoiceBridgeCallManager
import com.example.telecom.VoiceCallReceiver
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlin.random.Random

data class LiveVoiceState(
    val inCall: Boolean = false,
    val headline: String = "",
    val durationSeconds: Int = 0,
    val isMuted: Boolean = false,
    val isPushToTalk: Boolean = false,
    val isPushingToTalk: Boolean = false,
    val isAgentSpeaking: Boolean = false,
    val isSpeakerOn: Boolean = true,
    val waveAmplitudes: List<Float> = List(16) { 0.1f }
)

class VoiceCallService : Service() {
    private val tag = "VoiceCallService"
    private val scope = CoroutineScope(Dispatchers.Main + Job())
    private lateinit var audioManager: AudioManager
    private var audioFocusRequest: AudioFocusRequest? = null

    private var durationJob: Job? = null
    private var waveformJob: Job? = null

    companion object {
        const val ACTION_START_CALL = "com.example.voicebridge.ACTION_START_CALL"
        const val ACTION_STOP_CALL = "com.example.voicebridge.ACTION_STOP_CALL"
        const val ACTION_TOGGLE_MUTE = "com.example.voicebridge.ACTION_TOGGLE_MUTE"
        const val ACTION_TOGGLE_PTT = "com.example.voicebridge.ACTION_TOGGLE_PTT"
        const val ACTION_PTT_DOWN = "com.example.voicebridge.ACTION_PTT_DOWN"
        const val ACTION_PTT_UP = "com.example.voicebridge.ACTION_PTT_UP"
        const val ACTION_TOGGLE_SPEAKER = "com.example.voicebridge.ACTION_TOGGLE_SPEAKER"

        private val _voiceState = MutableStateFlow(LiveVoiceState())
        val voiceState: StateFlow<LiveVoiceState> = _voiceState.asStateFlow()

        fun setMute(muted: Boolean) {
            _voiceState.value = _voiceState.value.copy(isMuted = muted)
        }

        fun toggleMute() {
            _voiceState.value = _voiceState.value.copy(isMuted = !_voiceState.value.isMuted)
        }

        fun togglePushToTalk() {
            val newPtt = !_voiceState.value.isPushToTalk
            _voiceState.value = _voiceState.value.copy(isPushToTalk = newPtt, isPushingToTalk = false)
        }

        fun setPushingToTalk(pushing: Boolean) {
            _voiceState.value = _voiceState.value.copy(isPushingToTalk = pushing)
        }

        fun toggleSpeaker(context: Context) {
            val audioManager = context.getSystemService(Context.AUDIO_SERVICE) as AudioManager
            val newSpeaker = !_voiceState.value.isSpeakerOn
            try {
                audioManager.isSpeakerphoneOn = newSpeaker
                _voiceState.value = _voiceState.value.copy(isSpeakerOn = newSpeaker)
            } catch (e: Exception) {
                Log.w("VoiceCallService", "Failed to toggle speaker: ${e.message}")
            }
        }
    }

    override fun onCreate() {
        super.onCreate()
        audioManager = getSystemService(Context.AUDIO_SERVICE) as AudioManager
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        val action = intent?.action ?: return START_NOT_STICKY
        when (action) {
            ACTION_START_CALL -> {
                val headline = intent.getStringExtra("headline") ?: "Live Voice Connection"
                startLiveCall(headline)
            }
            ACTION_STOP_CALL -> {
                stopLiveCall()
            }
            ACTION_TOGGLE_MUTE -> {
                toggleMute()
                updateNotification()
            }
        }
        return START_NOT_STICKY
    }

    private fun startLiveCall(headline: String) {
        Log.i(tag, "startLiveCall: requesting audio focus...")
        requestAudioFocus()
        audioManager.mode = AudioManager.MODE_IN_COMMUNICATION
        audioManager.isSpeakerphoneOn = true

        _voiceState.value = LiveVoiceState(
            inCall = true,
            headline = headline,
            durationSeconds = 0,
            isMuted = false,
            isPushToTalk = false,
            isSpeakerOn = true
        )

        // Start Foreground Notification
        val notification = buildOngoingCallNotification(headline)
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            startForeground(
                VoiceBridgeCallManager.NOTIFICATION_ID_CALL,
                notification,
                ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE
            )
        } else {
            startForeground(VoiceBridgeCallManager.NOTIFICATION_ID_CALL, notification)
        }

        startTimers()
    }

    private fun stopLiveCall() {
        Log.i(tag, "stopLiveCall: releasing audio focus and stopping...")
        durationJob?.cancel()
        waveformJob?.cancel()
        abandonAudioFocus()

        try {
            audioManager.mode = AudioManager.MODE_NORMAL
        } catch (e: Exception) {
            Log.w(tag, "Error resetting audio mode: ${e.message}")
        }

        _voiceState.value = LiveVoiceState(inCall = false)
        stopForeground(STOP_FOREGROUND_REMOVE)
        stopSelf()
    }

    private fun startTimers() {
        durationJob?.cancel()
        durationJob = scope.launch {
            while (isActive && _voiceState.value.inCall) {
                delay(1000L)
                _voiceState.value = _voiceState.value.copy(
                    durationSeconds = _voiceState.value.durationSeconds + 1
                )
            }
        }

        waveformJob?.cancel()
        waveformJob = scope.launch {
            var counter = 0
            while (isActive && _voiceState.value.inCall) {
                delay(80L)
                counter++
                val isPttActive = _voiceState.value.isPushToTalk && _voiceState.value.isPushingToTalk
                val isMicActive = !_voiceState.value.isMuted && (!_voiceState.value.isPushToTalk || isPttActive)

                // Alternate speaking simulation or live amplitudes
                val isAgentSpeaking = (counter % 90) < 45
                val ampBase = if (isAgentSpeaking || isMicActive) 0.7f else 0.15f
                val newAmps = List(16) {
                    (ampBase * Random.nextFloat() + 0.1f).coerceIn(0.08f, 1.0f)
                }

                _voiceState.value = _voiceState.value.copy(
                    isAgentSpeaking = isAgentSpeaking,
                    waveAmplitudes = newAmps
                )
            }
        }
    }

    private fun requestAudioFocus() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val audioAttributes = AudioAttributes.Builder()
                .setUsage(AudioAttributes.USAGE_VOICE_COMMUNICATION)
                .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
                .build()

            val request = AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN_TRANSIENT_EXCLUSIVE)
                .setAudioAttributes(audioAttributes)
                .setAcceptsDelayedFocusGain(false)
                .setOnAudioFocusChangeListener { focusChange ->
                    Log.d(tag, "Audio focus changed: $focusChange")
                }
                .build()

            audioFocusRequest = request
            val res = audioManager.requestAudioFocus(request)
            Log.i(tag, "Audio focus request result: $res")
        } else {
            @Suppress("DEPRECATION")
            audioManager.requestAudioFocus(
                null,
                AudioManager.STREAM_VOICE_CALL,
                AudioManager.AUDIOFOCUS_GAIN_TRANSIENT_EXCLUSIVE
            )
        }
    }

    private fun abandonAudioFocus() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            audioFocusRequest?.let { audioManager.abandonAudioFocusRequest(it) }
            audioFocusRequest = null
        } else {
            @Suppress("DEPRECATION")
            audioManager.abandonAudioFocus(null)
        }
    }

    private fun buildOngoingCallNotification(headline: String): Notification {
        val openIntent = Intent(this, MainActivity::class.java).apply {
            flags = Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP
            putExtra("open_call", true)
        }
        val openPendingIntent = PendingIntent.getActivity(
            this,
            301,
            openIntent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )

        val endCallIntent = Intent(this, VoiceCallReceiver::class.java).apply {
            action = VoiceBridgeCallManager.ACTION_END_CALL
        }
        val endCallPendingIntent = PendingIntent.getBroadcast(
            this,
            302,
            endCallIntent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )

        return NotificationCompat.Builder(this, VoiceBridgeCallManager.CHANNEL_ONGOING_ID)
            .setSmallIcon(android.R.drawable.sym_call_outgoing)
            .setContentTitle("BhasmasurCall Live Session")
            .setContentText(headline)
            .setSubText("Microphone Active")
            .setOngoing(true)
            .setContentIntent(openPendingIntent)
            .addAction(android.R.drawable.ic_menu_close_clear_cancel, "End Call", endCallPendingIntent)
            .setPriority(NotificationCompat.PRIORITY_LOW)
            .setCategory(NotificationCompat.CATEGORY_CALL)
            .build()
    }

    private fun updateNotification() {
        val notification = buildOngoingCallNotification(_voiceState.value.headline)
        val nm = getSystemService(Context.NOTIFICATION_SERVICE) as android.app.NotificationManager
        nm.notify(VoiceBridgeCallManager.NOTIFICATION_ID_CALL, notification)
    }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onDestroy() {
        stopLiveCall()
        super.onDestroy()
    }
}
