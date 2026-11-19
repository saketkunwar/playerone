package com.example.capme.voice

import android.Manifest
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Bundle
import android.speech.RecognitionListener
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import android.speech.tts.TextToSpeech
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.platform.LocalContext
import androidx.core.content.ContextCompat
import java.util.Locale

/** What is said aloud for a finished answer: a short form, so a spoken reply stays brief (Req 15). Pure, so it is testable. */
object SpokenForm {
    private const val MAX_CHARS = 240

    fun of(text: String): String {
        val clean = text.replace("**", "").replace("`", "").replace(Regex("\\s+"), " ").trim()
        if (clean.isEmpty()) return ""
        val sentences = Regex("(?<=[.!?])\\s+").split(clean)
        val out = StringBuilder()
        for (s in sentences) {
            if (out.isNotEmpty() && out.length + s.length + 1 > MAX_CHARS) break
            if (out.isNotEmpty()) out.append(' ')
            out.append(s)
            if (out.length >= MAX_CHARS) break
        }
        val result = out.toString()
        return if (result.length > MAX_CHARS) result.take(MAX_CHARS - 1).trimEnd() + "…" else result
    }
}

/**
 * One saved choice for every spoken output of the app: answers, approval requests and read-backs. The text is
 * always shown; this only decides whether it is also read aloud. On by default.
 */
object VoiceSettings {
    private const val PREFS = "capme_voice"
    private const val KEY = "output"

    fun enabled(context: Context): Boolean = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).getBoolean(KEY, true)

    fun set(context: Context, on: Boolean) {
        context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit().putBoolean(KEY, on).apply()
    }
}

/** Speech to text for one prompt, through the phone's own recognizer. Main thread only. */
class VoiceInput(private val context: Context) {
    var listening by mutableStateOf(false)
        private set
    var partial by mutableStateOf("")
        private set
    var message by mutableStateOf<String?>(null)
    var onFinal: (String) -> Unit = {}
    var askPermission: () -> Unit = {}
    private var recognizer: SpeechRecognizer? = null

    fun toggle() {
        if (listening) stop() else start()
    }

    fun start() {
        message = null
        if (ContextCompat.checkSelfPermission(context, Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
            askPermission()
        } else {
            begin()
        }
    }

    fun permissionResult(granted: Boolean) {
        if (granted) begin() else message = "Allow the microphone to talk to CAPME."
    }

    private fun begin() {
        if (!SpeechRecognizer.isRecognitionAvailable(context)) {
            message = "This phone has no speech recognition service."
            return
        }
        val r = recognizer ?: SpeechRecognizer.createSpeechRecognizer(context).also { recognizer = it }
        r.setRecognitionListener(object : RecognitionListener {
            override fun onReadyForSpeech(params: Bundle?) { listening = true; partial = "" }
            override fun onBeginningOfSpeech() = Unit
            override fun onRmsChanged(rmsdB: Float) = Unit
            override fun onBufferReceived(buffer: ByteArray?) = Unit
            override fun onEndOfSpeech() { listening = false }
            override fun onError(error: Int) {
                listening = false
                message = when (error) {
                    SpeechRecognizer.ERROR_NO_MATCH, SpeechRecognizer.ERROR_SPEECH_TIMEOUT -> "I did not hear anything. Tap Talk and try again."
                    SpeechRecognizer.ERROR_INSUFFICIENT_PERMISSIONS -> "Allow the microphone to talk to CAPME."
                    SpeechRecognizer.ERROR_NETWORK, SpeechRecognizer.ERROR_NETWORK_TIMEOUT -> "Speech recognition needs a network connection."
                    else -> "Speech recognition failed (code $error)."
                }
            }
            override fun onResults(results: Bundle?) {
                listening = false
                val text = results?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)?.firstOrNull().orEmpty().trim()
                partial = ""
                if (text.isNotEmpty()) onFinal(text) else message = "I did not catch that. Tap Talk and try again."
            }
            override fun onPartialResults(partialResults: Bundle?) {
                partial = partialResults?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)?.firstOrNull().orEmpty()
            }
            override fun onEvent(eventType: Int, params: Bundle?) = Unit
        })
        val intent = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH)
            .putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
            .putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, true)
            .putExtra(RecognizerIntent.EXTRA_LANGUAGE, Locale.getDefault().toLanguageTag())
        listening = true
        r.startListening(intent)
    }

    fun stop() {
        recognizer?.stopListening()
        listening = false
    }

    fun destroy() {
        recognizer?.destroy()
        recognizer = null
    }
}

/** Text to speech through the phone's own engine. Main thread only. */
class VoiceOutput(context: Context) {
    private var ready = false
    private val tts: TextToSpeech = TextToSpeech(context.applicationContext) { status ->
        ready = status == TextToSpeech.SUCCESS
        if (ready) tts.language = Locale.getDefault()
    }

    fun speak(text: String) {
        if (!ready || text.isBlank()) return
        tts.speak(text, TextToSpeech.QUEUE_FLUSH, null, "capme-answer")
    }

    /** Speak, then call [onDone] on the main thread. Retries for up to 3 s while the engine starts. */
    fun speak(text: String, onDone: () -> Unit, attempt: Int = 0) {
        if (!ready) {
            if (attempt < 12) main.postDelayed({ speak(text, onDone, attempt + 1) }, 250) else onDone()
            return
        }
        val id = "capme-" + System.nanoTime()
        tts.setOnUtteranceProgressListener(object : android.speech.tts.UtteranceProgressListener() {
            override fun onStart(utteranceId: String?) = Unit
            override fun onDone(utteranceId: String?) { if (utteranceId == id) main.post(onDone) }
            @Deprecated("Deprecated in Java")
            override fun onError(utteranceId: String?) { if (utteranceId == id) main.post(onDone) }
        })
        tts.speak(text, TextToSpeech.QUEUE_FLUSH, null, id)
    }

    private val main = android.os.Handler(android.os.Looper.getMainLooper())

    fun stop() {
        tts.stop()
    }

    fun shutdown() {
        tts.stop()
        tts.shutdown()
    }
}

@Composable
fun rememberVoiceInput(onFinal: (String) -> Unit): VoiceInput {
    val context = LocalContext.current
    val input = remember { VoiceInput(context) }
    input.onFinal = onFinal
    val launcher = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { input.permissionResult(it) }
    input.askPermission = { launcher.launch(Manifest.permission.RECORD_AUDIO) }
    DisposableEffect(input) { onDispose { input.destroy() } }
    return input
}

@Composable
fun rememberVoiceOutput(): VoiceOutput {
    val context = LocalContext.current
    val output = remember { VoiceOutput(context) }
    DisposableEffect(output) { onDispose { output.shutdown() } }
    return output
}
