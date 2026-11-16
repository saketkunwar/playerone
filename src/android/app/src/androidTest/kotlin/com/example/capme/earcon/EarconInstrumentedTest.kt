package com.example.capme.earcon

import android.content.Context
import android.os.SystemClock
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import kotlin.math.abs
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith

/** Earcon durations (Req 9.8) and first-sample timing (Req 9.9, 9.1). Needs a device. */
@RunWith(AndroidJUnit4::class)
class EarconInstrumentedTest {
    private val expectedMs = mapOf(
        EarconCue.CHIME_VERIFIED to 160.0,
        EarconCue.TONE_INFERRED to 220.0,
        EarconCue.TONE_SPECULATIVE to 120.0,
        EarconCue.ALERT_CONFLICT to 300.0,
        EarconCue.PROMPT_HITL to 280.0,
        EarconCue.AGENT_DONE to 180.0,
        EarconCue.AGENT_FAILED to 380.0,
    )

    @Test
    fun sampleRateIs44100() {
        assertEquals(44_100, EarconSynth.SAMPLE_RATE)
    }

    @Test
    fun renderedDurationsAreWithinOneMillisecond() {
        for (cue in EarconCue.values()) {
            val ms = EarconSynth.render(cue).size * 1000.0 / EarconSynth.SAMPLE_RATE
            assertTrue("$cue duration $ms ms", abs(ms - expectedMs.getValue(cue)) <= 1.0)
        }
    }

    @Test
    fun engineHandsCueToSinkWithinFiveMilliseconds() {
        val times = ArrayList<Long>()
        val sink = object : EarconSink {
            override fun play(messageId: String, cue: EarconCue) { times.add(SystemClock.elapsedRealtimeNanos()) }
            override fun stop(messageId: String) = Unit
        }
        val engine = EarconEngine(sink, EarconSettings())
        for (cue in EarconCue.values()) {
            val start = SystemClock.elapsedRealtimeNanos()
            engine.onCue("m-$cue", cue)
            assertTrue("$cue", (times.last() - start) / 1e6 <= 5.0)
        }
    }

    @Test
    fun playerWritesFirstSampleWithinFiveMilliseconds() {
        val context: Context = InstrumentationRegistry.getInstrumentation().targetContext
        val player = AndroidEarconPlayer(context)
        try {
            // Warm up: the first call renders and caches samples and initialises the audio stack.
            for (cue in EarconCue.values()) player.play("warm-$cue", cue)
            for (cue in EarconCue.values()) {
                val start = SystemClock.elapsedRealtimeNanos()
                player.play("m-$cue", cue)
                val ms = (SystemClock.elapsedRealtimeNanos() - start) / 1e6
                assertTrue("$cue play() took $ms ms", ms <= 5.0)
            }
        } finally {
            player.release()
        }
    }
}
