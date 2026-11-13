package com.example.capme.earcon

import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.asin
import kotlin.math.roundToInt
import kotlin.math.sin

/** Earcon synthesis: 32-bit float PCM at 44,100 Hz (Req 9.1, 9.3 to 9.8). Port of desktop/src/earcon/synth.ts. */

enum class EarconCue { CHIME_VERIFIED, TONE_INFERRED, TONE_SPECULATIVE, ALERT_CONFLICT, PROMPT_HITL, AGENT_DONE, AGENT_FAILED }

/** Deduplication key for agent cues, used in place of the message id (Req 15.6, design A15). */
fun agentTurnDedupeKey(agentSessionId: String, turnIndex: Int): String = "$agentSessionId:$turnIndex"

enum class EarconWave { SINE, TRIANGLE }

/** Frequencies sound simultaneously from [startMs] for [durationMs]. [amplitude] is the peak per oscillator. */
data class EarconSegment(
    val freqs: List<Double>,
    val wave: EarconWave,
    val startMs: Double,
    val durationMs: Double,
    val amplitude: Float,
)

data class EarconSpec(val segments: List<EarconSegment>, val totalMs: Double)

object EarconSynth {
    const val SAMPLE_RATE = 44_100
    const val PEAK = 0.3f
    private const val FADE_SAMPLES = 88 // 2 ms, avoids a click at the end of each segment

    val SPECS: Map<EarconCue, EarconSpec> = mapOf(
        EarconCue.CHIME_VERIFIED to EarconSpec(
            listOf(EarconSegment(listOf(523.0, 659.0), EarconWave.SINE, 0.0, 160.0, PEAK / 2)), 160.0,
        ),
        EarconCue.TONE_INFERRED to EarconSpec(
            listOf(EarconSegment(listOf(330.0), EarconWave.TRIANGLE, 0.0, 220.0, PEAK)), 220.0,
        ),
        EarconCue.TONE_SPECULATIVE to EarconSpec(
            listOf(EarconSegment(listOf(330.0), EarconWave.TRIANGLE, 0.0, 120.0, PEAK / 2)), 120.0,
        ),
        EarconCue.ALERT_CONFLICT to EarconSpec(
            listOf(
                EarconSegment(listOf(440.0, 622.0), EarconWave.SINE, 0.0, 120.0, PEAK / 2),
                EarconSegment(listOf(440.0, 622.0), EarconWave.SINE, 180.0, 120.0, PEAK / 2),
            ),
            300.0,
        ),
        EarconCue.PROMPT_HITL to EarconSpec(
            listOf(
                EarconSegment(listOf(523.0), EarconWave.SINE, 0.0, 280.0 / 3, PEAK),
                EarconSegment(listOf(659.0), EarconWave.SINE, 280.0 / 3, 280.0 / 3, PEAK),
                EarconSegment(listOf(784.0), EarconWave.SINE, 560.0 / 3, 280.0 / 3, PEAK),
            ),
            280.0,
        ),
        EarconCue.AGENT_DONE to EarconSpec(
            listOf(
                EarconSegment(listOf(784.0), EarconWave.SINE, 0.0, 90.0, PEAK),
                EarconSegment(listOf(523.0), EarconWave.SINE, 90.0, 90.0, PEAK),
            ),
            180.0,
        ),
        EarconCue.AGENT_FAILED to EarconSpec(
            listOf(
                EarconSegment(listOf(220.0), EarconWave.TRIANGLE, 0.0, 150.0, PEAK),
                EarconSegment(listOf(220.0), EarconWave.TRIANGLE, 230.0, 150.0, PEAK),
            ),
            380.0,
        ),
    )

    fun totalSamples(cue: EarconCue): Int = msToSamples(SPECS.getValue(cue).totalMs)

    private fun msToSamples(ms: Double): Int = (ms * SAMPLE_RATE / 1000.0).roundToInt()

    private fun wave(w: EarconWave, phase: Double): Float = when (w) {
        EarconWave.SINE -> sin(phase).toFloat()
        EarconWave.TRIANGLE -> (2.0 / PI * asin(sin(phase))).toFloat()
    }

    /** Renders [cue] to mono float PCM; the length is [totalSamples], within 1 ms of the specified duration. */
    fun render(cue: EarconCue): FloatArray {
        val spec = SPECS.getValue(cue)
        val out = FloatArray(totalSamples(cue))
        for (seg in spec.segments) {
            val start = msToSamples(seg.startMs)
            val len = minOf(msToSamples(seg.durationMs), out.size - start)
            for (i in 0 until len) {
                var s = 0f
                for (f in seg.freqs) s += seg.amplitude * wave(seg.wave, 2.0 * PI * f * i / SAMPLE_RATE)
                val fromEnd = len - 1 - i
                if (fromEnd < FADE_SAMPLES) s *= (fromEnd + 1).toFloat() / FADE_SAMPLES
                out[start + i] += s
            }
        }
        return out
    }

    /** Peak absolute sample of a rendered buffer. */
    fun peak(samples: FloatArray): Float = samples.fold(0f) { m, v -> maxOf(m, abs(v)) }
}
