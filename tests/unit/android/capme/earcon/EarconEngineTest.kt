package com.example.capme.earcon

import com.example.voice.LiveVoiceState
import io.kotest.core.spec.style.FunSpec
import io.kotest.matchers.floats.plusOrMinus
import io.kotest.matchers.shouldBe
import io.kotest.matchers.doubles.plusOrMinus as dPlusOrMinus
import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.sin

private class RecSink : EarconSink {
    val events = mutableListOf<String>()
    override fun play(messageId: String, cue: EarconCue) { events += "play:$messageId:$cue" }
    override fun stop(messageId: String) { events += "stop:$messageId" }
}

private fun ms(n: Int) = n * 1000.0 / EarconSynth.SAMPLE_RATE

class EarconEngineTest : FunSpec({
    test("durations are within 1 ms of the spec (Req 9.8)") {
        val want = mapOf(
            EarconCue.CHIME_VERIFIED to 160.0, EarconCue.TONE_INFERRED to 220.0,
            EarconCue.TONE_SPECULATIVE to 120.0, EarconCue.ALERT_CONFLICT to 300.0,
            EarconCue.PROMPT_HITL to 280.0,
        )
        for ((cue, d) in want) {
            val n = EarconSynth.render(cue).size
            (abs(ms(n) - d) <= 1.0) shouldBe true
        }
    }

    test("CHIME_VERIFIED is the sum of 523 and 659 Hz sines") {
        val s = EarconSynth.render(EarconCue.CHIME_VERIFIED)
        val i = 1000
        val t = i.toDouble() / EarconSynth.SAMPLE_RATE
        val want = (0.15 * (sin(2 * PI * 523 * t) + sin(2 * PI * 659 * t))).toFloat()
        s[i].shouldBe(want.plusOrMinus(1e-5f))
    }

    test("TONE_SPECULATIVE peak is half of TONE_INFERRED peak") {
        val inf = EarconSynth.peak(EarconSynth.render(EarconCue.TONE_INFERRED))
        val spec = EarconSynth.peak(EarconSynth.render(EarconCue.TONE_SPECULATIVE))
        spec.shouldBe((inf / 2).plusOrMinus(0.01f))
        (inf > 0.25f) shouldBe true
    }

    test("TONE_INFERRED is triangular: quarter period reaches peak") {
        val s = EarconSynth.render(EarconCue.TONE_INFERRED)
        val i = (EarconSynth.SAMPLE_RATE / 330.0 / 4).toInt()
        s[i].shouldBe(0.3f.plusOrMinus(0.01f))
    }

    test("ALERT_CONFLICT has a silent 60 ms gap between two 120 ms pulses") {
        val s = EarconSynth.render(EarconCue.ALERT_CONFLICT)
        val a = (125 * 44.1).toInt()
        val b = (175 * 44.1).toInt()
        s.slice(a..b).all { it == 0f } shouldBe true
        (s.slice(0 until (100 * 44.1).toInt()).any { it != 0f }) shouldBe true
        (s.slice((200 * 44.1).toInt() until (280 * 44.1).toInt()).any { it != 0f }) shouldBe true
    }

    test("PROMPT_HITL plays three tones in sequence, 93.3 ms each") {
        val s = EarconSynth.render(EarconCue.PROMPT_HITL)
        fun zeroCrossings(from: Int, to: Int) = (from + 1 until to).count { (s[it - 1] < 0) != (s[it] < 0) }
        val seg = s.size / 3
        val margin = 200
        // crossings per second = 2 * f
        val rate = EarconSynth.SAMPLE_RATE.toDouble()
        val n = seg - 2 * margin
        for ((k, f) in listOf(523.0, 659.0, 784.0).withIndex()) {
            val c = zeroCrossings(k * seg + margin, k * seg + margin + n)
            (c / 2.0 / (n / rate)).shouldBe(f.dPlusOrMinus(25.0))
        }
    }

    test("first sample is nonblocking synthesis, buffer is mono float of expected length") {
        EarconSynth.render(EarconCue.CHIME_VERIFIED).size shouldBe EarconSynth.totalSamples(EarconCue.CHIME_VERIFIED)
        EarconSynth.SAMPLE_RATE shouldBe 44_100
    }

    test("routing follows isSpeakerOn (Req 9.11)") {
        routeFor(LiveVoiceState(isSpeakerOn = true)) shouldBe EarconRoute.SPEAKER
        routeFor(LiveVoiceState(isSpeakerOn = false)) shouldBe EarconRoute.EARPIECE
    }

    test("mute, zero volume and DND discard the cue without later playback (Req 9.12)") {
        val sink = RecSink()
        val g = EarconSettings()
        val e = EarconEngine(sink, g)
        g.muteToggle = true; e.onCue("m", EarconCue.CHIME_VERIFIED)
        g.muteToggle = false; g.outputVolume = 0f; e.onCue("m", EarconCue.CHIME_VERIFIED)
        g.outputVolume = 1f; g.dndActive = true; e.onCue("m", EarconCue.CHIME_VERIFIED)
        sink.events shouldBe emptyList()
        g.dndActive = false
        e.onCue("m", EarconCue.CHIME_VERIFIED)
        sink.events shouldBe listOf("play:m:CHIME_VERIFIED")
    }

    test("Deep Audit gating, default off (Req 9.13)") {
        val sink = RecSink()
        val g = EarconSettings(mode = MODE_3_DEEP_AUDIT)
        val e = EarconEngine(sink, g)
        e.onCue("m", EarconCue.TONE_INFERRED)
        sink.events shouldBe emptyList()
        g.deepAuditEarcons = true
        e.onCue("m", EarconCue.TONE_INFERRED)
        sink.events shouldBe listOf("play:m:TONE_INFERRED")
    }

    test("dedup: repeat ignored, different cue stops the playing one first") {
        val sink = RecSink()
        val e = EarconEngine(sink, EarconSettings())
        e.onCue("m", EarconCue.TONE_SPECULATIVE)
        e.onCue("m", EarconCue.TONE_SPECULATIVE)
        e.onCue("m", EarconCue.CHIME_VERIFIED)
        e.onCue("m", EarconCue.CHIME_VERIFIED)
        sink.events shouldBe listOf("play:m:TONE_SPECULATIVE", "stop:m", "play:m:CHIME_VERIFIED")
    }

    test("no stop after the earlier cue ended") {
        val sink = RecSink()
        val e = EarconEngine(sink, EarconSettings())
        e.onCue("m", EarconCue.TONE_SPECULATIVE)
        e.markEnded("m")
        e.onCue("m", EarconCue.CHIME_VERIFIED)
        sink.events shouldBe listOf("play:m:TONE_SPECULATIVE", "play:m:CHIME_VERIFIED")
    }

    test("system_error plays nothing") {
        val sink = RecSink()
        EarconEngine(sink, EarconSettings()).onCue("m", EarconCue.ALERT_CONFLICT, systemError = true)
        sink.events shouldBe emptyList()
    }
})
