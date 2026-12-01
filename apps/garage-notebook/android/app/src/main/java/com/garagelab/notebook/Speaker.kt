package com.garagelab.notebook

import android.content.Context
import android.media.AudioManager
import android.media.ToneGenerator
import android.speech.tts.TextToSpeech

/** Plays the server's earcon name and reads text aloud, using Android's own audio features. */
class Speaker(context: Context) {
    private var ready = false
    private val tts = TextToSpeech(context) { status -> ready = status == TextToSpeech.SUCCESS }
    private val tones = ToneGenerator(AudioManager.STREAM_MUSIC, 80)

    fun speak(text: String) {
        if (ready) tts.speak(text, TextToSpeech.QUEUE_ADD, null, "notebook")
    }

    fun stop() {
        tts.stop()
    }

    /** Maps the earcon name sent by the server to a sound. Unknown names make no sound. */
    fun earcon(name: String?) {
        when (name) {
            "CHIME_VERIFIED" -> tones.startTone(ToneGenerator.TONE_PROP_ACK, 300)
            "ALERT_CONFLICT" -> tones.startTone(ToneGenerator.TONE_CDMA_ALERT_CALL_GUARD, 600)
            "TONE_INFERRED" -> tones.startTone(ToneGenerator.TONE_PROP_PROMPT, 300)
            "TONE_SPECULATIVE" -> tones.startTone(ToneGenerator.TONE_PROP_NACK, 300)
            else -> Unit
        }
    }

    fun release() {
        tts.stop()
        tts.shutdown()
        tones.release()
    }
}
