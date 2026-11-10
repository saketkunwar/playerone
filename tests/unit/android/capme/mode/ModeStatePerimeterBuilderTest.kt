package com.example.capme.mode

import io.kotest.core.spec.style.FunSpec
import io.kotest.matchers.shouldBe

class ModeStatePerimeterBuilderTest : FunSpec({
    val full = mapOf<String, Any?>(
        "arousal_phys" to 0.1, "frustration_ui" to 0.2, "urgency_task" to 0.3,
        "fatigue_cog" to 0.4, "confidence" to 0.4, "updated_at" to 5L,
        "raw_samples" to listOf(1.0), "latency_ms" to 9L,
    )

    test("confidence exactly 0.40 is sent, with forbidden keys dropped") {
        val out = modeStatePayload(CognitiveMode.MODE_3_DEEP_AUDIT, true, ActivityState.STILL, full)["affect"] as Map<*, *>
        out.keys shouldBe MODE_STATE_AFFECT_KEYS.toSet()
    }

    test("confidence below 0.40 is null") {
        modeStatePayload(CognitiveMode.MODE_3_DEEP_AUDIT, true, ActivityState.STILL, full + ("confidence" to 0.399))["affect"] shouldBe null
    }

    test("missing or non-numeric confidence is null") {
        sanitizedAffect(full - "confidence") shouldBe null
        sanitizedAffect(full + ("confidence" to "x")) shouldBe null
    }

    test("a summary missing a permitted field is null") {
        sanitizedAffect(full - "updated_at") shouldBe null
    }
})
