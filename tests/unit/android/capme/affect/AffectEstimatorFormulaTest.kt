package com.example.capme.affect

import com.example.capme.mode.ActivityState
import io.kotest.core.spec.style.FunSpec
import io.kotest.matchers.doubles.plusOrMinus
import io.kotest.matchers.shouldBe
import io.kotest.matchers.nulls.shouldBeNull
import io.kotest.matchers.nulls.shouldNotBeNull

private const val T0 = 1_000_000L

/** Feeds 50 Hz samples for 10 s ending at [end]; magnitude alternates mean +/- sigma. */
private fun AffectEstimator.feed(end: Long, sigma: Double, count: Int = 500) {
    for (i in 0 until count) {
        val t = end - (count - 1 - i) * 20L
        val m = if (i % 2 == 0) sigma else -sigma
        // magnitude is |a|, so use a mean offset to keep values positive: a = 10 + m
        addAccelSample(t, 10.0 + m, 0.0, 0.0)
    }
}

class AffectEstimatorFormulaTest : FunSpec({
    test("still user with no motion gives arousal about 0") {
        val e = AffectEstimator(T0)
        e.setActivity(ActivityState.STILL)
        e.feed(T0 + 10_000, 0.0)
        e.compute(T0 + 10_000).arousalPhys shouldBe (0.0 plusOrMinus 1e-9)
    }

    test("running sigma 4.5 gives 0.94") {
        val e = AffectEstimator(T0)
        e.setActivity(ActivityState.RUNNING)
        e.feed(T0 + 10_000, 4.5)
        e.compute(T0 + 10_000).arousalPhys shouldBe (0.94 plusOrMinus 0.001)
    }

    test("walking sigma 1.5 gives 0.37") {
        val e = AffectEstimator(T0)
        e.setActivity(ActivityState.WALKING)
        e.feed(T0 + 10_000, 1.5)
        e.compute(T0 + 10_000).arousalPhys shouldBe (0.365 plusOrMinus 0.01)
    }

    test("unknown activity uses motion only") {
        val e = AffectEstimator(T0)
        e.feed(T0 + 10_000, 2.0)
        e.compute(T0 + 10_000).arousalPhys shouldBe (0.5 plusOrMinus 1e-9)
    }

    test("fatigue: session length term and latency term") {
        val e = AffectEstimator(T0)
        e.compute(T0 + 60 * 60_000L).fatigueCog shouldBe (0.25 plusOrMinus 1e-9)
        // two latencies of 4.5 s: lMed 4.5, base 1.5 -> latency term 1.0
        var t = T0
        repeat(2) {
            e.onSpeechEnded(t); t += 4_500; e.onUserTurnStarted(t); t += 1_000
        }
        e.compute(T0).fatigueCog shouldBe (0.5 plusOrMinus 1e-9)
    }

    test("fatigue latency term is 0 with one latency") {
        val e = AffectEstimator(T0)
        e.onSpeechEnded(T0); e.onUserTurnStarted(T0 + 9_000)
        e.compute(T0).fatigueCog shouldBe (0.0 plusOrMinus 1e-9)
    }

    test("fatigue uses first five latencies as baseline once five exist") {
        val e = AffectEstimator(T0)
        var t = T0
        for (l in listOf(3000L, 3000L, 3000L, 3000L, 3000L, 4500L, 4500L, 4500L, 4500L, 4500L)) {
            e.onSpeechEnded(t); t += l; e.onUserTurnStarted(t); t += 100
        }
        // lMed 4.5, base 3.0 -> 0.5 term -> 0.25
        e.compute(T0).fatigueCog shouldBe (0.25 plusOrMinus 1e-9)
    }

    test("frustration from clarifications and one barge-in") {
        val e = AffectEstimator(T0)
        e.onClarification(T0); e.onClarification(T0 + 1)
        e.compute(T0 + 2).frustrationUi shouldBe (0.4 plusOrMinus 1e-9)
        e.onSpeechStarted(); e.onUserTurnStarted(T0 + 3)
        e.onSpeechStarted(); e.onUserTurnStarted(T0 + 4)
        e.compute(T0 + 5).frustrationUi shouldBe (0.65 plusOrMinus 1e-9)
    }

    test("user turn without speech playback is not a barge-in") {
        val e = AffectEstimator(T0)
        e.onSpeechStarted(); e.onSpeechEnded(T0); e.onUserTurnStarted(T0 + 100)
        e.compute(T0 + 200).frustrationUi shouldBe (0.0 plusOrMinus 1e-9)
    }

    test("text retry: second text.input within 15 s with no csp.ready counts") {
        val e = AffectEstimator(T0)
        e.onTextInputSent(T0)
        e.onTextInputSent(T0 + 5_000)
        e.compute(T0 + 6_000).frustrationUi shouldBe (0.2 plusOrMinus 1e-9)
        e.onCspReady(T0 + 7_000)
        e.onTextInputSent(T0 + 8_000)
        e.compute(T0 + 9_000).frustrationUi shouldBe (0.2 plusOrMinus 1e-9)
        e.onTextInputSent(T0 + 30_000)
        e.compute(T0 + 31_000).frustrationUi shouldBe (0.2 plusOrMinus 1e-9)
    }

    test("counts older than 120 s are dropped") {
        val e = AffectEstimator(T0)
        e.onClarification(T0)
        e.compute(T0 + 121_000).frustrationUi shouldBe (0.0 plusOrMinus 1e-9)
    }

    test("urgency from fast reply and turn rate") {
        val e = AffectEstimator(T0)
        e.compute(T0).urgencyTask shouldBe (0.0 plusOrMinus 1e-9)
        e.onCspReady(T0); e.onTextInputSent(T0 + 500) // latency 0.5 -> sat(1.0)=1
        // 0.6*1 + 0.4*(1/6)
        e.compute(T0 + 600).urgencyTask shouldBe (0.6 + 0.4 / 6 plusOrMinus 1e-9)
    }

    test("confidence terms and null below 0.40") {
        val e = AffectEstimator(T0)
        e.compute(T0).confidence shouldBe (0.0 plusOrMinus 1e-9)
        e.estimate(T0).shouldBeNull()
        e.feed(T0 + 10_000, 1.0)
        e.compute(T0 + 10_000).confidence shouldBe (0.4 plusOrMinus 1e-9)
        e.estimate(T0 + 10_000).shouldNotBeNull()
        val f = AffectEstimator(T0)
        f.setActivity(ActivityState.STILL)
        f.onUserTurnStarted(T0)
        f.compute(T0).confidence shouldBe (0.3 + 0.1 plusOrMinus 1e-9)
    }

    test("coverage below 80 percent withholds the motion confidence") {
        val e = AffectEstimator(T0)
        e.feed(T0 + 10_000, 1.0, count = 399)
        e.compute(T0 + 10_000).confidence shouldBe (0.0 plusOrMinus 1e-9)
    }

    test("outputs stay in [0,1]") {
        val e = AffectEstimator(T0)
        e.setActivity(ActivityState.RUNNING)
        e.feed(T0 + 10_000, 50.0)
        repeat(20) { e.onClarification(T0 + 10_000); e.onTextInputSent(T0 + 10_000) }
        val r = e.compute(T0 + 10_000 + 500 * 60_000L)
        listOf(r.arousalPhys, r.frustrationUi, r.urgencyTask, r.fatigueCog, r.confidence).forEach {
            (it in 0.0..1.0) shouldBe true
        }
    }

    test("payload has only the six Property 33 keys") {
        val e = AffectEstimator(T0)
        e.compute(T0).toPayload().keys shouldBe setOf(
            "arousal_phys", "frustration_ui", "urgency_task", "fatigue_cog", "confidence", "updated_at",
        )
    }

    test("skip weight per Req 16.14") {
        skipWeight(null) shouldBe 1.0
        skipWeight(0.0) shouldBe 1.0
        skipWeight(1.0) shouldBe (0.0 plusOrMinus 1e-12)
        skipWeight(0.5) shouldBe (1 - Math.pow(0.5, 1.5) plusOrMinus 1e-12)
    }

    test("compute is fast") {
        val e = AffectEstimator(T0)
        e.setActivity(ActivityState.WALKING)
        e.feed(T0 + 10_000, 1.5)
        repeat(50) { e.compute(T0 + 10_000) }
        val s = System.nanoTime()
        repeat(100) { e.compute(T0 + 10_000) }
        ((System.nanoTime() - s) / 100 / 1_000_000L < 15L) shouldBe true
    }
})
