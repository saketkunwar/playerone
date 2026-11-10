package capme.vanilla.`25_4`

import com.example.capme.earcon.EarconCue
import com.example.capme.earcon.EarconEngine
import com.example.capme.earcon.EarconSettings
import com.example.capme.earcon.EarconSink
import io.kotest.core.spec.style.FunSpec
import io.kotest.matchers.shouldBe

private class RecordingSink : EarconSink {
    val events = mutableListOf<String>()
    override fun play(messageId: String, cue: EarconCue) { events.add("play:$messageId:$cue") }
    override fun stop(messageId: String) { events.add("stop:$messageId") }
}

class EarconVanillaTest : FunSpec({

    fun setup(settings: EarconSettings = EarconSettings()): Pair<EarconEngine, RecordingSink> {
        val sink = RecordingSink()
        return EarconEngine(sink, settings) to sink
    }

    // Req 9.10
    test("first cue plays") {
        val (e, s) = setup()
        e.onCue("m1", EarconCue.CHIME_VERIFIED)
        s.events shouldBe listOf("play:m1:CHIME_VERIFIED")
    }

    test("identical later cue for the same message is discarded") {
        val (e, s) = setup()
        e.onCue("m1", EarconCue.CHIME_VERIFIED)
        e.onCue("m1", EarconCue.CHIME_VERIFIED)
        s.events shouldBe listOf("play:m1:CHIME_VERIFIED")
    }

    test("different later cue stops the still-playing earlier cue then plays the new one") {
        val (e, s) = setup()
        e.onCue("m1", EarconCue.TONE_INFERRED)
        e.onCue("m1", EarconCue.CHIME_VERIFIED)
        s.events shouldBe listOf("play:m1:TONE_INFERRED", "stop:m1", "play:m1:CHIME_VERIFIED")
    }

    test("different later cue after the earlier one ended plays without stop") {
        val (e, s) = setup()
        e.onCue("m1", EarconCue.TONE_INFERRED)
        e.markEnded("m1")
        e.onCue("m1", EarconCue.CHIME_VERIFIED)
        s.events shouldBe listOf("play:m1:TONE_INFERRED", "play:m1:CHIME_VERIFIED")
    }

    test("dedupe is per message id") {
        val (e, s) = setup()
        e.onCue("m1", EarconCue.CHIME_VERIFIED)
        e.onCue("m2", EarconCue.CHIME_VERIFIED)
        s.events shouldBe listOf("play:m1:CHIME_VERIFIED", "play:m2:CHIME_VERIFIED")
    }

    test("draft then verified then re-sent verified plays two cues") {
        val (e, s) = setup()
        e.onCue("m", EarconCue.TONE_SPECULATIVE)
        e.onCue("m", EarconCue.CHIME_VERIFIED)
        e.onCue("m", EarconCue.CHIME_VERIFIED)
        s.events.count { it.startsWith("play") } shouldBe 2
    }

    test("returning to an earlier cue plays again, since it differs from the last cue") {
        val (e, s) = setup()
        e.onCue("m", EarconCue.TONE_INFERRED)
        e.onCue("m", EarconCue.CHIME_VERIFIED)
        e.onCue("m", EarconCue.TONE_INFERRED)
        s.events.count { it.startsWith("play") } shouldBe 3
    }

    test("processing any cue twice in immediate succession leaves playbacks unchanged") {
        val cues = EarconCue.values().toList()
        for (a in cues) for (b in cues) {
            val (once, s1) = setup()
            once.onCue("m", a); once.onCue("m", b)
            val (twice, s2) = setup()
            twice.onCue("m", a); twice.onCue("m", a); twice.onCue("m", b); twice.onCue("m", b)
            s2.events shouldBe s1.events
        }
    }

    // Req 9.12 / 9.13 gating
    test("mute, zero volume and Do Not Disturb discard the cue") {
        for (cfg in listOf(EarconSettings(muteToggle = true), EarconSettings(outputVolume = 0f), EarconSettings(dndActive = true))) {
            val (e, s) = setup(cfg)
            e.onCue("m", EarconCue.CHIME_VERIFIED)
            s.events shouldBe emptyList<String>()
        }
    }

    test("Deep Audit mode is silent unless Deep Audit Earcons is on") {
        val (e, s) = setup(EarconSettings(mode = "MODE_3_DEEP_AUDIT"))
        e.onCue("m", EarconCue.CHIME_VERIFIED)
        s.events shouldBe emptyList<String>()
        val (e2, s2) = setup(EarconSettings(mode = "MODE_3_DEEP_AUDIT", deepAuditEarcons = true))
        e2.onCue("m", EarconCue.CHIME_VERIFIED)
        s2.events shouldBe listOf("play:m:CHIME_VERIFIED")
    }

    test("a CSP with system_error plays no cue") {
        val (e, s) = setup()
        e.onCue("m", EarconCue.ALERT_CONFLICT, systemError = true)
        s.events shouldBe emptyList<String>()
    }

    test("a gated cue does not count as the last played cue") {
        val cfg = EarconSettings(muteToggle = true)
        val (e, s) = setup(cfg)
        e.onCue("m", EarconCue.CHIME_VERIFIED)
        cfg.muteToggle = false
        e.onCue("m", EarconCue.CHIME_VERIFIED)
        s.events shouldBe listOf("play:m:CHIME_VERIFIED")
    }
})
