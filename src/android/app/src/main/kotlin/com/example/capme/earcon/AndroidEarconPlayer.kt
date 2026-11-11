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

/**
 * Plays Earcons through AudioTrack as 32-bit float PCM at 44,100 Hz (Req 9.1, 9.9).
 *
 * Creating an AudioTrack takes 60 to 110 ms on a real phone, far over the 5 ms first-sample budget
 * (Req 9.9). So one MODE_STATIC track per cue is built and loaded when the player is created;
 * [play] only rewinds that track, applies the route and starts it.
 *
 * One track per cue means two messages cannot play the same cue at once: a new [play] of a cue
 * that is still sounding for another message restarts it for the new message.
 */
class AndroidEarconPlayer(
    private val context: Context,
    private val voiceState: StateFlow<LiveVoiceState> = VoiceCallService.voiceState,
    private val onEnded: (String) -> Unit = {},
) : EarconSink {
    private val audioManager = context.getSystemService(Context.AUDIO_SERVICE) as AudioManager
    private val tracks = HashMap<EarconCue, AudioTrack>()
    private val sampleCounts = HashMap<EarconCue, Int>()
    /** Which message is currently sounding on each cue's track. */
    private val playing = HashMap<EarconCue, String>()
    private val devices = HashMap<EarconRoute, AudioDeviceInfo?>()

    init {
        prepare()
    }

    /** Build and load every cue's track. Called at construction, and again after [release]. */
    @Synchronized
    fun prepare() {
        for (cue in EarconCue.values()) if (cue !in tracks) tracks[cue] = buildTrack(cue)
        for (route in EarconRoute.values()) if (route !in devices) devices[route] = outputDevice(route)
    }

    @Synchronized
    override fun play(messageId: String, cue: EarconCue) {
        stop(messageId)
        val track = tracks[cue] ?: buildTrack(cue).also { tracks[cue] = it }
        playing.remove(cue)
        if (track.playState != AudioTrack.PLAYSTATE_STOPPED) track.stop()
        track.reloadStaticData()
        val route = routeFor(voiceState.value)
        val device = if (route in devices) devices[route] else outputDevice(route).also { devices[route] = it }
        track.preferredDevice = device
        track.setNotificationMarkerPosition(sampleCounts.getValue(cue))
        playing[cue] = messageId
        track.play()
    }

    @Synchronized
    override fun stop(messageId: String) {
        val cue = playing.entries.firstOrNull { it.value == messageId }?.key ?: return
        playing.remove(cue)
        tracks[cue]?.let { stopQuietly(it) }
    }

    /** Free every track. A later [play] or [prepare] builds them again. */
    @Synchronized
    fun release() {
        tracks.values.forEach { stopQuietly(it); it.release() }
        tracks.clear()
        playing.clear()
    }

    @Synchronized
    private fun finish(cue: EarconCue, track: AudioTrack) {
        if (tracks[cue] !== track) return
        val messageId = playing.remove(cue) ?: return
        stopQuietly(track)
        onEnded(messageId)
    }

    private fun buildTrack(cue: EarconCue): AudioTrack {
        val samples = EarconSynth.render(cue)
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
        sampleCounts[cue] = samples.size
        track.setPlaybackPositionUpdateListener(object : AudioTrack.OnPlaybackPositionUpdateListener {
            override fun onMarkerReached(t: AudioTrack) = finish(cue, t)
            override fun onPeriodicNotification(t: AudioTrack) = Unit
        })
        return track
    }

    private fun stopQuietly(track: AudioTrack) {
        try { track.stop() } catch (_: IllegalStateException) { }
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
