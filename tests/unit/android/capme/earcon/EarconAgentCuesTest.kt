package com.example.capme.earcon

import io.kotest.core.spec.style.FunSpec
import io.kotest.matchers.shouldBe
import kotlin.math.abs

private class AgentSink : EarconSink {
    val events = mutableListOf<String>()
    override fun play(messageId: String, cue: EarconCue) { events += "play:$messageId:$cue" }
    override fun stop(messageId: String) { events += "stop:$messageId" }
}

class EarconAgentCuesTest : FunSpec({
    test("AGENT_DONE and AGENT_FAILED durations are within 1 ms") {
        for ((cue, d) in mapOf(EarconCue.AGENT_DONE to 180.0, EarconCue.AGENT_FAILED to 380.0)) {
            val n = EarconSynth.render(cue).size
            (abs(n * 1000.0 / EarconSynth.SAMPLE_RATE - d) <= 1.0) shouldBe true
        }
    }

    test("AGENT_DONE is 784 Hz then 523 Hz sine") {
        val segs = EarconSynth.SPECS.getValue(EarconCue.AGENT_DONE).segments
        segs.map { it.freqs } shouldBe listOf(listOf(784.0), listOf(523.0))
        segs.all { it.wave == EarconWave.SINE && it.durationMs == 90.0 } shouldBe true
    }

    test("AGENT_FAILED is two 150 ms 220 Hz triangle pulses with an 80 ms gap") {
        val segs = EarconSynth.SPECS.getValue(EarconCue.AGENT_FAILED).segments
        segs.map { it.freqs } shouldBe listOf(listOf(220.0), listOf(220.0))
        segs.all { it.wave == EarconWave.TRIANGLE && it.durationMs == 150.0 } shouldBe true
        (segs[1].startMs - 150.0) shouldBe 80.0
        (EarconSynth.peak(EarconSynth.render(EarconCue.AGENT_FAILED)) > 0.25f) shouldBe true
    }

    test("agent cues dedupe on (session:turn, cue)") {
        val sink = AgentSink()
        val e = EarconEngine(sink, EarconSettings())
        val k = agentTurnDedupeKey("s1", 2)
        k shouldBe "s1:2"
        e.onCue(k, EarconCue.AGENT_DONE)
        e.onCue(k, EarconCue.AGENT_DONE)
        sink.events shouldBe listOf("play:s1:2:AGENT_DONE")
    }
})
