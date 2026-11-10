package com.example.capme.earcon

import android.app.NotificationManager
import android.content.Context
import android.media.AudioAttributes
import android.media.AudioDeviceInfo
import android.media.AudioFormat
import android.media.AudioManager
import android.media.AudioTrack
import com.example.voice.LiveVoiceState
import com.example.voice.VoiceCallService
import kotlinx.coroutines.flow.StateFlow

/** Where an Earcon plays, from the speaker state of VoiceCallService.voiceState (Req 9.11). */
enum class EarconRoute { EARPIECE, SPEAKER }

fun routeFor(state: LiveVoiceState): EarconRoute =
    if (state.isSpeakerOn) EarconRoute.SPEAKER else EarconRoute.EARPIECE

/** Plays Earcons through AudioTrack as 32-bit float PCM at 44,100 Hz (Req 9.1, 9.9). */
class AndroidEarconPlayer(
    private val context: Context,
    private val voiceState: StateFlow<LiveVoiceState> = VoiceCallService.voiceState,
    private val onEnded: (String) -> Unit = {},
) : EarconSink {
    private val audioManager = context.getSystemService(Context.AUDIO_SERVICE) as AudioManager
    private val tracks = HashMap<String, AudioTrack>()
    private val rendered = HashMap<EarconCue, FloatArray>()

    @Synchronized
    override fun play(messageId: String, cue: EarconCue) {
        stop(messageId)
        val samples = rendered.getOrPut(cue) { EarconSynth.render(cue) }
        val track = AudioTrack.Builder()
            .setAudioAttributes(
                AudioAttributes.Builder()
                    .setUsage(AudioAttributes.USAGE_VOICE_COMMUNICATION)
                    .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION)
                    .build(),
            )
            .setAudioFormat(
                AudioFormat.Builder()
                    .setEncoding(AudioFormat.ENCODING_PCM_FLOAT)
                    .setSampleRate(EarconSynth.SAMPLE_RATE)
                    .setChannelMask(AudioFormat.CHANNEL_OUT_MONO)
                    .build(),
            )
            .setBufferSizeInBytes(samples.size * Float.SIZE_BYTES)
            .setTransferMode(AudioTrack.MODE_STATIC)
            .build()
        track.write(samples, 0, samples.size, AudioTrack.WRITE_BLOCKING)
        outputDevice(routeFor(voiceState.value))?.let { track.preferredDevice = it }
        track.setNotificationMarkerPosition(samples.size)
        track.setPlaybackPositionUpdateListener(object : AudioTrack.OnPlaybackPositionUpdateListener {
            override fun onMarkerReached(t: AudioTrack) = finish(messageId, t)
            override fun onPeriodicNotification(t: AudioTrack) = Unit
        })
        tracks[messageId] = track
        track.play()
    }

    @Synchronized
    override fun stop(messageId: String) {
        tracks.remove(messageId)?.let { release(it) }
    }

    @Synchronized
    fun release() {
        tracks.values.forEach { release(it) }
        tracks.clear()
    }

    @Synchronized
    private fun finish(messageId: String, track: AudioTrack) {
        if (tracks[messageId] === track) {
            tracks.remove(messageId)
            release(track)
            onEnded(messageId)
        }
    }

    private fun release(track: AudioTrack) {
        try { track.stop() } catch (_: IllegalStateException) { }
        track.release()
    }

    private fun outputDevice(route: EarconRoute): AudioDeviceInfo? {
        val type = if (route == EarconRoute.SPEAKER) AudioDeviceInfo.TYPE_BUILTIN_SPEAKER else AudioDeviceInfo.TYPE_BUILTIN_EARPIECE
        return audioManager.getDevices(AudioManager.GET_DEVICES_OUTPUTS).firstOrNull { it.type == type }
    }
}

/** Reads mute, volume and Do Not Disturb from the system at the moment a cue arrives (Req 9.12). */
class AndroidEarconGate(
    private val context: Context,
    private val settings: EarconSettings,
) : EarconGate {
    private val audioManager = context.getSystemService(Context.AUDIO_SERVICE) as AudioManager
    private val notifications = context.getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager

    override val muteToggle: Boolean get() = settings.muteToggle
    override val outputVolume: Float
        get() = if (audioManager.getStreamVolume(AudioManager.STREAM_VOICE_CALL) == 0) 0f else settings.outputVolume
    override val dndActive: Boolean
        get() = when (notifications.currentInterruptionFilter) {
            NotificationManager.INTERRUPTION_FILTER_NONE,
            NotificationManager.INTERRUPTION_FILTER_PRIORITY,
            NotificationManager.INTERRUPTION_FILTER_ALARMS,
            -> true
            else -> false
        }
    override val mode: String? get() = settings.mode
    override val deepAuditEarcons: Boolean get() = settings.deepAuditEarcons
}
